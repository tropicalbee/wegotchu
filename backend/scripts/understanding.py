"""How well a message is understood: made-up families, their messages, and labelled right answers.

One model call per message. The model's own answers are kept in a file per model and prompt, so a
run that stops (a rate limit) goes on where it was, nothing is asked twice, and a change to the
rules in code is measured without new calls.
"""

import argparse
import asyncio
import hashlib
import json
import tempfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.app.agents import understand as reader
from backend.app.config import Settings
from backend.app.embed.embedder import get_embedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema
from backend.app.llm import client
from backend.app.llm.client import CallLog, get_llm, load_prompt

ROOT = Path(__file__).resolve().parents[2]
SET = Path(__file__).resolve().parent / "understanding_set"
ZONE = ZoneInfo("America/Los_Angeles")
OUTCOMES = ("right", "asked", "ignored", "wrong")


async def build(store: StoreActor, family: dict, embedder) -> None:
    await apply_schema(store, HOUSEHOLD_CONSTRAINTS)
    events = family["events"]
    vectors = embedder.embed(["Busy" if e.get("private") else e["title"] for e in events])

    def at(value):
        return datetime.fromisoformat(value).replace(tzinfo=ZONE).isoformat()

    rows = [
        {
            **{key: e.get(key) for key in ("id", "who", "for", "place", "needs", "belongs_to")},
            "title": "Busy" if e.get("private") else e["title"],
            "visibility": "busy_only" if e.get("private") else "shared",
            "start": at(e["start"]),
            "end": at(e["end"]),
            "emb": vector,
        }
        for e, vector in zip(events, vectors, strict=True)
    ]
    people = [
        {**p, "agent": not p["dependent"], "cares_for": p.get("cares_for") or []}
        for p in family["people"]
    ]
    places = sorted({r["place"] for r in rows if r["place"]})
    await store.transaction(
        [
            (
                (
                    "UNWIND $rows AS row CREATE (:Person {id: row.id, name: row.name, role: row.role, "
                    "is_dependent: row.dependent, can_drive: row.drives, has_agent: row.agent})"
                ),
                {"rows": people},
            ),
            (
                (
                    "UNWIND $rows AS row UNWIND row.cares_for AS other MATCH (a:Person {id: row.id}), "
                    "(b:Person {id: other}) CREATE (a)-[:CARES_FOR]->(b)"
                ),
                {"rows": people},
            ),
            ("UNWIND $rows AS name CREATE (:Location {id: name, name: name})", {"rows": places}),
            (
                (
                    "UNWIND $rows AS row MATCH (p:Person {id: row.who}) "
                    "CREATE (c:Commitment {id: row.id, uid: row.id, title: row.title, owner_id: row.who, "
                    "start: datetime(row.start), end: datetime(row.end), visibility: row.visibility, "
                    "source: 'manual', version: 1, kind: 'event'}) "
                    "SET c.emb = vector(row.emb, 384, FLOAT32) CREATE (p)-[:ATTENDS]->(c)"
                ),
                {"rows": rows},
            ),
            *(
                (
                    f"UNWIND $rows AS row MATCH (c:Commitment {{id: row.id}}), {match}",
                    {"rows": rows},
                )
                for match in (
                    "(l:Location {id: row.place}) CREATE (c)-[:AT]->(l)",
                    "(p:Person {id: row.for}) CREATE (c)-[:FOR]->(p)",
                    (
                        "(p:Person {id: row.who}) WHERE row.needs IS NOT NULL "
                        "CREATE (c)-[:REQUIRES {capability: row.needs}]->(p)"
                    ),
                    "(d:Commitment {id: row.belongs_to}) CREATE (d)-[:DEPENDS_ON]->(c)",
                )
            ),
        ]
    )


def judge(right: list[dict], got: dict) -> str:
    """right: one accepted answer. asked: the app asks back. ignored: a change nobody acts on.
    wrong: the app acts on something else than what was meant."""
    for answer in right:
        if got["kind"] != answer["kind"]:
            # Called by name and not understood, the app asks "Did a plan change?".
            if answer["kind"] == "unclear" and got["kind"] == "other":
                return "right"
            continue
        if got["event"] != answer.get("event") and answer["kind"] in (
            "extend",
            "move",
            "cancel",
            "cover",
        ):
            continue
        times = [(answer.get(key), got.get(key)) for key in ("start", "end")]
        if all(want is None or want == have for want, have in times):
            return "right"
    if got["kind"] in ("extend", "move", "cancel", "cover"):
        return "wrong"
    if got["kind"] in ("unclear", "too_far"):
        return "asked"
    return "ignored" if any(a["kind"] not in ("question", "other") for a in right) else "asked"


class Kept:
    """The model, or the answer it gave to this message in an earlier run."""

    def __init__(self, llm, answer: dict | None) -> None:
        self.llm, self.answer = llm, answer
        self.provider, self.model = llm.provider, llm.model

    async def complete_json(self, *, schema, **kwargs):
        if self.answer is None:
            read = await self.llm.complete_json(schema=schema, **kwargs)
            self.answer = read.model_dump()
        return schema(**self.answer)


async def read_family(family, settings, cache_file, limit, only):
    embedder = get_embedder(settings)
    llm = get_llm(settings, CallLog(10_000))
    cache = {}
    if cache_file.exists():
        for line in cache_file.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            cache[row["id"]] = row["answer"]
    messages = [m for m in family["messages"] if only is None or m["id"] in only]
    results = {}
    gate, lock = asyncio.Semaphore(limit), asyncio.Lock()
    with tempfile.TemporaryDirectory(dir=cache_file.parent, ignore_cleanup_errors=True) as folder:
        store = StoreActor(Path(folder) / "household")
        await store.start()
        try:
            await build(store, family, embedder)

            async def one(message):
                kept = Kept(llm, cache.get(message["id"]))
                async with gate:
                    read = await reader.understand(
                        store,
                        embedder,
                        kept,
                        message["text"],
                        today=date.fromisoformat(family["today"]),
                        reporter=message["from"],
                    )
                got = {"kind": read.kind, "event": None, "start": None, "end": None}
                if read.match is not None:
                    change = read.match.change
                    got |= {"kind": change.kind, "event": read.match.commitment_id}
                    for key, value in (("start", change.new_start), ("end", change.new_end)):
                        got[key] = f"{value.astimezone(ZONE):%H:%M}" if value else None
                results[message["id"]] = got
                if message["id"] not in cache:
                    async with lock:
                        with cache_file.open("a", encoding="utf-8") as out:
                            row = {"id": message["id"], "answer": kept.answer}
                            out.write(json.dumps(row) + "\n")

            done = await asyncio.gather(*(one(m) for m in messages), return_exceptions=True)
        finally:
            await store.close()
    errors = Counter(type(r).__name__ for r in done if isinstance(r, Exception))
    if errors:
        print(f"{family['family']}: not answered {dict(errors)}", flush=True)
    return [
        {
            **m,
            "family": family["family"],
            "got": results[m["id"]],
            "outcome": judge(m["right"], results[m["id"]]),
        }
        for m in messages
        if m["id"] in results
    ]


def summary(rows: list[dict]) -> str:
    def line(name, some):
        counts = Counter(r["outcome"] for r in some)
        shares = " | ".join(f"{counts[o]} ({100 * counts[o] / len(some):.0f}%)" for o in OUTCOMES)
        return f"| {name} | {len(some)} | {shares} |"

    lines = [
        "| Messages | Count | Right | Asked back | Ignored | Did the wrong thing |",
        "| --- | --- | --- | --- | --- | --- |",
        line("All", rows),
    ]
    dangerous = [r for r in rows if r["danger"]]
    if dangerous:
        lines.append(line("Dangerous if misread", dangerous))
    for key in ("type", "family"):
        for name in sorted({r[key] for r in rows}):
            lines.append(line(f"{key}: {name}", [r for r in rows if r[key] == name]))
    return "\n".join(lines)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("nvidia", "groq", "gemini"), required=True)
    parser.add_argument("--model", default="", help="another model than the provider's default")
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--set", type=Path, default=SET)
    parser.add_argument("--out", type=Path, default=ROOT / ".scratch/understanding")
    parser.add_argument("--parallel", type=int, default=3)
    parser.add_argument("--misses", action="store_true", help="print what was not right (dev only)")
    args = parser.parse_args()
    # Nobody is waiting here, so sit out a per-minute limit; a daily one still stops at once.
    client.LLM_MAX_WAIT_S = 65.0
    settings = Settings(llm_provider=args.provider, llm_model=args.model, embeddings="mock")
    prompt = hashlib.sha256(load_prompt("understand").encode()).hexdigest()[:8]
    args.out.mkdir(parents=True, exist_ok=True)
    split = json.loads((args.set / "split.json").read_text(encoding="utf-8"))
    rows = []
    for path in sorted(args.set.glob("family_*.json")):
        family = json.loads(path.read_text(encoding="utf-8"))
        only = {
            m["id"]
            for m in family["messages"]
            if (m["id"] in split["test"]) == (args.split == "test")
        }
        if only:
            cache = (
                args.out
                / f"answers-{settings.effective_model.replace('/', '_')}-{prompt}-{family['family']}.jsonl"
            )
            rows += await read_family(family, settings, cache, args.parallel, only)
            print(f"{family['family']}: {len(rows)} so far", flush=True)
    print(f"\n{args.split}, {settings.effective_model}, prompt {prompt}\n\n{summary(rows)}")
    model = settings.effective_model.replace("/", "_")
    (args.out / f"{args.split}-{model}-{prompt}.json").write_text(
        json.dumps(rows, indent=1), encoding="utf-8"
    )
    if args.misses and args.split == "dev":
        for r in rows:
            if r["outcome"] != "right":
                print(
                    f"{r['outcome']:8}{r['id']} {r['from']}: {r['text']}\n         got {r['got']}\n         right {r['right']}"
                )


if __name__ == "__main__":
    asyncio.run(main())
