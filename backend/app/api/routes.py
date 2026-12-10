"""HTTP routes. Handlers talk to the store actors only, never to relate directly."""

import asyncio
import json
import logging
import re
import time
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

import relate
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from icalendar import Calendar
from pydantic import BaseModel, Field

from ..agents.coordinator import RunContext, run_graph
from ..agents.disruption import has_words
from ..agents.graph_builder import confirm, propose
from ..auth.tokens import InvalidInvite
from ..config import (
    MAX_IMPORT_OCCURRENCES,
    QUERY_CALLS_PER_MINUTE,
    QUERY_MAX_LIMIT,
    QUERY_TIMEOUT_MS,
)
from ..graph.actor import LimitRequired, ReadOnlyViolation
from ..graph.household import build_household
from ..graph.private import build_private
from ..graph.schema import HOUSEHOLD_CONSTRAINTS, PRIVATE_CONSTRAINTS, apply_schema
from ..ingest.ics import expand_calendar, export_calendar
from ..ingest.seed import load_seed
from ..llm.client import CallLog, MissingApiKey, get_llm
from ..planning.apply import (
    AlreadyApplied,
    HouseholdChanged,
    NotApproved,
    PlanNotApplicable,
    PlanNotFound,
    affected_people,
    apply_plan,
    record_approval,
)
from ..planning.provenance import why_not
from ..planning.score import cover_counts, ledger_load
from .deps import AppState, RunRecord, current_member, get_record, get_state
from .sse import stream_response

log = logging.getLogger(__name__)

DEMO_DAY = date(2026, 12, 15)
QUERY_ROW_CAP = QUERY_MAX_LIMIT
SEED_DIR_NAME = "seed"

router = APIRouter(dependencies=[Depends(current_member)])
# Only joining a household works without a member token.
public_router = APIRouter()


class RunBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    mode: Literal["graph", "baseline", "both"] = "both"


class ApprovalBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)
    decision: Literal["approve", "decline"]


class QueryBody(BaseModel):
    cypher: str = Field(min_length=1, max_length=4000)


class BuilderConfirmBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)
    proposal_ids: list[str] = Field(min_length=1)


class JoinBody(BaseModel):
    code: str = Field(min_length=1, max_length=200)


class InviteBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)


def register_errors(app: FastAPI) -> None:
    def mapper(status: int):
        async def handler(_request: Request, exc: Exception) -> JSONResponse:
            detail = exc.args[0] if exc.args else str(exc)
            return JSONResponse(status_code=status, content={"detail": str(detail)})

        return handler

    app.add_exception_handler(PlanNotFound, mapper(404))
    app.add_exception_handler(HouseholdChanged, mapper(409))
    app.add_exception_handler(NotApproved, mapper(409))
    app.add_exception_handler(AlreadyApplied, mapper(409))
    app.add_exception_handler(PlanNotApplicable, mapper(409))


def _safe(value):
    return json.loads(json.dumps(value, default=str))


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _running(state: AppState) -> bool:
    return any(not record.finished for record in state.runs.values())


def _require_self(request: Request, person_id: str) -> None:
    if request.state.member.person_id != person_id:
        raise HTTPException(status_code=403, detail="person scope denied")


# ---- household -------------------------------------------------------------------------


@public_router.post("/auth/join")
async def auth_join(body: JoinBody, request: Request):
    now = time.monotonic()
    key = request.client.host if request.client else "unknown"
    attempts = getattr(request.app.state, "join_attempts", {})
    bucket = [stamp for stamp in attempts.get(key, []) if now - stamp < 900]
    if len(bucket) >= 10:
        raise HTTPException(status_code=429, detail="too many join attempts")
    bucket.append(now)
    attempts[key] = bucket
    request.app.state.join_attempts = attempts
    try:
        member, token = await get_state(request).auth.join(body.code)
    except InvalidInvite as exc:
        raise HTTPException(
            status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from None
    return {"token": token, "person_id": member.person_id, "admin": member.admin}


@router.get("/me")
async def me(request: Request):
    member = request.state.member
    rows = await get_state(request).household.read(
        "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": member.person_id}
    )
    return {"person_id": member.person_id, "name": rows[0]["name"], "admin": member.admin}


@router.post("/auth/logout", status_code=204)
async def auth_logout(request: Request):
    await get_state(request).auth.revoke(request.state.token)
    return Response(status_code=204)


@router.post("/household/invites")
async def create_invite(body: InviteBody, request: Request):
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    try:
        code = await get_state(request).auth.create_invite(body.person_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"code": code, "expires_at": (datetime.now(UTC) + timedelta(hours=24)).isoformat()}


async def rebuild(state: AppState, seed_dir, *, empty: bool) -> None:
    """Wipe every open store through its actor and rebuild from seed. Never touches files."""
    from ..embed.embedder import get_embedder

    for actor in [state.household, *state.private.values()]:
        await actor.write("MATCH (n) DETACH DELETE n")
    embedder = get_embedder(state.settings)
    if empty:
        await apply_schema(state.household, HOUSEHOLD_CONSTRAINTS)
        for actor in state.private.values():
            await apply_schema(actor, PRIVATE_CONSTRAINTS)
    else:
        seed = load_seed(seed_dir)
        await build_household(state.household, seed, seed_dir, embedder)
        for person_id, actor in state.private.items():
            await build_private(actor, seed.private[person_id])
    for actor in [state.household, *state.private.values()]:
        await actor.flush()
    state.runs.clear()


@router.post("/household/reset")
async def reset(request: Request, empty: int = 0):
    state = get_state(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    if not state.settings.allow_reset:
        raise HTTPException(status_code=403, detail="reset is disabled; set ALLOW_RESET=true")
    if _running(state):
        raise HTTPException(status_code=409, detail="a run is in progress; wait for it to finish")
    await rebuild(state, request.app.state.seed_dir, empty=bool(empty))
    return {"status": "reset", "empty": bool(empty)}


@router.post("/household/import-ics")
async def import_ics(request: Request):
    state = get_state(request)
    async with request.form() as form:
        person_id, file = form.get("person_id"), form.get("file")
        if not isinstance(person_id, str) or not hasattr(file, "read"):
            raise HTTPException(status_code=422, detail="person_id and calendar file are required")
        _require_self(request, person_id)
        known = await state.household.read(
            "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": person_id}
        )
        if not known:
            raise HTTPException(status_code=404, detail="unknown person")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", person_id):
            raise HTTPException(
                status_code=422, detail="person id cannot be used as an import filename"
            )
        data = await file.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise HTTPException(status_code=413, detail="calendar exceeds 1 MB")
    try:
        calendar = Calendar.from_ical(data)
        if calendar.name != "VCALENDAR":
            raise ValueError("expected VCALENDAR")
        records = await asyncio.to_thread(expand_calendar, data, person_id, DEMO_DAY, days=7)
    except Exception as exc:  # noqa: BLE001 - calendar libraries expose varied parse exceptions.
        raise HTTPException(status_code=422, detail=f"invalid calendar: {exc}") from None
    if len(records) > MAX_IMPORT_OCCURRENCES:
        raise HTTPException(
            status_code=422,
            detail=f"calendar expands to more than {MAX_IMPORT_OCCURRENCES} events in the window",
        )
    existing = await state.household.read(
        "MATCH (c:Commitment) WHERE c.id IN $ids RETURN c.id AS id, c.owner_id AS owner_id",
        {"ids": [record.id for record in records]},
    )
    if any(row["owner_id"] != person_id for row in existing):
        raise HTTPException(status_code=422, detail="calendar ids belong to another person")
    locations = await state.household.read("MATCH (l:Location) RETURN l.id AS id, l.name AS name")
    location_ids = {}
    for loc in locations:
        location_ids[str(loc["id"]).casefold()] = loc["id"]
    for loc in locations:
        location_ids.setdefault(str(loc["name"]).casefold(), loc["id"])
    unknown_locations: list[str] = []
    vectors = state.embedder.embed([record.title for record in records]) if records else []
    rows = []
    for record, vector in zip(records, vectors, strict=True):
        row = asdict(record)
        row.update(start=record.start.isoformat(), end=record.end.isoformat(), embedding=vector)
        key = (record.location_name or "").casefold()
        if key not in location_ids:
            location_ids[key] = "import-" + uuid4().hex
            if record.location_name:
                unknown_locations.append(record.location_name)
        row["location_id"] = location_ids[key]
        rows.append(row)
    imports_dir = state.settings.imports_dir
    if not imports_dir.is_absolute():
        imports_dir = Path(__file__).resolve().parents[3] / imports_dir
    imports_dir.mkdir(parents=True, exist_ok=True)
    filename = imports_dir / f"{person_id}-{datetime.now(UTC):%Y%m%dT%H%M%S%f}.ics"
    try:
        with filename.open("xb") as output:
            output.write(data)
    except FileExistsError:
        raise HTTPException(
            status_code=409, detail="import filename already exists; retry"
        ) from None
    if rows:
        await state.household.transaction(
            [
                (
                    (
                        "UNWIND $rows AS row MERGE (c:Commitment {id: row.id}) "
                        "ON CREATE SET c.version=1 ON MATCH SET c.version=coalesce(c.version, 0)+1 "
                        "SET c.uid=row.uid, c.title=row.title, c.start=datetime(row.start), "
                        "c.end=datetime(row.end), c.owner_id=row.owner_id, c.kind=row.kind, "
                        "c.visibility=row.visibility, c.source='ics', c.emb=vector(row.embedding, 384, FLOAT32)"
                    ),
                    {"rows": rows},
                ),
                (
                    (
                        "UNWIND $rows AS row MATCH (p:Person {id: row.owner_id}), "
                        "(c:Commitment {id: row.id}) MERGE (p)-[:ATTENDS]->(c)"
                    ),
                    {"rows": rows},
                ),
                (
                    (
                        "UNWIND $rows AS row MERGE (l:Location {id: row.location_id}) "
                        "ON CREATE SET l.name=row.location_name WITH row, l "
                        "MATCH (c:Commitment {id: row.id}) MERGE (c)-[:AT]->(l)"
                    ),
                    {"rows": rows},
                ),
            ]
        )
    return {
        "imported": len(rows) - len(existing),
        "updated": len(existing),
        "unknown_locations": unknown_locations,
    }


EDGE_QUERIES = {
    "ATTENDS": "MATCH (a:Person)-[r:ATTENDS]->(b:Commitment)",
    "FOR": "MATCH (a:Commitment)-[r:FOR]->(b:Person)",
    "REQUIRES": "MATCH (a:Commitment)-[r:REQUIRES]->(b:Person)",
    "AT": "MATCH (a:Commitment)-[r:AT]->(b:Location)",
    "DEPENDS_ON": "MATCH (a:Commitment)-[r:DEPENDS_ON]->(b:Commitment)",
    "CARES_FOR": "MATCH (a:Person)-[r:CARES_FOR]->(b:Person)",
    "TRAVEL": "MATCH (a:Location)-[r:TRAVEL]->(b:Location)",
}


@router.get("/household/graph")
async def household_graph(request: Request):
    household = get_state(request).household
    people = await household.read(
        "MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.role AS role, "
        "p.has_agent AS has_agent, p.can_drive AS can_drive, p.is_dependent AS is_dependent"
    )
    commitments = await household.read(
        "MATCH (c:Commitment) RETURN c.id AS id, c.title AS title, c.start AS start, "
        "c.end AS end, c.owner_id AS owner_id, c.kind AS kind, c.version AS version"
    )
    locations = await household.read("MATCH (l:Location) RETURN l.id AS id, l.name AS name")
    nodes = (
        [{"data": {**p, "label": p["name"], "type": "Person"}} for p in people]
        + [
            {
                "data": {
                    **c,
                    "start": _iso(c["start"]),
                    "end": _iso(c["end"]),
                    "label": c["title"],
                    "type": "Commitment",
                }
            }
            for c in commitments
        ]
        + [{"data": {**loc, "label": loc["name"], "type": "Location"}} for loc in locations]
    )
    edges = []
    for kind, match in EDGE_QUERIES.items():
        rows = await household.read(
            f"{match} RETURN a.id AS source, b.id AS target"
            + (", r.capability AS capability" if kind == "REQUIRES" else "")
            + (", r.minutes AS minutes" if kind == "TRAVEL" else "")
        )
        for index, row in enumerate(rows):
            edges.append(
                {
                    "data": {
                        **row,
                        "id": f"{kind}:{row['source']}:{row['target']}:{index}",
                        "type": kind,
                    }
                }
            )
    return {"nodes": nodes, "edges": edges}


# ---- builder (S15) ---------------------------------------------------------------------


@router.post("/builder/propose/{person_id}")
async def builder_propose(person_id: str, request: Request):
    state = get_state(request)
    _require_self(request, person_id)
    known = await state.household.read(
        "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": person_id}
    )
    if not known:
        raise HTTPException(status_code=404, detail="unknown person")
    llm = get_llm(state.settings, CallLog(state.settings.llm_max_calls_per_run))
    proposals = await propose(state.household, llm, person_id)
    state.pending.set(person_id, proposals)
    return {"person_id": person_id, "proposals": state.pending.as_dict()[person_id]}


@router.get("/builder/pending")
async def builder_pending(request: Request):
    return get_state(request).pending.as_dict()


@router.post("/builder/confirm")
async def builder_confirm(body: BuilderConfirmBody, request: Request):
    state = get_state(request)
    _require_self(request, body.person_id)
    try:
        proposals = state.pending.selected(body.person_id, body.proposal_ids)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown proposal id") from None
    try:
        result = await confirm(
            state.household, state.private.get(body.person_id), proposals, body.person_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    state.pending.pop(body.person_id, body.proposal_ids)
    return result


# ---- runs ------------------------------------------------------------------------------


def _translator(record: RunRecord):
    """Turn coordinator events into the public SSE vocabulary."""

    async def emit(event: dict) -> None:
        kind = event.get("type")
        if kind == "step":
            await record.publish(
                "message",
                {"from_agent": "coordinator", "kind": "info", "public_text": event["thought"]},
            )
        elif kind == "plans":
            await record.publish("plans", {"plans": event["plans"]})
        elif kind == "tool":
            if not event.get("ok"):
                return
            tool, result = event["tool"], event.get("result")
            if tool == "match_disruption":
                await record.publish("match", result)
            elif tool == "find_cascade":
                for item in result:
                    await record.publish("hop", item)
            elif tool == "propose_plan":
                plan = result["plan"]
                await record.publish(
                    "sandbox",
                    {
                        "plan_id": plan["plan_id"],
                        "sandbox": plan["sandbox"],
                        "score": plan["score"],
                        "rejected_for": plan["rejected_for"],
                    },
                )
            elif tool == "ask":
                reply = result["reply"]
                await record.publish(
                    "message",
                    {"kind": reply["decision"].lower(), "public_text": reply["public_text"]},
                )

    return emit


def _error_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"


async def _run_baseline(state: AppState, record: RunRecord, text: str, llm_factory) -> dict:
    try:
        from ..agents.baseline import run_baseline
    except ImportError:
        return {"status": "skipped"}
    try:
        log_ = CallLog(state.settings.llm_max_calls_per_run)
        ctx = RunContext(
            household=state.household,
            private={},
            embedder=state.embedder,
            llm=llm_factory(log_),
            settings=state.settings,
            log=log_,
        )
        result = await run_baseline(ctx, text)
        plan = result.plans[0] if result.plans else None
        record.baseline_run_id = result.run_id
        return {
            "status": "ok",
            "run_id": result.run_id,
            "valid": plan.sandbox.valid if plan else None,
            "violations": [v.model_dump() for v in plan.sandbox.violations] if plan else [],
        }
    except Exception as exc:  # noqa: BLE001 - baseline must never fail the graph run
        log.warning("baseline run failed: %s", _error_text(exc))
        return {"status": "error", "message": _error_text(exc)}


async def _execute(state: AppState, record: RunRecord, text: str, mode: str, llm_factory) -> None:
    status = "ok"
    try:
        baseline_task = None
        if mode in ("baseline", "both"):
            baseline_task = asyncio.create_task(_run_baseline(state, record, text, llm_factory))
        if mode in ("graph", "both"):
            try:
                log_ = CallLog(state.settings.llm_max_calls_per_run)
                ctx = RunContext(
                    household=state.household,
                    private=state.private,
                    embedder=state.embedder,
                    llm=llm_factory(log_),
                    settings=state.settings,
                    log=log_,
                    emit=_translator(record),
                )
                await run_graph(ctx, text, run_id=record.run_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reported as an SSE error event
                status = "error"
                await record.publish("error", {"message": _error_text(exc)})
        baseline = await baseline_task if baseline_task else {"status": "skipped"}
        await record.publish(
            "done", {"run_id": record.run_id, "status": status, "baseline": baseline}, finish=True
        )
    except asyncio.CancelledError:
        record.finished = True
        raise
    except Exception as exc:
        log.exception("run failed")
        await record.publish("error", {"message": _error_text(exc)})
        await record.publish("done", {"run_id": record.run_id, "status": "error"}, finish=True)


@router.post("/runs", status_code=202)
async def start_run(body: RunBody, request: Request):
    state = get_state(request)
    settings = state.settings
    if _running(state):
        raise HTTPException(status_code=409, detail="a run is already in progress")

    def llm_factory(log_):
        return get_llm(settings, log_)

    try:
        llm_factory(CallLog(0))
    except MissingApiKey as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not has_words(body.text):
        raise HTTPException(
            status_code=422,
            detail="describe the change in words, for example: Sarah's meeting runs till 18:30",
        )
    record = RunRecord(run_id=uuid4().hex)
    state.runs[record.run_id] = record
    task = asyncio.create_task(_execute(state, record, body.text, body.mode, llm_factory))
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return {"run_id": record.run_id}


@router.get("/runs/{run_id}/stream")
async def run_stream(run_id: str, request: Request):
    return stream_response(get_record(get_state(request), run_id))


async def _plan_rows(household, run_id: str) -> list[dict]:
    plans = await household.read(
        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan) "
        "RETURN p.id AS plan_id, p.score AS score, p.valid AS valid, "
        "p.score_breakdown_json AS breakdown, p.applied AS applied",
        {"run": run_id},
    )
    rows = []
    for plan in plans:
        pid = plan["plan_id"]
        changes = await household.read(
            "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.to_value AS to_value",
            {"id": pid},
        )
        violations = await household.read(
            "MATCH (:Plan {id: $id})-[:VIOLATES]->(v:Violation) "
            "RETURN v.rule AS rule, v.message AS message",
            {"id": pid},
        )
        rejected = await household.read(
            "MATCH (:Plan {id: $id})-[r:REJECTED_FOR]->(p:Person) "
            "RETURN r.reason AS reason, p.id AS person_id",
            {"id": pid},
        )
        approvals = await household.read(
            "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) "
            "RETURN a.person_id AS person_id, a.decision AS decision",
            {"id": pid},
        )
        rows.append(
            {
                "plan_id": pid,
                "score": plan["score"],
                "valid": plan["valid"],
                "applied": bool(plan["applied"]),
                "score_breakdown": json.loads(plan["breakdown"]),
                "changes": [json.loads(c["to_value"]) for c in changes],
                "violations": violations,
                "rejected_for": rejected[0]["reason"] if rejected else None,
                "rejected_person": rejected[0]["person_id"] if rejected else None,
                "approvals": approvals,
                "affected_people": await affected_people(household, pid),
            }
        )
    rows.sort(
        key=lambda r: (r["rejected_for"] is not None, not r["valid"], r["score"], r["plan_id"])
    )
    return rows


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    state = get_state(request)
    household = state.household
    runs = await household.read(
        "MATCH (r:Run {id: $id}) RETURN r.mode AS mode, r.llm_provider AS provider, "
        "r.llm_model AS model, r.started_at AS started_at",
        {"id": run_id},
    )
    record = state.runs.get(run_id)
    if not runs:
        if record is None:
            raise HTTPException(status_code=404, detail="unknown run")
        return {"run_id": run_id, "status": "running" if not record.finished else "no result"}
    disruption = await household.read(
        "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption)-[a:AFFECTS]->(c:Commitment) "
        "RETURN d.text AS text, a.kind AS kind, a.new_start AS new_start, a.new_end AS new_end, "
        "c.id AS commitment_id, c.title AS title",
        {"id": run_id},
    )
    breaks = await household.read(
        "MATCH (:Run {id: $id})-[b:BROKE]->(c:Commitment) "
        "RETURN c.id AS commitment_id, c.title AS title, b.hop AS hop, b.reason AS reason "
        "ORDER BY b.hop, c.id",
        {"id": run_id},
    )
    called = await household.read(
        "MATCH (:Run {id: $id})-[:CALLED]->(m:Message) RETURN m.id AS id", {"id": run_id}
    )
    skip = {row["id"] for row in called}
    messages = await household.read(
        "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message) "
        "RETURN m.id AS id, m.ts AS ts, m.from_agent AS from_agent, m.to_agent AS to_agent, "
        "m.kind AS kind, m.public_text AS public_text ORDER BY m.ts",
        {"id": run_id},
    )
    messages = [{k: v for k, v in m.items() if k != "id"} for m in messages if m["id"] not in skip]
    run = runs[0]
    return _safe(
        {
            "run_id": run_id,
            "status": "done" if record is None or record.finished else "running",
            "mode": run["mode"],
            "provider": run["provider"],
            "model": run["model"],
            "started_at": run["started_at"],
            "disruption": disruption[0] if disruption else None,
            "breaks": breaks,
            "messages": messages,
            "plans": await _plan_rows(household, run_id),
        }
    )


@router.get("/runs/{run_id}/why/{person_id}")
async def run_why(run_id: str, person_id: str, request: Request):
    household = get_state(request).household
    runs = await household.read("MATCH (r:Run {id: $id}) RETURN r.id AS id", {"id": run_id})
    if not runs:
        raise HTTPException(status_code=404, detail="unknown run")
    return _safe((await why_not(household, run_id, person_id)).model_dump())


# ---- plans -----------------------------------------------------------------------------


@router.post("/plans/{plan_id}/approve")
async def approve(plan_id: str, body: ApprovalBody, request: Request):
    household = get_state(request).household
    _require_self(request, body.person_id)
    affected = await affected_people(household, plan_id)
    if body.person_id not in affected:
        raise HTTPException(status_code=422, detail="person is not affected by this plan")
    await record_approval(household, plan_id, body.person_id, body.decision)
    return {"plan_id": plan_id, "person_id": body.person_id, "decision": body.decision}


@router.post("/plans/{plan_id}/apply")
async def apply(plan_id: str, request: Request):
    state = get_state(request)
    bookmark = await apply_plan(state.household, plan_id, private=state.private)
    return {"plan_id": plan_id, "bookmark": bookmark}


# ---- ledger, export, query -------------------------------------------------------------


@router.get("/ledger")
async def ledger(request: Request):
    household = get_state(request).household
    people = await household.read(
        "MATCH (p:Person) RETURN p.id AS id, p.name AS name ORDER BY p.id"
    )
    result = []
    for person in people:
        load = await ledger_load(household, person["id"], DEMO_DAY)
        covered, total = await cover_counts(household, person["id"], DEMO_DAY)
        result.append(
            {
                "person_id": person["id"],
                "name": person["name"],
                "load": load,
                "covered": covered,
                "total": total,
            }
        )
    return {"day": DEMO_DAY.isoformat(), "people": result}


@router.get("/export/{person_id}.ics")
async def export(person_id: str, request: Request):
    household = get_state(request).household
    member = request.state.member
    if member.person_id != person_id:
        if not member.admin:
            raise HTTPException(status_code=403, detail="person scope denied")
        cares = await household.read(
            "MATCH (a:Person {id: $admin})-[:CARES_FOR]->(p:Person {id: $target}) RETURN p.id AS id",
            {"admin": member.person_id, "target": person_id},
        )
        if not cares:
            raise HTTPException(status_code=403, detail="care scope denied")
    known = await household.read("MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": person_id})
    if not known:
        raise HTTPException(status_code=404, detail="unknown person")
    data = await export_calendar(household, person_id)
    return Response(
        content=data,
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="{person_id}.ics"'},
    )


@router.post("/query")
async def query(body: QueryBody, request: Request):
    state = get_state(request)
    household = state.household
    now = time.monotonic()
    calls = getattr(request.app.state, "query_calls", {})
    person_id = request.state.member.person_id
    bucket = [stamp for stamp in calls.get(person_id, []) if now - stamp < 60]
    if len(bucket) >= QUERY_CALLS_PER_MINUTE:
        calls[person_id] = bucket
        request.app.state.query_calls = calls
        raise HTTPException(status_code=429, detail="too many queries, wait a minute")
    bucket.append(now)
    calls[person_id] = bucket
    request.app.state.query_calls = calls
    try:
        rows = await household.read(
            body.cypher,
            limit=QUERY_ROW_CAP + 1,
            max_limit=QUERY_MAX_LIMIT,
            timeout_ms=QUERY_TIMEOUT_MS,
        )
    except LimitRequired as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ReadOnlyViolation:
        raise HTTPException(status_code=400, detail="only read-only queries are allowed") from None
    except relate.Error as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    truncated = len(rows) > QUERY_ROW_CAP
    rows = _safe(rows[:QUERY_ROW_CAP])
    return {"columns": list(rows[0]) if rows else [], "rows": rows, "truncated": truncated}
