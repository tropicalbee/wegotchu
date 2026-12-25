"""Run a small, isolated graph-versus-flat evaluation on the fictional seed."""

import argparse
import asyncio
import json
import subprocess
import sys
import traceback
from datetime import date
from pathlib import Path
from time import perf_counter

from backend.app.agents.baseline import run_baseline
from backend.app.agents.coordinator import RunContext, run_graph
from backend.app.agents.disruption import fix_day
from backend.app.config import Settings
from backend.app.embed.embedder import get_embedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.household import build_household
from backend.app.graph.private import PrivateStore, build_private
from backend.app.graph.vault import KeyRing
from backend.app.ingest.seed import load_seed
from backend.app.llm import client
from backend.app.llm.client import CallLog, get_llm
from backend.app.planning.cascade import find_cascade, followed_flexibility, new_violations
from backend.app.planning.models import PlanChange

ROOT = Path(__file__).resolve().parents[2]
DAY = date(2026, 12, 15)


async def evaluate_scenario(text, directory, settings):
    directory = Path(directory)
    if directory.exists():
        raise FileExistsError(f"evaluation store already exists: {directory}")
    directory.mkdir(parents=True, exist_ok=False)
    seed_dir = ROOT / "seed"
    seed = load_seed(seed_dir)
    keys = KeyRing(directory / "keys")
    household = StoreActor(directory / "household")
    actors = [household]
    private = {}
    embedder = get_embedder(settings)
    try:
        await household.start()
        await build_household(household, seed, seed_dir, embedder, keys=keys)
        for person in seed.household.people:
            if person.has_agent:
                actor = StoreActor(directory / "private" / person.id)
                actors.append(actor)
                await actor.start()
                keys.ensure_key(person.id)
                store = PrivateStore(actor, person.id, keys)
                await build_private(store, seed.private[person.id])
                private[person.id] = store
        rows = await household.read("MATCH (c:Commitment) RETURN c.id AS id, c.uid AS uid")
        by_uid = {
            c.commitment_uid: c.flexibility
            for data in seed.private.values()
            for c in data.constraints
        }
        truth = {r["id"]: by_uid.get(r["uid"], "fixed") for r in rows}
        # The day the app itself would take the message to be about.
        day = await fix_day(household, text, today=DAY)
        row = {
            "scenario": text,
            "events_broken": None,
            "fix_needed": None,
            "graph_flexibility_agrees": None,
            "graph_flexibility_coverage": {"reported": 0, "total": len(truth)},
        }
        for side in ("graph", "baseline"):
            log = CallLog(settings.llm_max_calls_per_run)
            started = perf_counter()
            metrics = {
                "proposed": None,
                "day_works": None,
                "valid_plan": None,
                "violation_count": None,
                "rules": [],
                "overloaded": None,
                "model_calls": 0,
                "wall_seconds": 0.0,
                "error": None,
            }
            result = None
            try:
                ctx = RunContext(
                    household=household,
                    private=private if side == "graph" else {},
                    embedder=embedder,
                    llm=get_llm(settings, log),
                    settings=settings,
                    log=log,
                )
                if side == "graph":
                    result, tools = await run_graph(ctx, text, day=day)
                    row["events_broken"] = len({b.commitment_id for b in tools.breaks})
                    row["graph_flexibility_coverage"]["reported"] = len(tools.flexibility)
                    if tools.flexibility:
                        row["graph_flexibility_agrees"] = all(
                            truth.get(key) == value for key, value in tools.flexibility.items()
                        )
                else:
                    result = await run_baseline(ctx, text, day=day, flexibility=truth)
                metrics["valid_plan"] = any(
                    p.sandbox.valid and p.score.valid and not p.rejected_for for p in result.plans
                )
                if result.plans:
                    plan = result.plans[0]
                    metrics["violation_count"] = len(plan.sandbox.violations)
                    metrics["rules"] = sorted({v.rule for v in plan.sandbox.violations})
                    metrics["overloaded"] = bool(plan.score.fairness_label)
            except Exception as exc:  # noqa: BLE001 - retain failed runs in the results
                metrics["error"] = type(exc).__name__
                traceback.print_exc()
            if result is not None:
                try:
                    change = result.match.change
                    trigger = PlanChange(
                        kind="drop" if change.kind == "cancel" else change.kind,
                        commitment_id=result.match.commitment_id,
                        new_start=change.new_start,
                        new_end=change.new_end,
                    )
                    # The graph side offers only plans it did not reject.
                    offered = [p for p in result.plans if side == "baseline" or not p.rejected_for]
                    changes = offered[0].changes if offered else []
                    cascade = await find_cascade(household, [trigger], day)
                    supports = {b.commitment_id for b in cascade if b.reason == "support"}
                    if side == "graph":
                        row["fix_needed"] = bool(
                            cascade or await new_violations(household, day, trigger)
                        )
                    metrics["proposed"] = bool(offered)
                    flexibility = followed_flexibility(truth, changes, supports)
                    try:
                        metrics["day_works"] = not await new_violations(
                            household, day, trigger, changes, flexibility
                        )
                    except (KeyError, ValueError):  # a plan naming things that do not exist
                        metrics["day_works"] = False
                except Exception as exc:  # noqa: BLE001 - retain failed runs in the results
                    metrics["error"] = type(exc).__name__
                    traceback.print_exc()
            metrics["model_calls"] = log.count
            metrics["wall_seconds"] = round(perf_counter() - started, 3)
            row[side] = metrics
        return row
    finally:
        for actor in reversed(actors):
            await actor.close()


def render_markdown(results, command):
    lines = [
        "# Evaluation",
        "",
        f"Provider: {results['provider']}; model: {results['model']}; date: {results['date']}.",
        "",
        f"Command: `{command}`",
        "",
        f"{len(results['scenarios'])} fictional scenarios from one household.",
        "One run per scenario and side; no statistical generalization.",
        "The baseline was scored with true flexibility, which was never shown to its model.",
        "",
        (
            "| Scenario | Side | Fix needed | Proposed a plan | Day works afterwards | Rules broken "
            "| Leans on someone again | AI calls | Seconds | Error |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in results["scenarios"]:
        for side in ("graph", "baseline"):
            m = row[side]
            lines.append(
                f"| {row['scenario']} | {side} | {row['fix_needed']} | {m['proposed']} "
                f"| {m['day_works']} | {', '.join(m['rules']) or '-'} | {m['overloaded']} "
                f"| {m['model_calls']} | {m['wall_seconds']} | {m['error'] or '-'} |"
            )
    total = len(results["scenarios"])
    for side in ("graph", "baseline"):
        metrics = [r[side] for r in results["scenarios"]]
        lines.append(
            f"| Total | {side} | - | {sum(m['proposed'] is True for m in metrics)} "
            f"| {sum(m['day_works'] is True for m in metrics)} of {total} | - "
            f"| {sum(m['overloaded'] is True for m in metrics)} "
            f"| {sum(m['model_calls'] for m in metrics)} "
            f"| {sum(m['wall_seconds'] for m in metrics):.3f} "
            f"| {sum(m['error'] is not None for m in metrics)} |"
        )
    return "\n".join(lines) + "\n"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("mock", "nvidia", "groq", "gemini"), required=True)
    parser.add_argument("--embeddings", choices=("mock", "local"), default="mock")
    parser.add_argument("--out", type=Path, default=ROOT / "documentation")
    parser.add_argument("--stores", type=Path, default=ROOT / ".scratch/codex/eval")
    args = parser.parse_args()
    targets = [args.out / "evaluation-results.json", args.out / "EVALUATION.md"]
    if any(path.exists() for path in targets) or args.stores.exists():
        raise FileExistsError("evaluation outputs or store directory already exist")
    # Nobody is waiting here, so sit out a per-minute limit; a daily one still stops at once.
    client.LLM_MAX_WAIT_S = 65.0
    settings = Settings(llm_provider=args.provider, llm_model="", embeddings=args.embeddings)
    # Fail before the expensive run if the provider is not configured.
    get_llm(settings, CallLog(settings.llm_max_calls_per_run))
    scenarios = json.loads(
        (ROOT / "backend/scripts/eval_scenarios.json").read_text(encoding="utf-8")
    )
    rows = []
    for index, text in enumerate(scenarios, 1):
        rows.append(await evaluate_scenario(text, args.stores / f"scenario-{index}", settings))
        print(f"completed scenario {index}/{len(scenarios)}", flush=True)
    results = {
        "provider": settings.llm_provider,
        "model": settings.effective_model,
        "date": date.today().isoformat(),
        "scenarios": rows,
    }
    # "python", not sys.executable: the file is public and must not name anyone's folders.
    command = subprocess.list2cmdline(["python", "-m", "backend.scripts.evaluate", *sys.argv[1:]])
    args.out.mkdir(parents=True, exist_ok=True)
    targets[0].write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    targets[1].write_text(render_markdown(results, command), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
