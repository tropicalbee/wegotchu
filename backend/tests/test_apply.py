import asyncio
import json
import re
from datetime import datetime

import pytest
from backend.app.agents.person import AgentRequest
from backend.app.planning import apply as apply_module
from backend.app.planning.apply import (
    AlreadyApplied,
    HouseholdChanged,
    NotApproved,
    PlanNotFound,
    affected_people,
    apply_plan,
    record_approval,
)

PICKUP = "sophie-pickup@wegotchu|2026-12-15"
APPOINTMENT = "ellie-appointment@wegotchu|2026-12-15"
RIDE = "ellie-ride@wegotchu|2026-12-15"
SYNC_PREFIX = "sarah-weekly-sync"


async def dump(store):
    nodes = await store.read("MATCH (n) RETURN count(n) AS n")
    rels = await store.read("MATCH ()-[r]->() RETURN type(r) AS t, count(r) AS n ORDER BY t")
    commitments = await store.read(
        "MATCH (c:Commitment) RETURN c.id AS id, c.version AS v, c.owner_id AS o, "
        "toString(c.start) AS s, toString(c.end) AS e ORDER BY c.id"
    )
    plans = await store.read("MATCH (p:Plan) RETURN p.id AS id, p.applied AS a ORDER BY p.id")
    return nodes, rels, commitments, plans


async def approve_all(demo):
    people = await affected_people(demo.household, demo.plan_id)
    for person in people:
        await record_approval(demo.household, demo.plan_id, person, "approve")
    return people


def test_changed_travel_blocks_apply_without_writes(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            await demo.household.write(
                "MATCH (:Location {id: 'clinic'})-[t:TRAVEL]->(:Location {id: 'school'}) SET t.minutes=60"
            )
            before = await dump(demo.household)
            with pytest.raises(HouseholdChanged, match="household changed, re-run"):
                await apply_plan(demo.household, demo.plan_id)
            assert await dump(demo.household) == before

    asyncio.run(scenario())


def test_affected_people_excludes_dependent(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            people = await affected_people(demo.household, demo.plan_id)
            assert {"william", "ellie", "sarah"} <= set(people)
            assert "sophie" not in people and "emma" not in people
            with pytest.raises(PlanNotFound):
                await affected_people(demo.household, "nope")
            with pytest.raises(PlanNotFound):
                await record_approval(demo.household, "nope", "william", "approve")

    asyncio.run(scenario())


def test_version_mismatch_aborts_without_writing(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            await demo.household.write(
                "MATCH (c:Commitment {id: $id}) SET c.version = c.version + 1", {"id": APPOINTMENT}
            )
            before = await dump(demo.household)
            with pytest.raises(HouseholdChanged) as err:
                await apply_plan(demo.household, demo.plan_id)
            assert str(err.value) == "household changed, re-run"
            assert await dump(demo.household) == before

    asyncio.run(scenario())


def test_disruption_commitment_version_is_checked(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            await demo.household.write(
                "MATCH (:Disruption)-[:AFFECTS]->(c:Commitment) SET c.version = c.version + 1"
            )
            before = await dump(demo.household)
            with pytest.raises(HouseholdChanged):
                await apply_plan(demo.household, demo.plan_id)
            assert await dump(demo.household) == before

    asyncio.run(scenario())


def test_not_approved_and_decline_block_apply(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            people = await affected_people(demo.household, demo.plan_id)
            for person in people[1:]:
                await record_approval(demo.household, demo.plan_id, person, "approve")
            before = await dump(demo.household)
            with pytest.raises(NotApproved) as err:
                await apply_plan(demo.household, demo.plan_id)
            assert people[0] in str(err.value)
            await record_approval(demo.household, demo.plan_id, people[0], "decline")
            with pytest.raises(NotApproved) as err:
                await apply_plan(demo.household, demo.plan_id)
            assert "declined" in str(err.value) and people[0] in str(err.value)
            # A second call by the same person replaces the first.
            await record_approval(demo.household, demo.plan_id, people[0], "approve")
            rows = await demo.household.read(
                "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: $p}) "
                "RETURN a.decision AS d",
                {"id": demo.plan_id, "p": people[0]},
            )
            assert rows == [{"d": "approve"}]
            assert (await dump(demo.household))[2] == before[2]

    asyncio.run(scenario())


def test_apply_success(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            people = await approve_all(demo)
            bookmark = await apply_plan(demo.household, demo.plan_id)
            assert re.fullmatch(r"relate:\d+", bookmark)
            start = datetime.fromisoformat("2026-12-15T16:30:00-08:00")
            end = datetime.fromisoformat("2026-12-15T17:15:00-08:00")
            rows = await demo.household.read(
                "MATCH (c:Commitment) WHERE c.id IN $ids "
                "RETURN c.id AS id, c.start AS s, c.end AS e, c.version AS v, c.owner_id AS o",
                {"ids": [APPOINTMENT, RIDE, PICKUP]},
            )
            by_id = {r["id"]: r for r in rows}
            assert by_id[APPOINTMENT]["s"] == start and by_id[APPOINTMENT]["e"] == end
            assert by_id[APPOINTMENT]["v"] == 2
            assert by_id[RIDE]["s"] == start and by_id[RIDE]["e"] == end
            assert by_id[PICKUP]["o"] == "william" and by_id[PICKUP]["v"] == 2
            requires = await demo.household.read(
                "MATCH (:Commitment {id: $id})-[r:REQUIRES]->(p:Person) "
                "RETURN p.id AS p, r.capability AS cap",
                {"id": PICKUP},
            )
            assert requires == [{"p": "william", "cap": "driver"}]
            attends = await demo.household.read(
                "MATCH (p:Person)-[:ATTENDS]->(:Commitment {id: $id}) RETURN p.id AS p",
                {"id": PICKUP},
            )
            assert attends == [{"p": "william"}]
            sync = await demo.household.read(
                "MATCH (:Disruption)-[:AFFECTS]->(c:Commitment) RETURN c.end AS e, c.version AS v"
            )
            assert sync[0]["e"] == datetime.fromisoformat("2026-12-15T18:30:00-08:00")
            assert sync[0]["v"] == 2
            covered = await demo.household.read(
                "MATCH (a:Person)-[c:COVERED_FOR {run_id: $run}]->(b:Person) "
                "RETURN a.id AS a, b.id AS b, c.cost AS cost",
                {"run": demo.run_id},
            )
            assert covered == [{"a": "william", "b": "sarah", "cost": 2.0}]
            plan = await demo.household.read(
                "MATCH (p:Plan {id: $id}) OPTIONAL MATCH (p)-[:APPROVED_BY]->(a:Approval) "
                "RETURN p.applied AS applied, count(a) AS n",
                {"id": demo.plan_id},
            )
            assert plan == [{"applied": True, "n": len(people)}]
            graph = json.loads((demo.household_path / "graph.json").read_text(encoding="utf-8"))
            assert "applied" in json.dumps(graph) and "COVERED_FOR" in json.dumps(graph)
            with pytest.raises(AlreadyApplied):
                await apply_plan(demo.household, demo.plan_id)

    asyncio.run(scenario())


def test_failure_in_last_statement_changes_nothing(seed_demo, monkeypatch):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            monkeypatch.setattr(
                apply_module,
                "COVERED_FOR_CYPHER",
                'CREATE (:Person {id: "sarah"}) RETURN $absorber',
            )
            before = await dump(demo.household)
            with pytest.raises(Exception):  # noqa: B017 - any engine error must roll back
                await apply_plan(demo.household, demo.plan_id)
            assert await dump(demo.household) == before

    asyncio.run(scenario())


def test_memory_written_to_private_store_only(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            await apply_plan(demo.household, demo.plan_id, private=demo.private)
            rows = await demo.private["ellie"].read(
                "MATCH (m:Memory) RETURN m.run_id AS run, m.text AS text"
            )
            assert len(rows) == 1 and rows[0]["run"] == demo.run_id
            text = rows[0]["text"]
            assert "16:30" in text
            await demo.household.flush()
            graph = (demo.household_path / "graph.json").read_text(encoding="utf-8")
            assert text not in graph and "Memory" not in graph
            request = AgentRequest(
                run_id="second",
                round=1,
                commitment_id=APPOINTMENT,
                capability="driver",
                ask="Can you adjust?",
            )
            await demo.ctx.agents["ellie"].handle(request)
            prompt = demo.ctx.log.prompts(agent="ellie")[-1]
            assert text in prompt

    asyncio.run(scenario())


async def _single_change_plan(demo, plan_id: str, commitment_id: str, owner: str) -> None:
    """Add a plan to the demo run that changes only one commitment."""
    await demo.household.write(
        "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $demo}) "
        "CREATE (r)-[:PROPOSED]->(p:Plan {id: $id, valid: true, applied: false}) "
        "CREATE (p)-[:HAS_CHANGE]->(:Change {id: $id + '-c', kind: 'move', "
        "commitment_id: $cid, from_value: $original, to_value: $change, version: 1})",
        {
            "demo": demo.plan_id,
            "id": plan_id,
            "cid": commitment_id,
            "original": json.dumps({"owner_id": owner}),
            "change": json.dumps(
                {
                    "kind": "move",
                    "commitment_id": commitment_id,
                    "new_start": "2026-12-15T16:30:00-08:00",
                }
            ),
        },
    )


def test_dependent_commitment_owner_is_affected_and_must_approve(seed_demo):
    # ellie-appointment DEPENDS_ON ellie-ride (seed), so moving only the ride affects Ellie.
    async def scenario():
        async with seed_demo() as demo:
            await _single_change_plan(demo, "ride-only", RIDE, "william")
            people = await affected_people(demo.household, "ride-only")
            assert people == ["ellie", "william"]
            await record_approval(demo.household, "ride-only", "william", "approve")
            with pytest.raises(NotApproved) as err:
                await apply_plan(demo.household, "ride-only")
            assert "missing approval from ellie" in str(err.value)

    asyncio.run(scenario())


def test_for_person_who_is_not_a_dependent_is_affected_but_dependents_are_not(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            # sophie-pickup is FOR Sophie (a dependent): she never approves.
            await _single_change_plan(demo, "pickup-only", PICKUP, "sarah")
            assert await affected_people(demo.household, "pickup-only") == ["sarah"]
            # A ride FOR Emma (an adult) makes Emma affected even though William owns it.
            await demo.household.write(
                "MATCH (c:Commitment {id: $id}), (p:Person {id: 'emma'}) CREATE (c)-[:FOR]->(p)",
                {"id": RIDE},
            )
            await _single_change_plan(demo, "ride-for-emma", RIDE, "william")
            people = await affected_people(demo.household, "ride-for-emma")
            assert people == ["ellie", "emma", "william"]
            assert "sophie" not in people

    asyncio.run(scenario())


def test_demo_plan_affected_set_is_unchanged(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            assert await affected_people(demo.household, demo.plan_id) == [
                "ellie",
                "sarah",
                "william",
            ]

    asyncio.run(scenario())
