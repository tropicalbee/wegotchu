"""Plan edge cases: retry chains, repeated removals, gone plans and a cheap reminder scan."""

import asyncio
from datetime import UTC, datetime, timedelta

from backend.app.graph.actor import LANE_BACKGROUND
from backend.app.graph.tombstone import tombstone_statements
from backend.app.planning.apply import apply_plan
from backend.app.planning.reminders import send_due_reminders
from backend.tests.test_api import running, use_member
from backend.tests.test_apply import approve_all
from backend.tests.test_decisions import clone_plan, close_of, new_plan
from backend.tests.test_e2e import run_to_done
from backend.tests.test_overrule import own_counter


def test_apply_supersedes_open_plans_along_the_retry_chain(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            household = demo.household
            run = (
                await household.read(
                    "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $id}) RETURN r.id AS id",
                    {"id": demo.plan_id},
                )
            )[0]["id"]
            # parent <- this run <- child <- grandchild, a sibling of this run, and a stranger.
            for name, parent in (
                ("parent", None),
                ("child", run),
                ("grandchild", "child"),
                ("sibling", "parent"),
                ("stranger", None),
            ):
                await household.write(
                    "CREATE (:Run {id: $run, mode: 'graph'})-[:PROPOSED]->(:Plan {id: $plan})",
                    {"run": name, "plan": name + "-plan"},
                )
                if parent:
                    await household.write(
                        "MATCH (a:Run {id: $a}), (b:Run {id: $b}) CREATE (a)-[:RETRY_OF]->(b)",
                        {"a": name, "b": parent},
                    )
            await household.write(
                "MATCH (a:Run {id: $a}), (b:Run {id: 'parent'}) CREATE (a)-[:RETRY_OF]->(b)",
                {"a": run},
            )
            await approve_all(demo)
            await apply_plan(household, demo.plan_id)
            rows = await household.read(
                "MATCH (p:Plan) WHERE p.superseded_by = $id RETURN p.id AS id", {"id": demo.plan_id}
            )
            closed = {r["id"] for r in rows}
            assert {"parent-plan", "child-plan", "grandchild-plan", "sibling-plan"} <= closed
            assert "stranger-plan" not in closed and demo.plan_id not in closed

    asyncio.run(scenario())


EDGES = (
    "MATCH (x)-[r:BROKE|AFFECTS|ABOUT]->(c:RemovedCommitment {id: $id}) "
    "RETURN type(r) AS t, properties(r) AS props ORDER BY t"
)


def test_removing_the_same_id_again_leaves_one_tombstone_with_its_history(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            household = demo.household
            cid = (await household.read("MATCH (:Disruption)-[:AFFECTS]->(c) RETURN c.id AS id"))[
                0
            ]["id"]
            await household.transaction(tombstone_statements([cid], datetime.now(UTC)))
            history = await household.read(EDGES, {"id": cid})
            assert history
            await household.write(
                "CREATE (:Commitment {id: $id, title: 'Back again', version: 1})", {"id": cid}
            )
            await household.transaction(tombstone_statements([cid], datetime.now(UTC)))
            rows = await household.read(
                "MATCH (c:RemovedCommitment {id: $id}) RETURN c.title AS title", {"id": cid}
            )
            assert rows == [{"title": "Back again"}]
            assert sorted(map(str, await household.read(EDGES, {"id": cid}))) == sorted(
                map(str, history)
            )

    asyncio.run(scenario())


def test_overruling_a_message_about_a_gone_plan_says_so(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            message = own_counter((await client.get(f"/runs/{run_id}")).json())
            household = app.state.wegotchu.household
            await household.transaction(
                tombstone_statements([message["commitment_id"]], datetime.now(UTC))
            )
            await use_member(app, client, "ellie")
            response = await client.post(
                f"/runs/{run_id}/overrule", json={"message_id": message["id"]}
            )
            assert response.status_code == 409, response.text
            assert response.json()["detail"] == "That plan is no longer on the calendar."

    asyncio.run(scenario())


def test_reminder_scan_is_one_background_query_when_nothing_is_due(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            _run, plan_id, _ = await new_plan(client)
            for i in range(3):
                await clone_plan(household, plan_id, f"copy-{i}")
            close = await close_of(household, plan_id)
            reads = []
            original = household.read

            async def counting(cypher, params=None, **kwargs):
                reads.append(kwargs.get("lane"))
                return await original(cypher, params, **kwargs)

            household.read = counting
            try:
                early = close - timedelta(hours=5)
                assert await send_due_reminders(household, state.notifier, early) == 0
                # The plans and the household's zone; nothing per plan.
                assert len(reads) <= 2 and reads[0] == LANE_BACKGROUND
                due = close - timedelta(minutes=30)
                first = await send_due_reminders(household, state.notifier, due)
                assert first >= 1
                assert await send_due_reminders(household, state.notifier, due) == 0
            finally:
                household.read = original

    asyncio.run(scenario())
