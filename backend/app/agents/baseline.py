"""Baseline mode: an LLM sees only a flat calendar and picks who covers the break."""

from datetime import date, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..llm.client import load_prompt
from ..planning.models import PlanChange, RankedPlan, RunResult, SandboxResult, Violation
from ..planning.provenance import write_run
from ..planning.sandbox import snapshot_subgraph, validate_plan_async
from ..planning.score import cover_counts, ledger_load, owes_break, score_plan
from .coordinator import RunContext
from .understand import match_for_run

DAY_ROWS = (
    "MATCH (c:Commitment) OPTIONAL MATCH (c)-[:AT]->(l:Location) MATCH (p:Person {id: c.owner_id}) "
    "RETURN c.id AS id, c.title AS title, c.start AS start, c.end AS end, "
    "c.visibility AS visibility, p.id AS person_id, p.name AS person, l.name AS location"
)


class BaselinePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Null or empty: nothing has to change.
    changes: list[PlanChange] | None = Field(default=None, max_length=3)
    explanation: str

    @field_validator("changes")
    @classmethod
    def no_extend(cls, changes):
        if any(change.kind in ("extend", "cover") for change in changes or ()):
            raise ValueError("baseline changes must be reassign, move or drop")
        return changes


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
            lines.append(f"{span}  {row['person']}  Busy  [id={row.get('id', '')}]")
        else:
            place = f"@{row['location']}" if row["location"] else "no place set"
            lines.append(
                f"{span}  {row['person']}  {row['title']}  {place}  [id={row.get('id', '')}]"
            )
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


def _on_the_clock(change: PlanChange, zone) -> PlanChange:
    """The assistant sees clock times without a zone, so any offset it adds is a guess."""
    times = {"new_start": change.new_start, "new_end": change.new_end}
    return change.model_copy(update={k: v.replace(tzinfo=zone) for k, v in times.items() if v})


def _repeats(change: PlanChange, trigger: PlanChange, event: dict) -> bool:
    """Whether a change only says again what the family reported."""
    if change.commitment_id != trigger.commitment_id:
        return False
    if change.kind == "drop" or trigger.kind == "drop":
        return change.kind == trigger.kind
    if change.kind != "move" or trigger.kind not in ("move", "extend"):
        return False
    if change.new_start != (trigger.new_start or _dt(event["start"])):
        return False
    return trigger.kind == "move" or change.new_end == trigger.new_end


def person_id(chosen: str, names: dict[str, str]) -> str:
    """The model may answer with an id ("emma") or the name it was shown ("Emma")."""
    if chosen in names:
        return chosen
    wanted = chosen.strip().casefold()
    for pid, name in names.items():
        if wanted in (pid.casefold(), str(name).casefold()):
            return pid
    raise ValueError(f"baseline chose unknown person {chosen!r}")


async def run_baseline(
    ctx: RunContext,
    text: str,
    *,
    day: date = date(2026, 12, 15),
    flexibility: dict[str, str] | None = None,
) -> RunResult:
    run_id = uuid4().hex
    match = await match_for_run(
        ctx.household,
        ctx.embedder,
        ctx.llm,
        text,
        day=day,
        about=ctx.about,
        understood=ctx.understood,
    )
    day = match.day or day
    rows = await load_day_rows(ctx.household, day)
    ordered = await ctx.household.read(
        "MATCH (p:Person) WHERE p.seq IS NOT NULL RETURN p.id AS id ORDER BY p.seq"
    )
    person_order = {row["id"]: index for index, row in enumerate(ordered)}
    flat = flat_calendar_text(rows, person_order=person_order)
    change = match.change
    trigger = PlanChange(
        kind="drop" if change.kind == "cancel" else change.kind,
        commitment_id=match.commitment_id,
        new_start=change.new_start,
        new_end=change.new_end,
    )
    broken = (
        next(r for r in rows if r["id"] == match.commitment_id)
        if change.kind == "cover"
        else _broken_commitment(rows, match)
    )
    people = await ctx.household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    names = {p["id"]: p["name"] for p in people}
    roster = ", ".join(
        f"{pid}={names[pid]}"
        for pid in sorted(names, key=lambda pid: (person_order.get(pid, len(person_order)), pid))
    )
    user = (
        f"DISRUPTION: {text}\n"
        f"BROKEN: {broken['title']}\n"
        f"BROKEN_ID: {broken['id']}\n"
        f"BROKEN_TIME: {_dt(broken['start']):%H:%M}-{_dt(broken['end']):%H:%M}\n"
        f"BROKEN_OWNER: {names.get(match.dropped_person, broken['person'])}\n"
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
    event = next(r for r in rows if r["id"] == match.commitment_id)
    zone = _dt(event["start"]).tzinfo
    changes = [_on_the_clock(c, zone) for c in answer.changes or []]
    changes = [c for c in changes if not _repeats(c, trigger, event)]
    if not changes:
        result = RunResult(run_id=run_id, mode="baseline", match=match, breaks=[], plans=[])
        await write_run(
            ctx.household,
            result,
            text=text,
            trigger=trigger,
            messages=[],
            plans=[],
            provider=ctx.llm.provider,
            model=ctx.llm.model,
        )
        await ctx.emit({"type": "plans", "plans": []})
        return result
    flexibility = flexibility or {}
    subgraph = await snapshot_subgraph(ctx.household, day, list(names))
    disrupted = subgraph.model_copy(deep=True)
    for row in disrupted.commitments:
        if row["id"] == trigger.commitment_id:
            if trigger.new_start:
                row["start"] = trigger.new_start.isoformat()
            if trigger.new_end:
                row["end"] = trigger.new_end.isoformat()
    if trigger.kind == "drop":
        disrupted.commitments = [
            r for r in disrupted.commitments if r["id"] != trigger.commitment_id
        ]
        disrupted.edges = [
            e for e in disrupted.edges if trigger.commitment_id not in (e["from_id"], e["to_id"])
        ]
    ids = {row["id"] for row in disrupted.commitments}
    unknown = [c.commitment_id for c in changes if c.commitment_id not in ids]
    unknown_people = [
        c.to_person_id for c in changes if c.to_person_id and c.to_person_id not in names
    ]
    if unknown or unknown_people:
        sandbox = SandboxResult(
            valid=False,
            violations=[
                Violation(rule="unknown_id", message=f"Unknown commitment or person id: {value}")
                for value in [*unknown, *unknown_people]
            ],
        )
    else:
        sandbox = await validate_plan_async(disrupted, changes, flexibility)
        by_id = {row["id"]: row for row in disrupted.commitments}
        unknown_flex = [
            c for c in changes if c.kind in {"move", "drop"} and c.commitment_id not in flexibility
        ]
        if unknown_flex:
            titles = {by_id[c.commitment_id]["title"] for c in unknown_flex}
            violations = [
                v
                for v in sandbox.violations
                if not (
                    v.rule == "fixed_moved"
                    and any(v.message.startswith(title + " ") for title in titles)
                )
            ]
            violations.extend(
                Violation(
                    rule="fixed_moved",
                    message=f"{by_id[c.commitment_id]['title']}: flexibility unknown to a flat calendar",
                )
                for c in unknown_flex
            )
            sandbox = SandboxResult(valid=False, violations=violations)
    if change.kind == "cover" and not any(
        c.kind == "reassign"
        and c.commitment_id == match.commitment_id
        and c.to_person_id != match.dropped_person
        for c in changes
    ):
        missing = Violation(rule="needs_cover", message="Someone still has to take it")
        sandbox = SandboxResult(valid=False, violations=[*sandbox.violations, missing])
    absorbers = sorted({c.to_person_id for c in changes if c.to_person_id in names})
    originals = {r["id"]: r for r in subgraph.commitments}
    original_owner = originals.get(
        next((c.commitment_id for c in changes if c.kind == "reassign"), ""), {}
    ).get("owner_id")
    other_owners = (
        {originals[c.commitment_id]["owner_id"] for c in changes if c.commitment_id in originals}
        - set(absorbers)
        - {original_owner}
    )
    score = score_plan(
        changes,
        flexibility,
        sum(_extra_travel(subgraph, c) for c in changes if c.kind == "reassign"),
        len(other_owners),
        {p: await ledger_load(ctx.household, p, day) for p in absorbers},
        absorbers,
        {p: await cover_counts(ctx.household, p, day) for p in absorbers},
        names,
        {p for p in absorbers if await owes_break(ctx.household, p)},
    )
    plan = RankedPlan(
        plan_id=uuid4().hex,
        changes=changes,
        sandbox=sandbox,
        score=score,
        rejected_for=(
            "invalid"
            if not sandbox.valid or not score.valid
            else ("fairness" if score.fairness_label else None)
        ),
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
