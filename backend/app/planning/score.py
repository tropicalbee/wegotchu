"""Fairness ledger queries and deterministic plan scoring."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import (
    COST_DROP_DROPPABLE,
    COST_MOVE_MOVABLE,
    COST_PER_EXTRA_PERSON,
    COST_PER_TRAVEL_MIN,
    COST_REASSIGN,
    FAIRNESS_WEIGHT,
    LEDGER_HALF_LIFE_DAYS,
    OVERLOAD_MIN_COVERS,
    OVERLOAD_WINDOW_DAYS,
)
from .models import PlanChange, ScoreBreakdown

if TYPE_CHECKING:
    from ..graph.actor import StoreActor

LEDGER_QUERY = (Path(__file__).resolve().parents[3] / "queries" / "ledger.cypher").read_text(
    encoding="utf-8"
)
BREAK_QUERY = (Path(__file__).resolve().parents[3] / "queries" / "owes_break.cypher").read_text(
    encoding="utf-8"
)
COUNT_QUERY = """
MATCH (p:Person)-[c:COVERED_FOR]->()
WHERE c.date >= date($start) AND c.date <= date($today)
RETURN count(c) AS total, sum(CASE WHEN p.id = $pid THEN 1 ELSE 0 END) AS personal
"""


async def ledger_load(household: StoreActor, person_id: str, today: date) -> float:
    rows = await household.read(
        LEDGER_QUERY,
        {"pid": person_id, "today": today.isoformat(), "half_life": float(LEDGER_HALF_LIFE_DAYS)},
    )
    return float(rows[0]["load"] or 0.0)


async def cover_counts(household: StoreActor, person_id: str, today: date) -> tuple[int, int]:
    rows = await household.read(
        COUNT_QUERY,
        {
            "pid": person_id,
            "today": today.isoformat(),
            "start": (today - timedelta(days=OVERLOAD_WINDOW_DAYS)).isoformat(),
        },
    )
    return int(rows[0]["personal"] or 0), int(rows[0]["total"] or 0)


async def owes_break(household: StoreActor, person_id: str) -> bool:
    """Whether the person last helped as a last resort and nobody else has covered since."""
    rows = await household.read(BREAK_QUERY, {"pid": person_id})
    return bool(rows and rows[0]["owed"])


def overloaded(covered: int, resting: bool) -> bool:
    """The one rule for "has stepped in too often"; the scorer and the ledger view share it."""
    return resting or covered >= OVERLOAD_MIN_COVERS


def score_plan(
    changes: list[PlanChange],
    flexibility: dict[str, str],
    extra_travel_min: int,
    extra_people: int,
    ledger_by_absorber: dict[str, float],
    absorbers: list[str],
    cover_info: dict[str, tuple[int, int]],
    names: dict[str, str],
    resting: frozenset[str] | set[str] = frozenset(),
) -> ScoreBreakdown:
    if extra_travel_min < 0 or extra_people < 0:
        raise ValueError("extra travel and extra people must be nonnegative")
    terms = {
        "changes": 0.0,
        "travel": COST_PER_TRAVEL_MIN * extra_travel_min,
        "extra_people": COST_PER_EXTRA_PERSON * extra_people,
        "fairness": FAIRNESS_WEIGHT * sum(ledger_by_absorber.get(a, 0.0) for a in absorbers),
    }
    valid = True
    for change in changes:
        if change.kind == "reassign":
            terms["changes"] += COST_REASSIGN
        elif change.kind == "move":
            if flexibility.get(change.commitment_id) == "movable":
                terms["changes"] += COST_MOVE_MOVABLE
            else:
                valid = False
        elif change.kind == "drop":
            if flexibility.get(change.commitment_id) == "droppable":
                terms["changes"] += COST_DROP_DROPPABLE
            else:
                valid = False
    label = None
    for absorber in sorted(absorbers):
        count, total = cover_info.get(absorber, (0, 0))
        if overloaded(count, absorber in resting):
            label = f"overloaded: {names[absorber]} covered {count} of last {total}"
            if count < OVERLOAD_MIN_COVERS:
                label = f"overloaded: {names[absorber]} is due a break after a last resort"
            break
    return ScoreBreakdown(
        total=round(sum(terms.values()), 4),
        terms={key: round(value, 4) for key, value in terms.items()},
        fairness_label=label,
        valid=valid,
    )
