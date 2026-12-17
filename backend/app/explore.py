"""Explore console logic: preset files, graph-aware answers and one-use drawing tickets.

No FastAPI in here. Every function takes plain values, so the routes stay thin and the
rules below (what a node may show, what a drawing may carry) are testable on their own.
"""

import re
import secrets
import time
from collections import Counter
from collections.abc import Callable
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path

from .config import EXPLORER_PER_MEMBER, EXPLORER_TOTAL
from .graph.redact import HIDDEN, strip_vectors

PRESET_NAMES = {
    "ledger": "Who absorbed the most",
    "last_run_cascade": "Last fix, hop by hop",
    "why_rejected": "Why a plan was turned down",
    "dependents": "Who depends on whom",
    "run_messages": "What the agents said",
    "schema": "What is in the graph",
    "household_graph": "The family as a graph",
}
OWN_GRAPH = "household_graph"
PRESET_LIMIT = 50
TICKET_TTL_S = 60.0

_ENDS_IN_LIMIT = re.compile(r"\blimit\s+\d+\s*;?$", re.IGNORECASE)

_PAGE = (
    '<!doctype html><meta charset="utf-8"><body style="margin:0;height:100vh;display:grid;'
    'place-items:center;background:#121314;color:#8a8b8f;font:14px system-ui">{}</body>'
)
NOT_DRAWABLE = "This answer is a table of values. Return nodes or paths to draw it."
WRITE_REFUSED = "Only read queries can be drawn."


def message_page(text: str) -> str:
    return _PAGE.format(escape(text))


# ---- presets ------------------------------------------------------------------------------


def runnable(text: str, *, add_limit: bool = False) -> str:
    """Make a query file something ``POST /query`` accepts.

    The route takes no parameters and refuses comments, so full-line ``//`` comments go and
    ``$run_id`` becomes ``null`` (the files read it as "the newest run").
    """
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("//")]
    body = "\n".join(lines).strip().replace("$run_id", "null")
    if add_limit and not _ENDS_IN_LIMIT.search(body):
        body += f"\nLIMIT {PRESET_LIMIT}"
    return body


def _read(path: Path, *, add_limit: bool) -> str:
    return runnable(path.read_text(encoding="utf-8"), add_limit=add_limit)


def list_presets(directory: Path) -> list[dict]:
    """The files in ``queries/explore`` as ``{name, file, cypher, graph}``.

    ``graph`` is the same-stem file under ``graph/`` (the subgraph behind the table), the
    file itself for ``household_graph`` (it already returns nodes), else ``None``.
    Named presets come first in a fixed order, then any other file by name.
    """
    stems = sorted(path.stem for path in directory.glob("*.cypher"))
    known = [stem for stem in PRESET_NAMES if stem in stems]
    ordered = known + [stem for stem in stems if stem not in PRESET_NAMES]
    presets = []
    for stem in ordered:
        table = _read(directory / f"{stem}.cypher", add_limit=True)
        companion = directory / "graph" / f"{stem}.cypher"
        if companion.is_file():
            graph = _read(companion, add_limit=True)
        else:
            graph = table if stem == OWN_GRAPH else None
        presets.append(
            {
                "name": PRESET_NAMES.get(stem, stem),
                "file": f"{stem}.cypher",
                "cypher": table,
                "graph": graph,
            }
        )
    return presets


# ---- answers ------------------------------------------------------------------------------


def plain(value):
    """A graph entity travels as a small typed shape, never as its property bag."""
    kind = type(value).__name__
    if type(value).__module__ == "relate._native":
        if kind == "Node":
            props = value.properties
            caption = (
                props.get("name") or props.get("title") or props.get("text") or props.get("id")
            )
            return {"kind": "node", "labels": list(value.labels), "caption": str(caption or "")}
        if kind == "Relationship":
            return {"kind": "rel", "type": value.type}
        if kind == "Path":
            return {
                "kind": "path",
                "nodes": [plain(node) for node in value.nodes],
                "relationships": [plain(rel) for rel in value.relationships],
            }
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def _has_nodes(records) -> bool:
    try:
        from relate.viz import to_visualization_graph

        return bool(to_visualization_graph(records).nodes)
    except (ValueError, ImportError):
        # No graph entities in the answer: values only, so there is nothing to draw.
        return False


def answer_reader(row_cap: int) -> Callable:
    """Cursor handler for ``StoreActor.read_with``: rows, hidden fields and ``drawable``."""

    def read(cursor) -> dict:
        records = cursor.fetchall()
        truncated = len(records) > row_cap
        records = records[:row_cap]
        columns = list(records[0].keys()) if records else []
        rows = [{key: plain(record[key]) for key in columns} for record in records]
        rows, hidden = strip_vectors(rows)
        return {
            "columns": columns,
            "rows": rows,
            "truncated": truncated,
            "hidden": hidden,
            "drawable": _has_nodes(records),
        }

    return read


# ---- drawings -----------------------------------------------------------------------------


def _scrub(items) -> None:
    for item in items:
        if isinstance(item.properties, dict):
            cleaned, _ = strip_vectors([item.properties])
            item.properties.clear()
            item.properties.update(cleaned[0])
            if "emb" in item.properties:
                item.properties["emb"] = HIDDEN
        if isinstance(item.caption, str):
            item.caption = strip_vectors([{"caption": item.caption}])[0][0]["caption"]


def draw(cursor) -> str:
    """Cursor handler: Relate's own page for the answer, with vectors and sealed fields hidden.

    A value-only answer returns a small dark page that carries Relate's own message.
    """
    from relate.viz import render_html, to_visualization_graph

    try:
        graph = to_visualization_graph(cursor)
    except ValueError as exc:
        return message_page(str(exc) or NOT_DRAWABLE)
    _scrub([*graph.nodes, *graph.relationships])
    return render_html(graph, height="100vh", width="100%").data


# ---- one-use tickets ----------------------------------------------------------------------


class VizTickets:
    """A ticket lets one request draw one query, once, within ``ttl_s`` seconds.

    The drawing page is public (an iframe cannot send a bearer token), so the ticket is the
    only credential: random, single use and short lived.
    """

    def __init__(self, ttl_s: float = TICKET_TTL_S, clock: Callable[[], float] = time.monotonic):
        self.ttl_s = ttl_s
        self.clock = clock
        self._tickets: dict[str, tuple[float, str]] = {}

    def issue(self, cypher: str) -> str:
        now = self.clock()
        self._tickets = {t: v for t, v in self._tickets.items() if v[0] > now}
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = (now + self.ttl_s, cypher)
        return ticket

    def redeem(self, ticket: str) -> str | None:
        entry = self._tickets.pop(ticket, None)
        if entry is None or entry[0] <= self.clock():
            return None
        return entry[1]


# ---- in-flight cap ------------------------------------------------------------------------


class ExplorerBusy(RuntimeError):
    """The member (or the household) already has the most explorer reads in flight."""


class ExplorerGate:
    """Refuse, never queue, explorer reads past a per-member and a total cap.

    Plain counters on the event loop: nothing is awaited between the check and the increment.
    """

    def __init__(self, per_member: int = EXPLORER_PER_MEMBER, total: int = EXPLORER_TOTAL):
        self.per_member = per_member
        self.total = total
        self._by_member: Counter = Counter()
        self._in_flight = 0

    @asynccontextmanager
    async def slot(self, member_id: str | None):
        if self._in_flight >= self.total or (
            member_id is not None and self._by_member[member_id] >= self.per_member
        ):
            raise ExplorerBusy("another query is still running")
        self._in_flight += 1
        if member_id is not None:
            self._by_member[member_id] += 1
        try:
            yield
        finally:
            self._in_flight -= 1
            if member_id is not None:
                self._by_member[member_id] -= 1
                if not self._by_member[member_id]:
                    del self._by_member[member_id]
