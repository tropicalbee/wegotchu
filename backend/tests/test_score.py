"""Fairness ledger and scoring contracts against the seeded graph."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
import yaml
from backend.app.planning.models import PlanChange
from backend.app.planning.sandbox import snapshot_subgraph, validate_plan_async
from backend.app.planning.score import cover_counts, ledger_load, score_plan

TODAY = date(2026, 12, 15)
START = datetime(2026, 12, 15, 16, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
END = datetime(2026, 12, 15, 17, 15, tzinfo=START.tzinfo)


def move(commitment):
    return PlanChange(kind="move", commitment_id=commitment, new_start=START, new_end=END)


def reassign(person):
    return PlanChange(kind="reassign", commitment_id="pickup", to_person_id=person)


@pytest.mark.parametrize(
    "changes, flexibility, expected",
    [
        ([move("appointment")], {"appointment": "movable"}, 3.0),
        ([reassign("william")], {}, 2.0),
        ([reassign("william"), move("appointment")], {"appointment": "movable"}, 5.0),
        ([PlanChange(kind="drop", commitment_id="gym")], {"gym": "droppable"}, 4.0),
    ],
)
def test_change_costs_do_not_expose_flexibility(changes, flexibility, expected):
    result = score_plan(changes, flexibility, 0, 0, {}, [], {}, {})
    assert result.valid
    assert set(result.terms) == {"changes", "travel", "extra_people", "fairness"}
    assert result.terms["changes"] == expected
    assert result.total == expected


def test_run_breakdown_hides_change_kind(tmp_path):
    import json

    from backend.tests.test_api import running
    from backend.tests.test_e2e import run_to_done

    async def scenario():
        async with running(tmp_path) as (_app, client):
            run_id, _ = await run_to_done(client)
            run = (await client.get(f"/runs/{run_id}")).json()
            assert run["plans"]
            for plan in run["plans"]:
                breakdown = plan["score_breakdown"]
                if isinstance(breakdown, str):
                    breakdown = json.loads(breakdown)
                assert set(breakdown["terms"]) == {"changes", "travel", "extra_people", "fairness"}

    asyncio.run(scenario())


def expected_load(seed_dir, person):
    seed = yaml.safe_load((seed_dir / "household.yaml").read_text(encoding="utf-8"))
    return sum(
        edge["cost"] * 0.5 ** ((TODAY - edge["date"]).days / 14)
        for edge in seed["ledger"]
        if edge["from"] == person and edge["date"] <= TODAY
    )


def test_ledger_load_and_counts(household_store, seed_dir):
    async def exercise():
        actor = await household_store()
        try:
            for person in ("emma", "william", "sarah"):
                assert await ledger_load(actor, person, TODAY) == pytest.approx(
                    expected_load(seed_dir, person)
                )
            assert await ledger_load(actor, "ellie", TODAY) == 0.0
            assert await ledger_load(actor, "william", TODAY) < 0.1 * 2
            assert await cover_counts(actor, "emma", TODAY) == (3, 4)
            assert await cover_counts(actor, "william", TODAY) == (0, 4)
            assert await cover_counts(actor, "sarah", TODAY) == (1, 4)
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_future_covers_excluded_and_reads_do_not_modify(household_store, seed_dir):
    async def exercise():
        actor = await household_store()
        try:
            await actor.write(
                "MATCH (a:Person {id: 'emma'}), (b:Person {id: 'william'}) "
                "CREATE (a)-[:COVERED_FOR {date: date('2026-12-16'), cost: 100}]->(b)"
            )
            before = await actor.read("MATCH ()-[r]->() RETURN count(r) AS count")
            assert await ledger_load(actor, "emma", TODAY) == pytest.approx(
                expected_load(seed_dir, "emma")
            )
            assert await cover_counts(actor, "emma", TODAY) == (3, 4)
            assert await actor.read("MATCH ()-[r]->() RETURN count(r) AS count") == before
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_penalty_and_ranking(household_store, seed_dir):
    async def exercise():
        actor = await household_store()
        try:
            emma_load = await ledger_load(actor, "emma", TODAY)
            william_load = await ledger_load(actor, "william", TODAY)
            emma_counts = await cover_counts(actor, "emma", TODAY)
            emma = score_plan(
                [reassign("emma"), PlanChange(kind="drop", commitment_id="gym")],
                {"gym": "droppable"},
                0,
                0,
                {"emma": emma_load},
                ["emma"],
                {"emma": emma_counts},
                {"emma": "Emma"},
            )
            william = score_plan(
                [reassign("william"), PlanChange(kind="drop", commitment_id="gym")],
                {"gym": "droppable"},
                0,
                0,
                {"william": william_load},
                ["william"],
                {},
                {},
            )
            ellie = score_plan(
                [reassign("william"), move("appointment"), move("ride")],
                {"appointment": "movable", "ride": "movable"},
                10,
                1,
                {"william": william_load},
                ["william"],
                {},
                {},
            )
            pickup = await actor.read(
                "MATCH (c:Commitment {uid: $uid}) RETURN c.id AS id",
                {"uid": "sophie-pickup@wegotchu"},
            )
            graph = await snapshot_subgraph(actor, TODAY, ["sarah", "william", "ellie", "emma"])
            william_change = PlanChange(
                kind="reassign", commitment_id=pickup[0]["id"], to_person_id="william"
            )
            william_sandbox = await validate_plan_async(graph, [william_change], {})
            assert not william_sandbox.valid
            assert any(
                violation.rule == "double_booking" for violation in william_sandbox.violations
            )
            william_takes = score_plan(
                [william_change], {}, 0, 0, {"william": william_load}, ["william"], {}, {}
            )
            expected_emma = expected_load(seed_dir, "emma")
            expected_william = expected_load(seed_dir, "william")
            assert emma.terms["fairness"] == round(1.5 * expected_emma, 4)
            assert william.terms["fairness"] == round(1.5 * expected_william, 4)
            assert emma.terms["fairness"] > william.terms["fairness"]
            assert emma.fairness_label == "overloaded: Emma covered 3 of last 4"
            assert emma.total == round(6 + 1.5 * expected_emma, 4)
            assert ellie.total == round(10 + 1.5 * expected_william, 4)
            assert william_takes.total == round(2 + 1.5 * expected_william, 4)
            assert ellie.valid and ellie.fairness_label is None
            # Sandbox invalidity and fairness rejection are applied before ranking.
            candidates = [
                ("ellie", ellie, True),
                ("emma", emma, True),
                ("william", william_takes, william_sandbox.valid),
            ]
            ranked = sorted(
                (p for p in candidates if p[1].valid and p[2] and not p[1].fairness_label),
                key=lambda item: item[1].total,
            )
            assert [entry[0] for entry in ranked] == ["ellie"]
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_fixed_and_movable_changes():
    change = move("appointment")
    fixed = score_plan([change], {"appointment": "fixed"}, 0, 0, {}, [], {}, {})
    missing = score_plan([change], {}, 0, 0, {}, [], {}, {})
    movable = score_plan([change], {"appointment": "movable"}, 0, 0, {}, [], {}, {})
    assert not fixed.valid and not missing.valid and fixed.terms["changes"] == 0
    assert movable.valid and movable.terms["changes"] == 3.0 and movable.total == 3.0
    dropped = score_plan([PlanChange(kind="drop", commitment_id="x")], {}, 0, 0, {}, [], {}, {})
    assert not dropped.valid and dropped.terms["changes"] == 0.0


def test_first_label_and_negative_costs():
    result = score_plan(
        [], {}, 1, 2, {"a": 1, "b": 2}, ["b", "a"], {"a": (3, 5), "b": (4, 5)}, {"a": "A", "b": "B"}
    )
    assert result.fairness_label == "overloaded: A covered 3 of last 5"
    assert result.terms == {
        "changes": 0,
        "travel": 0.1,
        "extra_people": 2,
        "fairness": 4.5,
    }
    assert result.total == 6.6
    with pytest.raises(ValueError):
        score_plan([], {}, -1, 0, {}, [], {}, {})
