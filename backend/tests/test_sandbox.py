"""Real Cypher validation and isolated sandbox integration tests."""

import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

import pytest
from backend.app.planning.models import PlanChange, Subgraph
from backend.app.planning.sandbox import (
    RULES,
    snapshot_subgraph,
    validate_plan,
    validate_plan_async,
)

DAY = date(2026, 12, 15)


def stamp(hour, minute=0):
    return datetime.fromisoformat(f"2026-12-15T{hour:02d}:{minute:02d}:00-08:00")


def graph():
    return Subgraph(
        day=DAY,
        people=[
            {"id": "adult", "name": "Ari", "can_drive": True, "is_dependent": False},
            {"id": "child", "name": "Kim", "can_drive": False, "is_dependent": True},
            {"id": "nondriver", "name": "Bo", "can_drive": False, "is_dependent": False},
        ],
        commitments=[
            {
                "id": "pickup",
                "title": "School pickup",
                "owner_id": "adult",
                "start": stamp(17).isoformat(),
                "end": stamp(17, 30).isoformat(),
            },
            {
                "id": "work",
                "title": "Work session",
                "owner_id": "adult",
                "start": stamp(16).isoformat(),
                "end": stamp(16, 55).isoformat(),
            },
        ],
        locations=[{"id": "school", "name": "School"}, {"id": "office", "name": "Office"}],
        travel=[{"from_id": "office", "to_id": "school", "minutes": 10}],
        edges=[
            {"type": "ATTENDS", "from_id": "adult", "to_id": "pickup", "props": {}},
            {"type": "ATTENDS", "from_id": "adult", "to_id": "work", "props": {}},
            {"type": "FOR", "from_id": "pickup", "to_id": "child", "props": {}},
            {
                "type": "REQUIRES",
                "from_id": "pickup",
                "to_id": "adult",
                "props": {"capability": "driver"},
            },
            {"type": "AT", "from_id": "pickup", "to_id": "school", "props": {}},
            {"type": "AT", "from_id": "work", "to_id": "office", "props": {}},
        ],
    )


def has(result, rule, text):
    return any(item.rule == rule and text in item.message for item in result.violations)


def test_apply_trigger_copies_extend_and_cancel():
    from backend.app.planning.sandbox import apply_trigger

    original = graph()
    before = original.model_dump()
    extended = apply_trigger(original, "work", kind="extend", new_end=stamp(18))
    assert (
        next(c for c in extended.commitments if c["id"] == "work")["end"] == stamp(18).isoformat()
    )
    for kind in ("drop", "cancel"):
        cancelled = apply_trigger(original, "pickup", kind=kind)
        assert [c["id"] for c in cancelled.commitments] == ["work"]
        assert all("pickup" not in (e["from_id"], e["to_id"]) for e in cancelled.edges)
    assert original.model_dump() == before


def test_rule_double_booking_includes_travel():
    result = validate_plan(graph(), [], {})
    assert has(result, "double_booking", "School pickup")


def test_rule_unattended_after_drop():
    result = validate_plan(
        graph(), [PlanChange(kind="drop", commitment_id="pickup")], {"pickup": "droppable"}
    )
    assert has(result, "unattended_dependent", "School pickup")


def test_rule_fixed_move():
    result = validate_plan(
        graph(),
        [PlanChange(kind="move", commitment_id="work", new_start=stamp(15), new_end=stamp(16))],
        {},
    )
    assert has(result, "fixed_moved", "Work session")


def test_rule_missing_capability():
    result = validate_plan(
        graph(), [PlanChange(kind="reassign", commitment_id="pickup", to_person_id="nondriver")], {}
    )
    assert has(result, "capability_missing", "School pickup")


def test_unknown_commitment_and_person_raise(tmp_path):
    with pytest.raises(KeyError, match="unknown"):
        validate_plan(graph(), [PlanChange(kind="drop", commitment_id="unknown")], {})
    with pytest.raises(KeyError, match="unknown"):
        validate_plan(
            graph(),
            [PlanChange(kind="reassign", commitment_id="pickup", to_person_id="unknown")],
            {},
        )
    with pytest.raises(FileNotFoundError):
        validate_plan(graph(), [], {}, rules_dir=tmp_path / "missing")


@asynccontextmanager
async def seed_graph(household_store):
    actor = await household_store()
    try:
        subgraph = await snapshot_subgraph(actor, DAY, ["sarah", "william", "ellie", "emma"])
        yield actor, subgraph
    finally:
        await actor.close()


def changes_ellie():
    return [
        PlanChange(
            kind="move",
            commitment_id="ellie-appointment@wegotchu|2026-12-15",
            new_start=stamp(16, 30),
            new_end=stamp(17, 15),
        ),
        PlanChange(
            kind="move",
            commitment_id="ellie-ride@wegotchu|2026-12-15",
            new_start=stamp(16, 30),
            new_end=stamp(17, 15),
        ),
        PlanChange(
            kind="reassign",
            commitment_id="sophie-pickup@wegotchu|2026-12-15",
            to_person_id="william",
        ),
    ]


def test_seed_plan_options(household_store):
    async def run():
        async with seed_graph(household_store) as (_, subgraph):
            changes = changes_ellie()
            movable = {change.commitment_id: "movable" for change in changes}
            result = await validate_plan_async(subgraph, changes, movable)
            assert result.valid and not result.violations
            pickup = changes[-1]
            william = await validate_plan_async(subgraph, [pickup], {})
            assert has(william, "double_booking", "Ellie")
            ellie = PlanChange(
                kind="reassign", commitment_id=pickup.commitment_id, to_person_id="ellie"
            )
            assert has(
                await validate_plan_async(subgraph, [ellie], {}), "capability_missing", "pickup"
            )
            emma = PlanChange(
                kind="reassign", commitment_id=pickup.commitment_id, to_person_id="emma"
            )
            gym_id = "emma-gym@wegotchu|2026-12-15"
            drop = PlanChange(kind="drop", commitment_id=gym_id)
            assert (await validate_plan_async(subgraph, [emma, drop], {gym_id: "droppable"})).valid
            assert has(await validate_plan_async(subgraph, [emma, drop], {}), "fixed_moved", "Gym")
            meeting = PlanChange(
                kind="move",
                commitment_id="sarah-meeting@wegotchu|2026-12-15",
                new_start=stamp(14),
                new_end=stamp(16),
            )
            assert has(
                await validate_plan_async(subgraph, [meeting], {}), "fixed_moved", "Weekly sync"
            )

    asyncio.run(run())


RIDE_ID = "ellie-ride@wegotchu|2026-12-15"
APPOINTMENT_ID = "ellie-appointment@wegotchu|2026-12-15"


def test_dependency_order_rule(household_store):
    async def run():
        async with seed_graph(household_store) as (_, subgraph):
            unchanged = await validate_plan_async(subgraph, [], {})
            assert not any(v.rule == "dependency_order" for v in unchanged.violations)
            demo = changes_ellie()
            flex = {change.commitment_id: "movable" for change in demo}
            demo_result = await validate_plan_async(subgraph, demo, flex)
            assert not any(v.rule == "dependency_order" for v in demo_result.violations)
            late_ride = PlanChange(
                kind="move", commitment_id=RIDE_ID, new_start=stamp(17, 30), new_end=stamp(18, 15)
            )
            late = await validate_plan_async(subgraph, [late_ride], {RIDE_ID: "movable"})
            assert has(late, "dependency_order", "must come before")
            drop_ride = PlanChange(kind="drop", commitment_id=RIDE_ID)
            dropped = await validate_plan_async(subgraph, [drop_ride], {RIDE_ID: "droppable"})
            assert has(dropped, "dependency_order", "must come before")

    asyncio.run(run())


def test_sandbox_parallel_isolation(household_store):
    async def run():
        actor = await household_store()
        try:
            await actor.flush()
            graph_path = Path(actor.path) / "graph.json"
            before = graph_path.read_bytes()
            subgraph = await snapshot_subgraph(actor, DAY, ["sarah", "william", "ellie", "emma"])
            results = await asyncio.gather(
                *(validate_plan_async(subgraph, [], {}) for _ in range(5))
            )
            assert len(results) == 5 and all(result == results[0] for result in results)
            await actor.flush()
            assert graph_path.read_bytes() == before
        finally:
            await actor.close()

    asyncio.run(run())


def test_only_rules_in_requested_directory(household_store, tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "double_booking.cypher").write_text(
        (RULES / "double_booking.cypher").read_text(encoding="utf-8"), encoding="utf-8"
    )

    async def run():
        async with seed_graph(household_store) as (_, subgraph):
            pickup = changes_ellie()[-1]
            result = await validate_plan_async(subgraph, [pickup], {}, rules_dir=rules_dir)
            assert {v.rule for v in result.violations} == {"double_booking"}
            meeting = PlanChange(
                kind="move",
                commitment_id="sarah-meeting@wegotchu|2026-12-15",
                new_start=stamp(14),
                new_end=stamp(16),
            )
            assert (await validate_plan_async(subgraph, [meeting], {}, rules_dir=rules_dir)).valid

    asyncio.run(run())


def test_snapshot_pulls_in_dependent_and_locations(household_store):
    async def run():
        actor = await household_store()
        try:
            sub = await snapshot_subgraph(actor, DAY, ["sarah"])
            people = {p["id"] for p in sub.people}
            commitments = {c["id"] for c in sub.commitments}
            assert "sophie" in people and "sarah" in people
            assert "sophie-pickup@wegotchu|2026-12-15" in commitments
            assert "emma" not in people
            assert {loc["id"] for loc in sub.locations} >= {"school", "office"}
            assert {
                "from_id": "office",
                "to_id": "school",
                "minutes": 25,
            } in sub.travel
            other_day = await snapshot_subgraph(actor, date(2026, 12, 16), ["sarah"])
            assert {c["id"] for c in other_day.commitments} == {"sarah-admin@wegotchu|2026-12-16"}
            assert all(c["start"].startswith("2026-12-15") for c in sub.commitments)
            with pytest.raises(KeyError):
                await snapshot_subgraph(actor, DAY, ["nobody"])
        finally:
            await actor.close()

    asyncio.run(run())
