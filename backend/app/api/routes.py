"""HTTP routes. Handlers talk to the store actors only, never to relate directly."""

import asyncio
import json
import logging
import math
import re
import time
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import uuid4

import relate
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from icalendar import Calendar
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from ..agents.chat import answer_question, sort_message
from ..agents.coordinator import RunContext, run_graph
from ..agents.disruption import has_words
from ..agents.graph_builder import confirm, propose
from ..auth.tokens import InvalidInvite, Unauthenticated
from ..config import (
    CHAT_CALLS_PER_MINUTE,
    CHAT_WINDOW_S,
    FEED_CALLS_PER_MINUTE,
    FEED_WINDOW_S,
    JOIN_CALLS_PER_WINDOW,
    JOIN_WINDOW_S,
    LEDGER_HALF_LIFE_DAYS,
    LEDGER_HISTORY_ROWS,
    MAX_IMPORT_OCCURRENCES,
    OVERLOAD_MIN_COVERS,
    OVERLOAD_WINDOW_DAYS,
    QUERY_CALLS_PER_MINUTE,
    QUERY_MAX_LIMIT,
    QUERY_TIMEOUT_MS,
    QUERY_WINDOW_S,
)
from ..explore import WRITE_REFUSED, answer_reader, draw, list_presets, message_page
from ..graph.actor import LimitRequired, ReadOnlyViolation
from ..graph.household import build_household
from ..graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema
from ..graph.visibility import NotOwner, UnknownCommitment, conceal, reveal, set_visibility
from ..ingest.ics import expand_calendar, export_calendar
from ..ingest.seed import load_seed
from ..llm.budget import DailyBudgetSpent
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
from ..planning.overrule import OverruleError, load_target, record_overrule
from ..planning.provenance import reported_by as reporter_context
from ..planning.provenance import retry_of as retry_context
from ..planning.provenance import why_not
from ..planning.score import cover_counts, ledger_load
from ..ratelimit import RateLimited, client_key
from ..thread import plan_card, post_message, timeline
from .deps import AppState, RunRecord, current_member, get_record, get_state
from .sse import stream_response

log = logging.getLogger(__name__)

DEMO_DAY = date(2026, 12, 15)
QUERY_ROW_CAP = QUERY_MAX_LIMIT
SEED_DIR_NAME = "seed"

router = APIRouter(dependencies=[Depends(current_member)])
# Joining and calendar subscriptions work without a member token.
public_router = APIRouter()


class RunBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    mode: Literal["graph", "baseline", "both"] = "both"


class OverruleBody(BaseModel):
    message_id: str = Field(min_length=1, max_length=128)


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)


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

    async def limited(_request: Request, exc: RateLimited):
        seconds = max(1, math.ceil(exc.retry_after_s))
        return JSONResponse(
            status_code=429,
            content={"detail": f"too many requests, try again in {seconds} seconds"},
            headers={"Retry-After": str(seconds)},
        )

    app.add_exception_handler(RateLimited, limited)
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


def _plan_decision_lock(request: Request) -> asyncio.Lock:
    """Serialize apply and overrule across their read checks and write transaction."""
    lock = getattr(request.app.state, "plan_decision_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.plan_decision_lock = lock
    return lock


def _client_limit(request, bucket, limit, window_s):
    state = get_state(request)
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit(bucket, key, limit=limit, window_s=window_s)


def _call_log(state: AppState) -> CallLog:
    """A per-run call log charged to the household's daily budget (live providers only)."""
    return CallLog(state.settings.llm_max_calls_per_run, state.budget)


def _require_budget(state: AppState) -> None:
    if state.budget is None:
        return
    try:
        state.budget.ensure_available()
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None


async def _persist_budget(state: AppState) -> None:
    if state.budget is None:
        return
    try:
        await state.budget.persist()
    except Exception:  # saving usage must never fail the operation it follows
        log.exception("saving today's AI usage failed")


def _require_self(request: Request, person_id: str) -> None:
    if request.state.member.person_id != person_id:
        raise HTTPException(status_code=403, detail="person scope denied")


# ---- household -------------------------------------------------------------------------


@public_router.post("/auth/join")
async def auth_join(body: JoinBody, request: Request):
    _client_limit(request, "join", JOIN_CALLS_PER_WINDOW, JOIN_WINDOW_S)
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
    household = get_state(request).household
    rows = await household.read(
        "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": member.person_id}
    )
    families = await household.read("MATCH (h:Household {id: 'household'}) RETURN h.name AS name")
    return {
        "person_id": member.person_id,
        "name": rows[0]["name"],
        "admin": member.admin,
        "household_name": families[0]["name"] if families else None,
    }


@router.post("/me/calendar-feed", status_code=201)
async def create_calendar_feed(request: Request):
    state = get_state(request)
    token = await state.auth.create_feed(request.state.member.person_id)
    url = f"{state.settings.public_base_url.rstrip('/')}/calendar/{token}.ics"
    parts = urlsplit(url)
    webcal_url = urlunsplit(("webcal", parts.netloc, parts.path, parts.query, parts.fragment))
    google_url = "https://calendar.google.com/calendar/render?" + urlencode({"cid": webcal_url})
    return {"url": url, "webcal_url": webcal_url, "google_url": google_url}


@router.delete("/me/calendar-feed", status_code=204)
async def delete_calendar_feed(request: Request):
    await get_state(request).auth.revoke_feed(request.state.member.person_id)
    return Response(status_code=204)


@public_router.get("/calendar/{token}.ics")
async def calendar_feed(token: str, request: Request):
    _client_limit(request, "feed", FEED_CALLS_PER_MINUTE, FEED_WINDOW_S)
    state = get_state(request)
    try:
        person_id = await state.auth.feed_person(token)
    except Unauthenticated:
        raise HTTPException(status_code=404, detail="not found") from None
    people = await state.household.read(
        "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": person_id}
    )
    if not people:
        raise HTTPException(status_code=404, detail="not found")
    data = await export_calendar(
        state.household,
        person_id,
        feed_name=people[0]["name"],
        tz=state.onboarding.household_zone(),
        viewer_id=person_id,
        keys=state.onboarding.keys,
    )
    return Response(
        content=data, media_type="text/calendar", headers={"Cache-Control": "private, max-age=300"}
    )


def _google(request: Request):
    google = get_state(request).google
    if not google.configured:
        raise HTTPException(status_code=404, detail="google not configured")
    return google


@router.get("/google/connect")
async def google_connect(request: Request):
    return {"auth_url": await _google(request).connect(request.state.member.person_id)}


@public_router.get("/google/callback")
async def google_callback(request: Request, code: str = "", state: str = ""):
    google = _google(request)
    result = "error"
    try:
        if code and state:
            await google.callback(code, state)
            result = "connected"
    except Exception:  # noqa: BLE001 - never disclose OAuth errors to callers
        log.warning("Google connection failed")
    frontend = get_state(request).settings.frontend_url.rstrip("/")
    return RedirectResponse(f"{frontend}/app?google={result}", status_code=302)


@router.get("/google/status")
async def google_status(request: Request):
    google = get_state(request).google
    return {
        "configured": google.configured,
        "connected": await google.connected(request.state.member.person_id),
    }


@router.delete("/google/connection", status_code=204)
async def google_disconnect(request: Request):
    await _google(request).disconnect(request.state.member.person_id)
    return Response(status_code=204)


class VisibilityBody(BaseModel):
    visibility: Literal["shared", "busy_only"]


@router.patch("/me/commitments/{commitment_id}")
async def visibility(commitment_id: str, body: VisibilityBody, request: Request):
    state = get_state(request)
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail="a run is already in progress")
        try:
            await set_visibility(
                state.household,
                state.onboarding.keys,
                state.embedder,
                request.state.member.person_id,
                commitment_id,
                body.visibility,
            )
        except UnknownCommitment:
            raise HTTPException(status_code=404, detail="unknown commitment") from None
        except NotOwner:
            raise HTTPException(status_code=403, detail="person scope denied") from None
    return {"id": commitment_id, "visibility": body.visibility}


@router.post("/household/people/{person_id}/revoke-tokens")
async def revoke_member_tokens(person_id: str, request: Request):
    state = get_state(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    known = await state.household.read(
        "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": person_id}
    )
    if not known:
        raise HTTPException(status_code=404, detail="unknown person")
    return {"revoked": await state.auth.revoke_tokens(person_id)}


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
    """Reset through the registry; disk directories and keys are retained."""
    await state.onboarding.registry.reset()
    await state.household.write("MATCH (n) DETACH DELETE n")
    state.onboarding._timezone = None
    if empty:
        await apply_schema(state.household, HOUSEHOLD_CONSTRAINTS)
        await state.auth.revoke_all()
        print(
            "wegotchu setup link: "
            + await state.onboarding.issue_setup_link(state.settings.public_app_url)
        )
    else:
        seed = load_seed(seed_dir)
        await build_household(
            state.household, seed, seed_dir, state.embedder, keys=state.onboarding.keys
        )
        for person in seed.household.people:
            if person.has_agent:
                await state.onboarding.registry.open(person.id, build=seed.private[person.id])
    await state.household.flush()
    await state.onboarding.registry.flush_all()
    state.runs.clear()
    state.pending = type(state.pending)()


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
    async with _plan_decision_lock(request):
        return await _import_ics(request)


async def _import_ics(request: Request):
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
        records = await asyncio.to_thread(
            expand_calendar, data, person_id, state.onboarding.household_day(), days=7
        )
    except Exception as exc:  # noqa: BLE001 - calendar libraries expose varied parse exceptions.
        raise HTTPException(status_code=422, detail=f"invalid calendar: {exc}") from None
    if len(records) > MAX_IMPORT_OCCURRENCES:
        raise HTTPException(
            status_code=422,
            detail=f"calendar expands to more than {MAX_IMPORT_OCCURRENCES} events in the window",
        )
    existing = await state.household.read(
        "MATCH (c:Commitment) WHERE c.id IN $ids RETURN c.id AS id, c.owner_id AS owner_id, c.visibility AS visibility",
        {"ids": [record.id for record in records]},
    )
    if any(row["owner_id"] != person_id for row in existing):
        raise HTTPException(status_code=422, detail="calendar ids belong to another person")
    locations = await state.household.read(
        "MATCH (l:Location) RETURN l.id AS id, l.name AS name, l.owner_id AS owner_id"
    )
    locations = [
        loc for loc in locations if loc["owner_id"] is None or loc["owner_id"] == person_id
    ]
    location_ids = {}
    for loc in locations:
        location_ids[str(loc["id"]).casefold()] = loc["id"]
    # A shared placeholder may remain for another member after conversion.
    # Prefer the confirmed place for subsequent imports of the same name.
    for loc in sorted(locations, key=lambda place: place["id"].startswith("import-")):
        location_ids.setdefault(str(loc["name"]).casefold(), loc["id"])
    own_work = await state.onboarding.work_place(person_id)
    if own_work:
        location_ids["work"] = own_work
        location_ids["office"] = own_work
        for loc in locations:
            if loc["id"] == own_work:
                location_ids[loc["name"].casefold()] = own_work
    unknown_locations: list[str] = []
    previous = {row["id"]: row for row in existing}
    shown_titles = [
        "Busy" if previous.get(record.id, {}).get("visibility") == "busy_only" else record.title
        for record in records
    ]
    vectors = state.embedder.embed(shown_titles) if records else []
    rows = []
    for record, vector in zip(records, vectors, strict=True):
        row = asdict(record)
        row["title_sealed"] = None
        if previous.get(record.id, {}).get("visibility") == "busy_only":
            row["title"], row["title_sealed"] = conceal(
                state.onboarding.keys, person_id, record.title
            )
            row["visibility"] = "busy_only"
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
                        "SET c.uid=row.uid, c.title=row.title, c.title_sealed=row.title_sealed, c.start=datetime(row.start), "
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
        "c.end AS end, c.owner_id AS owner_id, c.kind AS kind, c.version AS version, "
        "c.visibility AS visibility, c.title_sealed AS title_sealed"
    )
    for row in commitments:
        row["title"] = reveal(
            get_state(request).onboarding.keys, row["owner_id"], row, request.state.member.person_id
        )
        row.pop("title_sealed", None)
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
    llm = get_llm(state.settings, _call_log(state))
    try:
        proposals = await propose(state.household, llm, person_id)
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    finally:
        await _persist_budget(state)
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


async def _notification_plans(household, run_id=None):
    rows = await household.read(
        "MATCH (person:Person) WITH collect({id: person.id, dependent: person.is_dependent}) AS people "
        "MATCH (r:Run {mode: 'graph'})-[:PROPOSED]->(p:Plan) "
        "WHERE ($run IS NULL OR r.id = $run) "
        "WITH r, p, people ORDER BY r.started_at DESC, p.id LIMIT 100 "
        "OPTIONAL MATCH (p)-[:HAS_CHANGE]->(change:Change) "
        "OPTIONAL MATCH (commitment:Commitment {id: change.commitment_id}) "
        "OPTIONAL MATCH (commitment)-[:REQUIRES]->(required:Person) "
        "WITH r, p, people, collect(DISTINCT {id: change.id, original: change.from_value, "
        "change: change.to_value, owner: commitment.owner_id, required: required.id}) AS changes "
        "OPTIONAL MATCH (p)-[:APPROVED_BY]->(approval:Approval) "
        "WITH r, p, people, changes, collect(DISTINCT approval.person_id) AS approvals "
        "OPTIONAL MATCH (p)-[rejection:REJECTED_FOR]->(:Person) "
        "RETURN r.id AS run_id, r.started_at AS started_at, p.id AS plan_id, "
        "p.valid AS valid, p.applied AS applied, p.applied_at AS applied_at, "
        "p.applied_at >= datetime($cutoff) AS recent, "
        "p.rejected_for AS rejected_for, people, changes, approvals, "
        "count(rejection) AS rejection_count ORDER BY r.started_at DESC, p.id",
        {"run": run_id, "cutoff": (datetime.now(UTC) - timedelta(days=7)).isoformat()},
    )
    for row in rows:
        row["rejected"] = bool(row["rejected_for"] or row["rejection_count"])
    return rows


def affected_from_rows(row):
    """Apply the plan membership rule to the inbox's single graph result."""
    candidates = set()
    for item in row["changes"]:
        if item["id"] is None:
            continue
        original = json.loads(item["original"] or "{}")
        change = json.loads(item["change"] or "{}")
        candidates.update(
            person
            for person in (
                original.get("owner_id"),
                change.get("to_person_id"),
                item["owner"],
                item["required"],
            )
            if person
        )
    return sorted(
        p["id"] for p in row["people"] if p["id"] in candidates and p["dependent"] is False
    )


@router.get("/me/inbox")
async def inbox(request: Request):
    state = get_state(request)
    person = request.state.member.person_id
    items = []
    for row in await _notification_plans(state.household):
        approved = person in row["approvals"]
        # All affected members have approved before apply; those records preserve the
        # membership even when the apply changes a REQUIRES relationship.
        affected = approved if row["applied"] else person in affected_from_rows(row)
        if not affected:
            continue
        if row["applied"]:
            applied_at = row["applied_at"]
            if not row["recent"]:
                continue
            items.append(
                {
                    "kind": "plan_applied",
                    "run_id": row["run_id"],
                    "plan_id": row["plan_id"],
                    "applied_at": str(_iso(applied_at)),
                }
            )
        elif row["valid"] and not row["rejected"] and not approved:
            items.append(
                {
                    "kind": "approval_requested",
                    "run_id": row["run_id"],
                    "plan_id": row["plan_id"],
                    "created_at": _iso(row["started_at"]),
                }
            )
        if len(items) == 20:
            break
    running = next((r.run_id for r in state.runs.values() if not r.finished), None)
    return {"items": items, "running_run_id": running}


@router.get("/me/events")
async def member_events(request: Request):
    state = get_state(request)
    person = request.state.member.person_id

    async def events():
        async with state.notifier.subscribe(person) as subscription:
            async for event in subscription:
                yield {"data": json.dumps(event)}

    return EventSourceResponse(
        events(), ping=15, ping_message_factory=lambda: ServerSentEvent(comment="keepalive")
    )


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
        log_ = _call_log(state)
        ctx = RunContext(
            household=state.household,
            private={},
            embedder=state.embedder,
            llm=llm_factory(log_),
            settings=state.settings,
            log=log_,
        )
        result = await run_baseline(ctx, text, day=state.onboarding.household_day())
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


def _thread_metadata(record, text, reporter_id, mode):
    record.text = text
    record.reporter_id = reporter_id
    record.started_at = datetime.now(UTC)
    record.status = "running"
    record.mode = mode


async def _finish_thread_run(state, record, status):
    record.status = status
    if getattr(record, "mode", "graph") == "baseline":
        return
    rows = await state.household.read(
        "MATCH (r:Run {id: $id}) RETURN r.id AS id", {"id": record.run_id}
    )
    params = {
        "id": record.run_id,
        "status": status,
        "started": record.started_at.isoformat(),
        "person": record.reporter_id,
        "text": record.text,
        "disruption": "thread-" + record.run_id,
        "provider": state.settings.llm_provider,
        "model": state.settings.effective_model,
    }
    if not rows:
        await state.household.write(
            "CREATE (r:Run {id: $id, mode: 'graph', started_at: datetime($started), "
            "status: $status, llm_provider: $provider, llm_model: $model}) "
            "CREATE (d:Disruption {id: $disruption, text: $text, reported_by: $person, "
            "created_at: datetime($started)}) CREATE (r)-[:TRIGGERED_BY]->(d)",
            params,
        )
    else:
        await state.household.write(
            "MATCH (r:Run {id: $id}) SET r.status = $status, r.started_at = datetime($started)",
            {"id": record.run_id, "status": status, "started": params["started"]},
        )
    try:
        state.notifier.publish(
            None, {"kind": "run_updated", "run_id": record.run_id, "plan_id": None}
        )
    except Exception:
        log.exception("run update notification failed")


async def _execute(
    state: AppState,
    record: RunRecord,
    text: str,
    mode: str,
    llm_factory,
    reported_by: str | None = None,
    overrules: dict[str, set[str]] | None = None,
    retry_of: str | None = None,
) -> None:
    reporter_token = reporter_context.set(reported_by)
    retry_token = retry_context.set(retry_of)
    status = "ok"
    try:
        baseline_task = None
        if mode in ("baseline", "both"):
            baseline_task = asyncio.create_task(_run_baseline(state, record, text, llm_factory))
        if mode in ("graph", "both"):
            try:
                log_ = _call_log(state)
                ctx = RunContext(
                    household=state.household,
                    private=state.private,
                    embedder=state.embedder,
                    llm=llm_factory(log_),
                    settings=state.settings,
                    log=log_,
                    emit=_translator(record),
                    overrules=overrules or {},
                )
                await run_graph(
                    ctx, text, run_id=record.run_id, day=state.onboarding.household_day()
                )
                try:
                    for plan in await _notification_plans(state.household, record.run_id):
                        if plan["valid"] and not plan["rejected"] and not plan["applied"]:
                            state.notifier.publish(
                                await affected_people(state.household, plan["plan_id"]),
                                {
                                    "kind": "approval_requested",
                                    "run_id": record.run_id,
                                    "plan_id": plan["plan_id"],
                                },
                            )
                except Exception:
                    log.exception("approval notification failed")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reported as an SSE error event
                status = "error"
                await record.publish("error", {"message": _error_text(exc)})
        baseline = await baseline_task if baseline_task else {"status": "skipped"}
        await _finish_thread_run(state, record, "done" if status == "ok" else "error")
        await record.publish(
            "done", {"run_id": record.run_id, "status": status, "baseline": baseline}, finish=True
        )
    except asyncio.CancelledError:
        record.finished = True
        raise
    except Exception as exc:
        log.exception("run failed")
        try:
            await _finish_thread_run(state, record, "error")
        except Exception:
            log.exception("persisting failed run status failed")
        await record.publish("error", {"message": _error_text(exc)})
        await record.publish("done", {"run_id": record.run_id, "status": "error"}, finish=True)
    finally:
        await _persist_budget(state)
        reporter_context.reset(reporter_token)
        retry_context.reset(retry_token)


@router.post("/runs", status_code=202)
async def start_run(body: RunBody, request: Request):
    state = get_state(request)
    settings = state.settings
    _require_budget(state)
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
    _thread_metadata(record, body.text, request.state.member.person_id, body.mode)
    state.runs[record.run_id] = record
    try:
        state.notifier.publish(
            None, {"kind": "run_started", "run_id": record.run_id, "plan_id": None}
        )
    except Exception:
        log.exception("run notification failed")
    task = asyncio.create_task(
        _execute(state, record, body.text, body.mode, llm_factory, request.state.member.person_id)
    )
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return {"run_id": record.run_id}


@router.post("/chat")
async def chat(body: ChatBody, request: Request):
    state = get_state(request)
    person = request.state.member.person_id
    state.limiter.hit("chat", person, limit=CHAT_CALLS_PER_MINUTE, window_s=CHAT_WINDOW_S)
    try:
        llm = get_llm(state.settings, _call_log(state))
    except (MissingApiKey, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        kind = await sort_message(body.text, llm)
        if kind == "change":
            result = await start_run(RunBody(text=body.text), request)
            return {"kind": "change", **result}
        if kind == "question":
            answer = await answer_question(
                body.text,
                request.state.member,
                state.household,
                llm,
                state.embedder,
                day=state.onboarding.household_day(),
            )
            return _safe({"kind": "answer", **answer.model_dump()})
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    finally:
        await _persist_budget(state)
    message = await post_message(state.household, person, body.text)
    try:
        state.notifier.publish(None, {"kind": "message_posted", "run_id": None, "plan_id": None})
    except Exception:
        log.exception("message notification failed")
    return {"kind": "message", "message": message}


@router.get("/thread")
async def family_thread(request: Request, before: datetime | None = None, limit: int = 30):
    if not 1 <= limit <= 50 or before is not None and before.tzinfo is None:
        raise HTTPException(
            status_code=422, detail="use a timezone-aware cursor and a limit from 1 to 50"
        )
    state = get_state(request)
    return await timeline(state.household, state.runs, before=before, limit=limit)


@router.get("/plans/{plan_id}/card")
async def card(plan_id: str, request: Request):
    state = get_state(request)
    return await plan_card(
        state.household,
        plan_id,
        request.state.member.person_id,
        zone=state.onboarding.household_zone(),
    )


@router.post("/runs/{run_id}/overrule", status_code=202)
async def overrule(run_id: str, body: OverruleBody, request: Request):
    state = get_state(request)
    _require_budget(state)
    try:
        target = await load_target(
            state.household, run_id, body.message_id, request.state.member.person_id
        )
        if _running(state):
            raise OverruleError(409, "a run is already in progress")
        applied = await state.household.read(
            "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan {applied: true}) RETURN p.id AS id LIMIT 1",
            {"id": run_id},
        )
        if applied or _running(state):
            raise OverruleError(409, "run is in progress or already applied")
        settings = state.settings

        def llm_factory(log_):
            return get_llm(settings, log_)

        try:
            llm_factory(CallLog(0))
        except (MissingApiKey, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        # Reserve before the transaction yields, so another start/overrule cannot race it.
        record = RunRecord(run_id=uuid4().hex)
        _thread_metadata(record, target.text, target.reported_by, "graph")
        state.runs[record.run_id] = record
        try:
            async with _plan_decision_lock(request):
                await record_overrule(state.household, target)
        except BaseException:
            record.finished = True
            raise
    except OverruleError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    try:
        state.notifier.publish(
            None, {"kind": "run_started", "run_id": record.run_id, "plan_id": None}
        )
    except Exception:
        log.exception("run notification failed")
    task = asyncio.create_task(
        _execute(
            state,
            record,
            target.text,
            "graph",
            llm_factory,
            target.reported_by,
            {target.person_id: {target.commitment_id}},
            run_id,
        )
    )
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
        "OPTIONAL MATCH (m)-[:ABOUT]->(c:Commitment) "
        "RETURN m.id AS id, m.ts AS ts, m.from_agent AS from_agent, m.to_agent AS to_agent, "
        "m.kind AS kind, m.public_text AS public_text, c.id AS commitment_id ORDER BY m.ts",
        {"id": run_id},
    )
    messages = [m for m in messages if m["id"] not in skip]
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
    async with _plan_decision_lock(request):
        bookmark = await apply_plan(state.household, plan_id, private=state.private)
    try:
        rows = await state.household.read(
            "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $id}) RETURN r.id AS id", {"id": plan_id}
        )
        approvals = await state.household.read(
            "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) RETURN a.person_id AS person",
            {"id": plan_id},
        )
        state.notifier.publish(
            [a["person"] for a in approvals],
            {"kind": "plan_applied", "run_id": rows[0]["id"], "plan_id": plan_id},
        )
        state.notifier.publish(
            None, {"kind": "run_updated", "run_id": rows[0]["id"], "plan_id": None}
        )
    except Exception:
        log.exception("apply notification failed")
    # Google runs after the transaction and cannot affect a successful apply.
    if state.google.configured:

        async def sync_affected():
            try:
                members = await state.household.read(
                    "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) "
                    "RETURN a.person_id AS person_id",
                    {"id": plan_id},
                )
                for member in members:
                    await state.google.sync_person(member["person_id"])
            except Exception:  # noqa: BLE001 - optional Google failures never fail apply
                log.warning("Google sync scheduling failed; household plan remains applied")

        task = asyncio.create_task(sync_affected())
        state.tasks.add(task)
        task.add_done_callback(state.tasks.discard)
    return {"plan_id": plan_id, "bookmark": bookmark}


# ---- ledger, export, query -------------------------------------------------------------


@router.get("/ledger")
async def ledger(request: Request):
    state = get_state(request)
    household = state.household
    day = state.onboarding.household_day()
    people = await household.read(
        "MATCH (p:Person) WHERE coalesce(p.is_dependent, false) = false "
        "RETURN p.id AS id, p.name AS name ORDER BY p.id"
    )
    result = []
    for person in people:
        load = await ledger_load(household, person["id"], day)
        covered, total = await cover_counts(household, person["id"], day)
        result.append(
            {
                "person_id": person["id"],
                "name": person["name"],
                "load": load,
                "covered": covered,
                "total": total,
                "overloaded": covered >= OVERLOAD_MIN_COVERS,
            }
        )
    history = await household.read(
        "MATCH (a:Person)-[c:COVERED_FOR]->(b:Person) "
        "OPTIONAL MATCH (:Run {id: c.run_id})-[:TRIGGERED_BY]->(d:Disruption) "
        "RETURN toString(c.date) AS date, a.id AS by_id, a.name AS by, b.id AS for_id, "
        "b.name AS for, d.text AS reason ORDER BY date DESC, by_id, for_id LIMIT $limit",
        {"limit": LEDGER_HISTORY_ROWS},
    )
    return {
        "day": day.isoformat(),
        "window_days": OVERLOAD_WINDOW_DAYS,
        "half_life_days": LEDGER_HALF_LIFE_DAYS,
        "people": result,
        "history": history,
    }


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
    data = await export_calendar(
        household,
        person_id,
        tz=get_state(request).onboarding.household_zone(),
        viewer_id=member.person_id,
        keys=get_state(request).onboarding.keys,
    )
    return Response(
        content=data,
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="{person_id}.ics"'},
    )


@router.post("/query")
async def query(body: QueryBody, request: Request):
    state = get_state(request)
    household = state.household
    state.limiter.hit(
        "query",
        request.state.member.person_id,
        limit=QUERY_CALLS_PER_MINUTE,
        window_s=QUERY_WINDOW_S,
    )
    started = time.perf_counter()
    try:
        answer = await household.read_with(
            body.cypher,
            answer_reader(QUERY_ROW_CAP),
            max_limit=QUERY_MAX_LIMIT,
            timeout_ms=QUERY_TIMEOUT_MS,
        )
    except LimitRequired as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ReadOnlyViolation:
        raise HTTPException(status_code=400, detail="only read-only queries are allowed") from None
    except relate.Error as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    result = {
        "columns": answer["columns"],
        "rows": _safe(answer["rows"]),
        "truncated": answer["truncated"],
        "ms": round((time.perf_counter() - started) * 1000),
        "drawable": answer["drawable"],
    }
    if answer["hidden"]:
        result["vectors_hidden"] = True
    return result


@router.get("/query/presets")
async def query_presets(request: Request):
    directory = request.app.state.seed_dir.parent / "queries" / "explore"
    return list_presets(directory)


@router.post("/query/viz-ticket")
async def query_viz_ticket(body: QueryBody, request: Request):
    state = get_state(request)
    state.limiter.hit(
        "viz-ticket",
        request.state.member.person_id,
        limit=QUERY_CALLS_PER_MINUTE,
        window_s=QUERY_WINDOW_S,
    )
    ticket = state.viz_tickets.issue(body.cypher)
    return {"url": f"{state.settings.public_base_url.rstrip('/')}/query/viz/{ticket}"}


@public_router.get("/query/viz/{ticket}")
async def query_viz(ticket: str, request: Request):
    """The drawing of one query, for an iframe on the frontend origin. The ticket is the auth."""
    _client_limit(request, "viz", QUERY_CALLS_PER_MINUTE, QUERY_WINDOW_S)
    state = get_state(request)
    cypher = state.viz_tickets.redeem(ticket)
    if cypher is None:
        raise HTTPException(status_code=404, detail="not found")
    status, page = 200, ""
    try:
        page = await state.household.read_with(cypher, draw, timeout_ms=QUERY_TIMEOUT_MS)
    except ReadOnlyViolation:
        status, page = 400, message_page(WRITE_REFUSED)
    except relate.Error as exc:
        status, page = 400, message_page(str(exc))
    parts = urlsplit(state.settings.frontend_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    return HTMLResponse(
        page,
        status_code=status,
        headers={
            # relate.viz needs scripts and its own storage, so the frame is sandboxed and is
            # served from the backend origin, never the app's (which holds the member token).
            "Content-Security-Policy": f"sandbox allow-scripts allow-same-origin; frame-ancestors {origin}",
            "X-Frame-Options": f"ALLOW-FROM {origin}",
            "Cache-Control": "no-store",
        },
    )
