import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from backend.app.agents.coordinator import RunContext, ToolCall, run_graph, run_graph_mode
from backend.app.agents.tools import CoordinatorTools
from backend.app.config import COORDINATOR_MAX_STEPS, Settings
from backend.app.embed.embedder import HashEmbedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.private import PrivateStore, build_private
from backend.app.graph.vault import KeyRing
from backend.app.ingest.seed import load_seed
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM
from backend.app.planning.provenance import write_run


def test_graph_run_and_privacy(household_store, seed_dir, tmp_path, private_store):
    async def scenario():
        household = await household_store()
        private = {}
        seed = load_seed(seed_dir)
        try:
            for person_id, data in seed.private.items():
                store = private_store(person_id)
                await store.start()
                private[person_id] = store
                await build_private(store, data)
            log = CallLog(40)

            class WithBadCalls:
                provider, model = "mock", "mock-1"

                async def complete_json(self, **kwargs):
                    response = await MockLLM(log).complete_json(**kwargs)
                    if kwargs["purpose"] == "coordinator_step" and not any(
                        r.purpose == "parse_disruption" for r in log.records
                    ):
                        response.calls.extend(
                            [
                                ToolCall(tool="unknown", args={}),
                                ToolCall(tool="ledger", args={"bad": "argument"}),
                            ]
                        )
                    return response

            ctx = RunContext(
                household=household,
                private=private,
                embedder=HashEmbedder(),
                llm=WithBadCalls(),
                settings=Settings(embeddings="mock"),
                log=log,
            )
            result, tools = await run_graph(ctx, "Sarah's weekly sync is running till 18:30")
            assert result.plans and result.plans[0].sandbox.valid
            assert result.plans[0].rejected_for is None
            changes = result.plans[0].changes
            assert any(c.kind == "reassign" and c.to_person_id == "william" for c in changes)
            assert sum(c.kind == "move" for c in changes) == 2
            assert any(p.rejected_for == "fairness" for p in result.plans)
            assert any(p.rejected_for == "invalid" for p in result.plans)
            calls = await household.read(
                "MATCH (:Run {id: $id})-[r:CALLED]->(:Message) RETURN r.step AS step, r.tool AS tool ORDER BY r.step",
                {"id": result.run_id},
            )
            assert calls and calls[-1]["tool"] == "finish"
            assert any(row["tool"] == "unknown" for row in calls)
            plan_id = result.plans[0].plan_id
            saved = tools.answered[plan_id]
            tools.answered[plan_id] = set()
            refused = await tools.execute("finish", {"plan_ids": [plan_id], "explanation": "test"})
            assert not refused["ok"] and "affected" in refused["error"]
            tools.answered[plan_id] = saved
            assert len({r["step"] for r in calls}) <= 12
            assert any(row["tool"] == "propose_plan" for row in calls)
            assert any(row["tool"] == "ask" and row["step"] > 5 for row in calls)
            for relation in ("BROKE", "VIOLATES", "REJECTED_FOR", "CHOSEN_OVER"):
                rows = await household.read(f"MATCH ()-[r:{relation}]->() RETURN count(r) AS n")
                assert rows[0]["n"] > 0
            advocates = await household.read(
                "MATCH (m:Message {from_agent: $name}) RETURN m.kind AS kind",
                {"name": "advocate:sophie"},
            )
            assert advocates and {r["kind"] for r in advocates} >= {"accept", "reject"}
            for value in vars(tools).values():
                assert not (
                    isinstance(value, (StoreActor, PrivateStore)) and "private" in value.path
                )
            secrets = [
                constraint.private_text
                for data in seed.private.values()
                for constraint in data.constraints
            ]
            for agent in ("coordinator", "disruption"):
                assert all(
                    secret not in prompt for prompt in log.prompts(agent) for secret in secrets
                )
            assert not any(
                name in Path("backend/app/agents/coordinator.py").read_text().casefold()
                for name in ('"william"', '"emma"', '"ellie"')
            )
            rows = await household.read(
                "MATCH (:Run {id: $id})-[:PROPOSED]->(:Plan)-[:HAS_CHANGE]->(c:Change) RETURN count(c) AS n",
                {"id": result.run_id},
            )
            assert rows[0]["n"] > 0
        finally:
            for actor in private.values():
                await actor.close()
            await household.close()

    asyncio.run(scenario())


def test_read_graph_rejects_writes(household_store):
    async def scenario():
        household = await household_store()
        try:
            tools = CoordinatorTools(
                household,
                {},
                {},
                HashEmbedder(),
                MockLLM(CallLog(1)),
                __import__("datetime").date(2026, 12, 15),
                "run",
            )
            before = await household.read("MATCH (n) RETURN count(n) AS n")
            result = await tools.execute(
                "read_graph", {"cypher": "CREATE (:Person {id: 'bad'})", "params": {}}
            )
            assert result["ok"] is False and result["error"]
            assert await household.read("MATCH (n) RETURN count(n) AS n") == before
            assert not (await tools.execute("not_a_tool", {}))["ok"]
            assert not (await tools.execute("ledger", {"bad": "args"}))["ok"]
        finally:
            await household.close()

    asyncio.run(scenario())


def test_budget_stops_after_three_calls(household_store, seed_dir, tmp_path, private_store):
    async def scenario():
        household = await household_store()
        private = {}
        try:
            for person_id, data in load_seed(seed_dir).private.items():
                store = private_store(person_id)
                await store.start()
                private[person_id] = store
                await build_private(store, data)
            log = CallLog(3)
            ctx = RunContext(
                household=household,
                private=private,
                embedder=HashEmbedder(),
                llm=MockLLM(log),
                settings=Settings(llm_max_calls_per_run=3),
                log=log,
            )
            result = await run_graph_mode(ctx, "Sarah's weekly sync is running till 18:30")
            assert log.count == 3
            assert len(result.plans) < 3
            messages = await household.read("MATCH (m:Message) RETURN m.public_text AS text")
            assert any("budget" in row["text"].lower() for row in messages)
        finally:
            for actor in private.values():
                await actor.close()
            await household.close()

    asyncio.run(scenario())


@asynccontextmanager
async def seeded_context(household_store, seed_dir, tmp_path, llm_factory, max_calls=200):
    household = await household_store()
    private = {}
    try:
        for person_id, data in load_seed(seed_dir).private.items():
            keys = KeyRing(tmp_path / "keys")
            keys.ensure_key(person_id)
            store = PrivateStore(StoreActor(tmp_path / "private" / person_id), person_id, keys)
            await store.start()
            private[person_id] = store
            await build_private(store, data)
        log = CallLog(max_calls)
        ctx = RunContext(
            household=household,
            private=private,
            embedder=HashEmbedder(),
            llm=llm_factory(log),
            settings=Settings(embeddings="mock"),
            log=log,
        )
        yield ctx, household
    finally:
        for actor in private.values():
            await actor.close()
        await household.close()


DISRUPTION = "Sarah's weekly sync is running till 18:30"
START = datetime.fromisoformat("2026-12-15T16:30:00-08:00")
END = datetime.fromisoformat("2026-12-15T17:15:00-08:00")


def test_expected_plans_and_provenance(household_store, seed_dir, tmp_path):
    async def scenario():
        async with seeded_context(household_store, seed_dir, tmp_path, MockLLM) as (ctx, store):
            result, tools = await run_graph(ctx, DISRUPTION)
            best = result.plans[0]
            assert best.sandbox.valid and best.rejected_for is None
            assert best.score.fairness_label is None
            got = {
                (c.kind, c.commitment_id, c.to_person_id, c.new_start, c.new_end)
                for c in best.changes
            }
            assert got == {
                ("move", "ellie-appointment@wegotchu|2026-12-15", None, START, END),
                ("move", "ellie-ride@wegotchu|2026-12-15", None, START, END),
                ("reassign", "sophie-pickup@wegotchu|2026-12-15", "william", None, None),
            }
            others = result.plans[1:]
            assert others and all(
                p.score.total >= best.score.total for p in others if p.sandbox.valid
            )
            emma = [p for p in result.plans if p.rejected_for == "fairness"]
            assert emma and emma[0].score.fairness_label == "overloaded: Emma covered 3 of last 4"
            invalid = [p for p in result.plans if p.rejected_for == "invalid"]
            assert invalid and any(
                v.rule == "double_booking" for v in invalid[0].sandbox.violations
            )
            run = await store.read(
                "MATCH (r:Run {id: $id}) RETURN r.mode AS mode, r.llm_provider AS provider",
                {"id": result.run_id},
            )
            assert run == [{"mode": "graph", "provider": "mock"}]
            broke = await store.read(
                "MATCH (:Run {id: $id})-[b:BROKE]->(c:Commitment) RETURN c.title AS title, b.hop AS hop",
                {"id": result.run_id},
            )
            assert any(row["title"] == "Sophie school pickup" for row in broke)
            rejected = await store.read(
                "MATCH (:Plan)-[r:REJECTED_FOR {reason: 'fairness'}]->(p:Person) RETURN p.name AS name"
            )
            assert rejected == [{"name": "Emma"}]
            chosen = await store.read(
                "MATCH (a:Plan {id: $id})-[c:CHOSEN_OVER]->(:Plan) RETURN count(c) AS n",
                {"id": best.plan_id},
            )
            assert chosen[0]["n"] == len(tools.plans) - 1
            violates = await store.read(
                "MATCH (:Plan)-[:VIOLATES]->(v:Violation {rule: 'double_booking'}) RETURN count(v) AS n"
            )
            assert violates[0]["n"] > 0
            affects = await store.read(
                "MATCH (:Disruption)-[a:AFFECTS]->(c:Commitment) RETURN a.kind AS kind, c.title AS title"
            )
            assert affects == [{"kind": "extend", "title": "Weekly sync"}]

    asyncio.run(scenario())


def test_william_is_asked_again_about_moved_ride(household_store, seed_dir, tmp_path):
    async def scenario():
        async with seeded_context(household_store, seed_dir, tmp_path, MockLLM) as (ctx, store):
            result, tools = await run_graph(ctx, DISRUPTION)
            order = [(m["kind"], m["from_agent"], m["to_agent"]) for m in tools.messages]
            counter = order.index(("counter", "ellie", "coordinator"))
            first_ask = order.index(("request", "coordinator", "william"))
            later_asks = [
                i
                for i, m in enumerate(order)
                if m == ("request", "coordinator", "william") and i > counter
            ]
            assert first_ask < counter and later_asks
            stored = await store.read(
                "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message {to_agent: 'william', kind: 'request'}) "
                "RETURN count(m) AS n",
                {"id": result.run_id},
            )
            assert stored[0]["n"] >= 2
            ride = "ellie-ride@wegotchu|2026-12-15"
            about = await store.read(
                "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message {to_agent: 'william', kind: 'request'})"
                "-[:ABOUT]->(c:Commitment) RETURN c.id AS id",
                {"id": result.run_id},
            )
            assert ride in {row["id"] for row in about}
            prompts = [p for p in ctx.log.prompts(agent="william") if '"plan_changes"' in p]
            assert prompts and ride in prompts[-1] and "16:30:00-08:00" in prompts[-1]
            assert "sophie-pickup@wegotchu|2026-12-15" in prompts[-1]
            best = result.plans[0].plan_id
            assert "william" in tools.affected[best]
            tools.answered[best] = set()
            refused = await tools.execute("finish", {"plan_ids": [best], "explanation": "x"})
            assert not refused["ok"] and "william" in refused["error"]

    asyncio.run(scenario())


def test_run_stops_at_step_limit_without_finish(household_store, seed_dir, tmp_path):
    class NeverFinishes:
        provider, model = "mock", "mock-1"

        def __init__(self, log):
            self.inner = MockLLM(log)
            self.coordinator_steps = 0

        async def complete_json(self, **kwargs):
            response = await self.inner.complete_json(**kwargs)
            if kwargs["purpose"] == "coordinator_step":
                self.coordinator_steps += 1
                for call in response.calls:
                    if call.tool == "finish":
                        call.tool, call.args = "ledger", {"person_id": "sarah"}
            return response

    async def scenario():
        holder = {}

        def factory(log):
            holder["llm"] = NeverFinishes(log)
            return holder["llm"]

        async with seeded_context(household_store, seed_dir, tmp_path, factory) as (ctx, _store):
            result, tools = await run_graph(ctx, DISRUPTION)
            assert holder["llm"].coordinator_steps == COORDINATOR_MAX_STEPS == 12
            assert not tools.finished
            assert result.plans and result.plans[0].sandbox.valid
            assert result.plans[0].rejected_for is None

    asyncio.run(scenario())


def test_message_timestamps_strictly_increase_and_write_run_is_explicit(
    household_store, seed_dir, tmp_path
):
    async def scenario():
        async with seeded_context(household_store, seed_dir, tmp_path, MockLLM) as (ctx, store):
            result, tools = await run_graph(ctx, DISRUPTION)
            stamps = [m["ts"] for m in tools.messages]
            assert stamps == sorted(set(stamps)) and len(stamps) > 10
            rows = await store.read(
                "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message) "
                "RETURN m.public_text AS text ORDER BY m.ts",
                {"id": result.run_id},
            )
            assert [r["text"] for r in rows] == [m["public_text"] for m in tools.messages]
            assert rows[0]["text"] == "Match the disruption."
            # write_run needs only explicit data, no coordinator or context objects.
            other = result.model_copy(update={"run_id": "explicit-run"})
            await write_run(
                store,
                other,
                text="explicit",
                trigger=tools.trigger,
                messages=[
                    {
                        "from_agent": "coordinator",
                        "to_agent": "coordinator",
                        "kind": "info",
                        "public_text": "hello",
                        "ts": "2026-12-15T10:00:00+00:00",
                    }
                ],
                plans=[],
                provider="mock",
                model="mock-1",
            )
            found = await store.read(
                "MATCH (:Run {id: 'explicit-run'})-[:HAS_MESSAGE]->(m:Message) RETURN m.public_text AS t"
            )
            assert found == [{"t": "hello"}]

    asyncio.run(scenario())


def test_models_resolve_without_importing_coordinator():
    code = (
        "import sys; "
        "from backend.app.planning.models import RankedPlan; "
        "assert 'backend.app.agents.coordinator' not in sys.modules; "
        "p = RankedPlan.model_validate(dict(plan_id='p', changes=[], "
        "sandbox=dict(valid=True, violations=[]), "
        "score=dict(total=1.0, terms={}, fairness_label=None, valid=True))); "
        "assert p.score.total == 1.0"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr


def test_person_reject_becomes_declined_plan(household_store, seed_dir, tmp_path, private_store):
    async def scenario():
        household = await household_store()
        private = {}
        try:
            for person_id, data in load_seed(seed_dir).private.items():
                if person_id == "william":
                    limit = data.limits[0].model_copy(
                        update={"text": "Weekly cap reached: no extra pickups."}
                    )
                    data = data.model_copy(update={"limits": [limit]})
                store = private_store(person_id)
                await store.start()
                private[person_id] = store
                await build_private(store, data)
            log = CallLog(200)
            ctx = RunContext(
                household=household,
                private=private,
                embedder=HashEmbedder(),
                llm=MockLLM(log),
                settings=Settings(embeddings="mock"),
                log=log,
            )
            result = await run_graph_mode(ctx, DISRUPTION)
            rows = await household.read(
                "MATCH (:Run {id: $id})-[:PROPOSED]->(:Plan)-[r:REJECTED_FOR {reason: 'declined'}]->"
                "(p:Person) RETURN p.id AS person",
                {"id": result.run_id},
            )
            assert rows == [{"person": "william"}]
            declined = [p for p in result.plans if p.rejected_for == "declined"]
            assert declined and declined[0].changes[0].to_person_id == "william"
        finally:
            for actor in private.values():
                await actor.close()
            await household.close()

    asyncio.run(scenario())


def test_add_message_orders_even_with_a_frozen_clock(monkeypatch):
    from datetime import UTC

    from backend.app.agents import tools as tools_module

    class Frozen:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 15, 10, 0, tzinfo=UTC)

    monkeypatch.setattr(tools_module, "datetime", Frozen)
    tools = CoordinatorTools(None, {}, {}, None, None, None, "run")
    for index in range(5):
        tools.add_message({"public_text": str(index)})
    stamps = [m["ts"] for m in tools.messages]
    assert stamps == sorted(set(stamps)) and len(stamps) == 5


def test_live_provider_uses_the_guided_coordinator(household_store, seed_dir, tmp_path):
    """With a live model the coordinator follows the graph-driven procedure; agents still use the model."""

    class LiveModel:
        provider, model = "nvidia", "live-model"

        def __init__(self, log):
            self.inner = MockLLM(log)
            self.purposes = []

        async def complete_json(self, **kwargs):
            self.purposes.append(kwargs["purpose"])
            assert kwargs["purpose"] != "coordinator_step", "guided mode must not ask the model"
            if kwargs["purpose"] == "understand":
                number = next(
                    line.split(".")[0]
                    for line in kwargs["user"].splitlines()
                    if ". Weekly sync |" in line
                )
                return kwargs["schema"](
                    message="change", event=int(number), change="extend", new_end="18:30"
                )
            return await self.inner.complete_json(**kwargs)

    async def scenario():
        async with seeded_context(household_store, seed_dir, tmp_path, LiveModel) as (ctx, _):
            ctx.settings = Settings(embeddings="mock", coordinator="guided")
            result, _tools = await run_graph(ctx, DISRUPTION)
            best = result.plans[0]
            assert best.sandbox.valid and best.rejected_for is None
            assert ("reassign", "sophie-pickup@wegotchu|2026-12-15", "william") in {
                (c.kind, c.commitment_id, c.to_person_id) for c in best.changes
            }
            assert "person_reply" in ctx.llm.purposes and "understand" in ctx.llm.purposes
            ctx.settings = Settings(embeddings="mock", coordinator="llm")
            ctx.llm.purposes.clear()
            try:
                await run_graph(ctx, DISRUPTION)
            except AssertionError:
                pass  # LiveModel refuses coordinator steps; reaching it is what this checks.
            assert "coordinator_step" in ctx.llm.purposes

    asyncio.run(scenario())
