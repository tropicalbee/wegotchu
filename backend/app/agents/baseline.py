"""Baseline mode: an LLM sees only a flat calendar and picks who covers the break."""

from datetime import date, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from ..llm.client import load_prompt
from ..planning.models import PlanChange, RankedPlan, RunResult
from ..planning.provenance import write_run
from ..planning.sandbox import snapshot_subgraph, validate_plan_async
from ..planning.score import cover_counts, ledger_load, score_plan
from .coordinator import RunContext
from .disruption import match_disruption

DAY_ROWS = (
    "MATCH (c:Commitment)-[:AT]->(l:Location) MATCH (p:Person {id: c.owner_id}) "
    "RETURN c.id AS id, c.title AS title, c.start AS start, c.end AS end, "
    "c.visibility AS visibility, p.id AS person_id, p.name AS person, l.name AS location"
)


class BaselinePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    covered_by: str
    explanation: str


def _dt(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


async def load_day_rows(household, day: date) -> list[dict]:
    rows = await household.read(DAY_ROWS)
    return [r for r in rows if _dt(r["start"]).date() == day]


def flat_calendar_text(rows: list[dict], *, person_order: dict[str, int] | None = None) -> str:
    """One line per commitment, as a family calendar shows it: no relationships."""
    lines = []
    order = dict(person_order or {})
    for row in rows:
        key = row.get("person_id", row["person"])
        if key not in order:
            order[key] = len(order)
    for row in sorted(
        rows,
        key=lambda r: (order[r.get("person_id", r["person"])], _dt(r["start"]), r["title"]),
    ):
        span = f"{_dt(row['start']):%H:%M}-{_dt(row['end']):%H:%M}"
        if row.get("visibility") == "busy_only":
            lines.append(f"{span}  {row['person']}  Busy")
        else:
            lines.append(f"{span}  {row['person']}  {row['title']}  @{row['location']}")
    return "\n".join(lines)


def _broken_commitment(rows: list[dict], match) -> dict:
    """The owner's later commitment that now overlaps the changed one, as a calendar sees it."""
    disrupted = next(r for r in rows if r["id"] == match.commitment_id)
    change = match.change
    start = change.new_start or _dt(disrupted["start"])
    end = change.new_end or _dt(disrupted["end"])
    clashes = [
        r
        for r in rows
        if r["id"] != disrupted["id"]
        and r["person_id"] == disrupted["person_id"]
        and _dt(r["start"]) < end
        and start < _dt(r["end"])
        and _dt(r["start"]) >= _dt(disrupted["start"])
    ]
    clashes.sort(key=lambda r: _dt(r["start"]))
    return clashes[0] if clashes else disrupted


def _extra_travel(subgraph, change: PlanChange) -> int:
    commitments = {c["id"]: c for c in subgraph.commitments}
    target = commitments.get(change.commitment_id)
    if target is None:
        return 0
    at = {e["from_id"]: e["to_id"] for e in subgraph.edges if e["type"] == "AT"}
    travel = {(t["from_id"], t["to_id"]): t["minutes"] for t in subgraph.travel}
    start = _dt(target["start"])
    earlier = [
        c
        for c in commitments.values()
        if c["owner_id"] == change.to_person_id
        and c["id"] != target["id"]
        and _dt(c["end"]) <= start
    ]
    if not earlier:
        return 0
    latest = max(earlier, key=lambda c: _dt(c["end"]))
    return travel.get((at.get(latest["id"]), at.get(target["id"])), 0)


def person_id(chosen: str, names: dict[str, str]) -> str:
    """The model may answer with an id ("emma") or the name it was shown ("Emma")."""
    if chosen in names:
        return chosen
    wanted = chosen.strip().casefold()
    for pid, name in names.items():
        if wanted in (pid.casefold(), str(name).casefold()):
            return pid
    raise ValueError(f"baseline chose unknown person {chosen!r}")


async def run_baseline(ctx: RunContext, text: str, *, day: date = date(2026, 12, 15)) -> RunResult:
    run_id = uuid4().hex
    rows = await load_day_rows(ctx.household, day)
    ordered = await ctx.household.read(
        "MATCH (p:Person) WHERE p.seq IS NOT NULL RETURN p.id AS id ORDER BY p.seq"
    )
    person_order = {row["id"]: index for index, row in enumerate(ordered)}
    flat = flat_calendar_text(rows, person_order=person_order)
    match = await match_disruption(ctx.household, ctx.embedder, ctx.llm, text, day=day)
    change = match.change
    trigger = PlanChange(
        kind="drop" if change.kind == "cancel" else change.kind,
        commitment_id=match.commitment_id,
        new_start=change.new_start,
        new_end=change.new_end,
    )
    broken = _broken_commitment(rows, match)
    people = await ctx.household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    names = {p["id"]: p["name"] for p in people}
    roster = ", ".join(f"{pid}={name}" for pid, name in names.items())
    user = (
        f"DISRUPTION: {text}\n"
        f"BROKEN: {broken['title']}\n"
        f"BROKEN_OWNER: {broken['person']}\n"
        f"PEOPLE: {roster}\n"
        f"CALENDAR:\n{flat}"
    )
    answer = await ctx.llm.complete_json(
        purpose="baseline_plan",
        system=load_prompt("baseline_plan"),
        user=user,
        schema=BaselinePlan,
        agent="baseline",
    )
    covered_by = person_id(answer.covered_by, names)
    changes = [PlanChange(kind="reassign", commitment_id=broken["id"], to_person_id=covered_by)]
    subgraph = await snapshot_subgraph(ctx.household, day, list(names))
    disrupted = subgraph.model_copy(deep=True)
    for row in disrupted.commitments:
        if row["id"] == trigger.commitment_id:
            if trigger.new_start:
                row["start"] = trigger.new_start.isoformat()
            if trigger.new_end:
                row["end"] = trigger.new_end.isoformat()
    sandbox = await validate_plan_async(disrupted, changes, {})
    absorber = covered_by
    score = score_plan(
        changes,
        {},
        _extra_travel(subgraph, changes[0]),
        0,
        {absorber: await ledger_load(ctx.household, absorber, day)},
        [absorber],
        {absorber: await cover_counts(ctx.household, absorber, day)},
        names,
    )
    plan = RankedPlan(
        plan_id=uuid4().hex,
        changes=changes,
        sandbox=sandbox,
        score=score,
        rejected_for=None if sandbox.valid and score.valid else "invalid",
    )
    result = RunResult(run_id=run_id, mode="baseline", match=match, breaks=[], plans=[plan])
    await write_run(
        ctx.household,
        result,
        text=text,
        trigger=trigger,
        messages=[],
        plans=[plan],
        provider=ctx.llm.provider,
        model=ctx.llm.model,
    )
    await ctx.emit({"type": "plans", "plans": [plan.model_dump(mode="json")]})
    return result
