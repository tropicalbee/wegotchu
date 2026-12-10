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
            for person in ("priya", "dev", "sarah"):
                assert await ledger_load(actor, person, TODAY) == pytest.approx(
                    expected_load(seed_dir, person)
                )
            assert await ledger_load(actor, "rosa", TODAY) == 0.0
            assert await ledger_load(actor, "dev", TODAY) < 0.1 * 2
            assert await cover_counts(actor, "priya", TODAY) == (3, 4)
            assert await cover_counts(actor, "dev", TODAY) == (0, 4)
            assert await cover_counts(actor, "sarah", TODAY) == (1, 4)
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_future_covers_excluded_and_reads_do_not_modify(household_store, seed_dir):
    async def exercise():
        actor = await household_store()
        try:
            await actor.write(
                "MATCH (a:Person {id: 'priya'}), (b:Person {id: 'dev'}) "
                "CREATE (a)-[:COVERED_FOR {date: date('2026-12-16'), cost: 100}]->(b)"
            )
            before = await actor.read("MATCH ()-[r]->() RETURN count(r) AS count")
            assert await ledger_load(actor, "priya", TODAY) == pytest.approx(
                expected_load(seed_dir, "priya")
            )
            assert await cover_counts(actor, "priya", TODAY) == (3, 4)
            assert await actor.read("MATCH ()-[r]->() RETURN count(r) AS count") == before
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_penalty_and_ranking(household_store, seed_dir):
    async def exercise():
        actor = await household_store()
        try:
            priya_load = await ledger_load(actor, "priya", TODAY)
            dev_load = await ledger_load(actor, "dev", TODAY)
            priya_counts = await cover_counts(actor, "priya", TODAY)
            priya = score_plan(
                [reassign("priya"), PlanChange(kind="drop", commitment_id="gym")],
                {"gym": "droppable"},
                0,
                0,
                {"priya": priya_load},
                ["priya"],
                {"priya": priya_counts},
                {"priya": "Priya"},
            )
            dev = score_plan(
                [reassign("dev"), PlanChange(kind="drop", commitment_id="gym")],
                {"gym": "droppable"},
                0,
                0,
                {"dev": dev_load},
                ["dev"],
                {},
                {},
            )
            rosa = score_plan(
                [reassign("dev"), move("appointment"), move("ride")],
                {"appointment": "movable", "ride": "movable"},
                10,
                1,
                {"dev": dev_load},
                ["dev"],
                {},
                {},
            )
            pickup = await actor.read(
                "MATCH (c:Commitment {uid: $uid}) RETURN c.id AS id",
                {"uid": "mia-pickup@wegotchu"},
            )
            graph = await snapshot_subgraph(actor, TODAY, ["sarah", "dev", "rosa", "priya"])
            dev_change = PlanChange(
                kind="reassign", commitment_id=pickup[0]["id"], to_person_id="dev"
            )
            dev_sandbox = await validate_plan_async(graph, [dev_change], {})
            assert not dev_sandbox.valid
            assert any(violation.rule == "double_booking" for violation in dev_sandbox.violations)
            dev_takes = score_plan([dev_change], {}, 0, 0, {"dev": dev_load}, ["dev"], {}, {})
            expected_priya = expected_load(seed_dir, "priya")
            expected_dev = expected_load(seed_dir, "dev")
            assert priya.terms["fairness"] == round(1.5 * expected_priya, 4)
            assert dev.terms["fairness"] == round(1.5 * expected_dev, 4)
            assert priya.terms["fairness"] > dev.terms["fairness"]
            assert priya.fairness_label == "overloaded: Priya covered 3 of last 4"
            assert priya.total == round(6 + 1.5 * expected_priya, 4)
            assert rosa.total == round(10 + 1.5 * expected_dev, 4)
            assert dev_takes.total == round(2 + 1.5 * expected_dev, 4)
            assert rosa.valid and rosa.fairness_label is None
            # Sandbox invalidity and fairness rejection are applied before ranking.
            candidates = [
                ("rosa", rosa, True),
                ("priya", priya, True),
                ("dev", dev_takes, dev_sandbox.valid),
            ]
            ranked = sorted(
                (p for p in candidates if p[1].valid and p[2] and not p[1].fairness_label),
                key=lambda item: item[1].total,
            )
            assert [entry[0] for entry in ranked] == ["rosa"]
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_fixed_and_movable_changes():
    change = move("appointment")
    fixed = score_plan([change], {"appointment": "fixed"}, 0, 0, {}, [], {}, {})
    missing = score_plan([change], {}, 0, 0, {}, [], {}, {})
    movable = score_plan([change], {"appointment": "movable"}, 0, 0, {}, [], {}, {})
    assert not fixed.valid and not missing.valid and fixed.terms["move"] == 0
    assert movable.valid and movable.terms["move"] == 3.0 and movable.total == 3.0
    dropped = score_plan([PlanChange(kind="drop", commitment_id="x")], {}, 0, 0, {}, [], {}, {})
    assert not dropped.valid and dropped.terms["drop"] == 0.0


def test_first_label_and_negative_costs():
    result = score_plan(
        [], {}, 1, 2, {"a": 1, "b": 2}, ["b", "a"], {"a": (3, 5), "b": (4, 5)}, {"a": "A", "b": "B"}
    )
    assert result.fairness_label == "overloaded: A covered 3 of last 5"
    assert result.terms == {
        "reassign": 0,
        "move": 0,
        "drop": 0,
        "travel": 0.1,
        "extra_people": 2,
        "fairness": 4.5,
    }
    assert result.total == 6.6
    with pytest.raises(ValueError):
        score_plan([], {}, -1, 0, {}, [], {}, {})
