"""Judge-facing commands, using actors for every directory store."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from ..graph.actor import StoreActor

ROOT = Path(__file__).resolve().parents[3]
# HashEmbedder is lexical, so the mock demo uses the seeded commitment title.
DEMO_TEXT_MOCK = "Sarah's weekly sync is running till 18:30"
DEMO_TEXT_LOCAL = "Sarah's meeting is running till 18:30"


def format_table(rows: list[dict[str, Any]]) -> str:
    """Render query results without a terminal or a table dependency."""
    if not rows:
        return "(no rows)"
    columns = list(rows[0])
    cells = [[str(row.get(column, "")).replace("\n", "\\n") for column in columns] for row in rows]
    widths = [max(len(column), *(len(row[i]) for row in cells)) for i, column in enumerate(columns)]

    def line(values):
        return " | ".join(value.ljust(width) for value, width in zip(values, widths, strict=True))

    return "\n".join(
        [line(columns), "-+-".join("-" * width for width in widths), *map(line, cells)]
    )


def _require_new(path: Path) -> None:
    if path.exists():
        raise FileExistsError(f"output already exists: {path}")


@asynccontextmanager
async def _household(directory: Path):
    path = Path(directory) / "household"
    if not path.is_dir():
        raise FileNotFoundError(f"household store does not exist: {path}")
    actor = StoreActor(path, read_only=True)
    try:
        await actor.start()
        yield actor
    finally:
        await actor.close()


async def query(
    directory: Path, query_file: Path, run_id: str | None = None
) -> list[dict[str, Any]]:
    """Execute a read-only file and print an aligned table; propagate database errors."""
    cypher = Path(query_file).read_text(encoding="utf-8")
    async with _household(directory) as actor:
        rows = await actor.read(cypher, {"run_id": run_id})
    print(format_table(rows))
    return rows


async def viz(directory: Path, out: Path) -> Path:
    """Render up to 500 nodes and 500 relationships into a new HTML file."""
    out = Path(out)
    _require_new(out)
    async with _household(directory) as actor:
        nodes, relationships = await _snapshot(actor, limit=500)
    await asyncio.to_thread(_render_viz, out, nodes, relationships)
    print(f"visualization: {out}")
    return out


def _identifier(name: str) -> str:
    # Labels and relationship types come from the graph, not query syntax.
    return "`" + name.replace("`", "``") + "`"


async def _snapshot(actor, *, limit: int | None = None) -> tuple[list[dict], list[dict]]:
    suffix = f" LIMIT {limit}" if limit is not None else ""
    nodes = await actor.read(
        "MATCH (n) RETURN id(n) AS id, labels(n) AS labels, properties(n) AS properties" + suffix
    )
    relationships = await actor.read(
        "MATCH (a)-[r]->(b) RETURN id(a) AS start, id(b) AS end, "
        "type(r) AS type, properties(r) AS properties" + suffix
    )
    return nodes, relationships


def _populate(conn, nodes: list[dict], relationships: list[dict]) -> None:
    """Recreate graph entities using parameterised UNWIND statements."""
    try:
        conn.autocommit = False
        identity = {}
        grouped_nodes = defaultdict(list)
        grouped_relationships = defaultdict(list)
        for node in nodes:
            grouped_nodes[tuple(sorted(node["labels"]))].append(node)
        for labels, rows in grouped_nodes.items():
            label_text = "".join(":" + _identifier(label) for label in labels)
            result = conn.execute(
                f"UNWIND $rows AS row CREATE (n{label_text}) SET n = row.properties "
                "RETURN row.id AS old_id, id(n) AS new_id",
                {"rows": rows},
            )
            # Keep identity mapping outside the graph so the exported properties
            # have no tool-specific bookkeeping fields.
            for record in result.fetchall():
                data = record.data()
                identity[data["old_id"]] = data["new_id"]
        for rel in relationships:
            # A capped visualization can include endpoints outside its node set.
            if rel["start"] not in identity or rel["end"] not in identity:
                continue
            grouped_relationships[rel["type"]].append(
                {
                    "start": identity[rel["start"]],
                    "end": identity[rel["end"]],
                    "properties": rel["properties"],
                }
            )
        for kind, rows in grouped_relationships.items():
            conn.execute(
                "UNWIND $rows AS row MATCH (a), (b) "
                "WHERE id(a) = row.start AND id(b) = row.end "
                f"CREATE (a)-[r:{_identifier(kind)}]->(b) SET r = row.properties",
                {"rows": rows},
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _render_viz(out: Path, nodes: list[dict], relationships: list[dict]) -> None:
    import relate
    from relate.viz import render_html, to_visualization_graph

    conn = relate.connect(":memory:")
    try:
        _populate(conn, nodes, relationships)
        # StoreActor deliberately returns plain data; this thread-local memory
        # graph restores native graph entities for Relate's visualization API.
        result = conn.execute("MATCH (n) OPTIONAL MATCH (n)-[r]->(b) RETURN n, r, b")
        html = render_html(to_visualization_graph(result)).data
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as stream:
            stream.write(html)
    finally:
        conn.close()


def _write_export(out: Path, nodes: list[dict], relationships: list[dict]) -> None:
    """Open, populate and close the one-file target on this thread only."""
    import relate

    _require_new(out)
    conn = relate.connect(str(out))
    try:
        _populate(conn, nodes, relationships)
        conn.flush()
    finally:
        conn.close()


async def export(directory: Path, out: Path) -> Path:
    """Copy every household node and relationship into a new portable .rl file."""
    out = Path(out)
    _require_new(out)
    if out.suffix != ".rl":
        raise ValueError(f"export output must have a .rl suffix: {out}")
    async with _household(directory) as actor:
        nodes, relationships = await _snapshot(actor)
    out.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(_write_export, out, nodes, relationships)
    print(f"export: {out}")
    return out


async def checkpoint(directory: Path) -> None:
    """Flush and close every household and private store without rebuilding data."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"data directory does not exist: {directory}")
    household = directory / "household"
    if not household.is_dir():
        raise FileNotFoundError(f"household store does not exist: {household}")
    paths = [household]
    private = directory / "private"
    if private.is_dir():
        paths.extend(sorted(path for path in private.iterdir() if path.is_dir()))
    for path in paths:
        actor = StoreActor(path)
        try:
            await actor.start()
            await actor.flush()
        finally:
            await actor.close()
        print(f"checkpoint: {path}")


async def demo_data(out: Path, *, embedder: str = "mock") -> str:
    """Build fresh fictional stores, negotiate a mock plan, approve it and apply it."""
    from ..agents.baseline import run_baseline
    from ..agents.coordinator import RunContext, run_graph_mode
    from ..config import Settings
    from ..embed.embedder import get_embedder
    from ..graph.household import build_household
    from ..graph.private import PrivateStore, build_private
    from ..graph.vault import KeyRing
    from ..ingest.seed import load_seed
    from ..llm.client import CallLog
    from ..llm.mock import MockLLM
    from ..planning.apply import affected_people, apply_plan, record_approval
    from ..planning.provenance import link_comparison

    out = Path(out)
    _require_new(out)
    if embedder not in ("mock", "local"):
        raise ValueError("embedder must be mock or local")
    settings = Settings(
        _env_file=None,
        llm_provider="mock",
        llm_model="mock-1",
        llm_max_calls_per_run=200,
        embeddings=embedder,
        relate_snapshot_format="json",
        data_dir=out,
    )
    embedding = get_embedder(settings)
    seed_dir = ROOT / "seed"
    seed = load_seed(seed_dir)
    out.mkdir(parents=True, exist_ok=False)
    household = StoreActor(out / "household")
    private = {}
    keys = KeyRing(out / "keys")
    actors = [household]
    try:
        await household.start()
        await build_household(household, seed, seed_dir, embedding, keys=keys)
        for person in seed.household.people:
            if not person.has_agent:
                continue
            path = out / "private" / person.id
            path.parent.mkdir(parents=True, exist_ok=True)
            actor = StoreActor(path)
            actors.append(actor)
            await actor.start()
            keys.ensure_key(person.id)
            store = PrivateStore(actor, person.id, keys)
            private[person.id] = store
            await build_private(store, seed.private[person.id])
        log = CallLog(settings.llm_max_calls_per_run)
        ctx = RunContext(
            household=household,
            private=private,
            embedder=embedding,
            llm=MockLLM(log),
            settings=settings,
            log=log,
        )
        text = DEMO_TEXT_MOCK
        result = await run_graph_mode(ctx, text, day=seed.household.date)
        baseline = await run_baseline(ctx, text, day=seed.household.date)
        await link_comparison(household, result.run_id, baseline.run_id)
        if not result.plans:
            raise RuntimeError("mock run produced no plans")
        plan = result.plans[0]
        if not plan.sandbox.valid or not plan.score.valid or plan.rejected_for:
            raise RuntimeError("mock run produced no acceptable top plan")
        for person_id in await affected_people(household, plan.plan_id):
            await record_approval(household, plan.plan_id, person_id, "approve")
        await apply_plan(household, plan.plan_id, private=private)
        for actor in actors:
            await actor.flush()
    finally:
        # Closing every actor matters even when a previous close raises.
        outcomes = await asyncio.gather(
            *(actor.close() for actor in actors), return_exceptions=True
        )
        errors = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
        if errors:
            raise errors[0]
    print(f"run: {result.run_id}")
    return result.run_id
