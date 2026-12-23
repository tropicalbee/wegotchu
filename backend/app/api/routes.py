"""HTTP routes. Handlers talk to the store actors only, never to relate directly."""

import asyncio
import json
import logging
import math
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import uuid4

import openai
import relate
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from ..agents.chat import (
    answer_question,
    chat_route,
    graph_question,
    plan_words,
    sort_message,
    without_name,
)
from ..agents.coordinator import RunContext, run_graph
from ..agents.dayword import DAYS_AHEAD
from ..agents.disruption import (
    TOO_FAR,
    NoMatch,
    TooFar,
    check_hash_match,
    clean_text,
    fix_day,
    has_clock_time,
    has_words,
    is_bare_time,
    match_disruption,
    plan_choices,
    visible_plans,
    which_plan_question,
)
from ..agents.graph_builder import ForeignTarget, confirm, propose
from ..agents.understand import Understood, live, understand
from ..auth.tokens import InvalidInvite, Unauthenticated
from ..config import (
    BUSY_FIX,
    CALENDAR_FETCH_MAX_BYTES,
    CHAT_CALLS_PER_MINUTE,
    CHAT_WINDOW_S,
    DECLINE_REASON_MAX_CHARS,
    FEED_CALLS_PER_MINUTE,
    FEED_WINDOW_S,
    GUEST_RUN_WINDOW_S,
    GUEST_RUNS_PER_HOUR,
    IMPORT_CALLS_PER_HOUR,
    IMPORT_WINDOW_S,
    JOIN_CALLS_PER_WINDOW,
    JOIN_WINDOW_S,
    LEDGER_HALF_LIFE_DAYS,
    LEDGER_HISTORY_ROWS,
    OVERLOAD_WINDOW_DAYS,
    QUERY_CALLS_PER_MINUTE,
    QUERY_MAX_LIMIT,
    QUERY_QUEUE_WAIT_MS,
    QUERY_TIMEOUT_MS,
    QUERY_WINDOW_S,
    RUN_CALLS_PER_HOUR,
    RUN_DEADLINE_S,
    RUN_WINDOW_S,
)
from ..explore import (
    WRITE_REFUSED,
    ExplorerBusy,
    answer_reader,
    draw,
    list_presets,
    message_page,
)
from ..graph.actor import (
    LANE_BACKGROUND,
    LimitRequired,
    ReadOnlyViolation,
    StoreBusy,
    require_limit,
)
from ..graph.household import build_household
from ..graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema
from ..graph.visibility import NotOwner, UnknownCommitment, reveal, set_visibility
from ..ingest.ics import export_calendar
from ..ingest.seed import load_seed
from ..ingest.sources import CALENDAR_TOO_BIG
from ..links import api_base_url, app_base_url, same_origin, startup_app_url
from ..llm.budget import DailyBudgetSpent
from ..llm.client import AILimitReached, CallLog, LLMOutputError, MissingApiKey, get_llm
from ..planning.apply import (
    AlreadyApplied,
    HouseholdChanged,
    NotApproved,
    PlanCancelled,
    PlanClosed,
    PlanNotApplicable,
    PlanNotFound,
    PlanSuperseded,
    affected_people,
    apply_plan,
    cancel_plan,
    close_at_from_rows,
    is_joined,
    is_outdated,
    plan_state,
    record_approval,
    supersede_earlier,
    who_may_decide_for,
)
from ..planning.decline import (
    RerunHooks,
    clean_reason,
    guard_reason,
    handle_decline,
    retry_waiting,
)
from ..planning.models import DisruptionMatch
from ..planning.overrule import OverruleError, load_target, record_overrule
from ..planning.provenance import link_comparison, why_not
from ..planning.provenance import reported_by as reporter_context
from ..planning.provenance import retry_of as retry_context
from ..planning.score import cover_counts, ledger_load, overloaded, owes_break
from ..ratelimit import RateLimited, client_key
from ..sandbox import QuotaSpent, choose_ai
from ..thread import day_time, inbox_text, instant, plan_card, post_message, timeline
from .deps import (
    SANDBOX_PREFIX,
    AppState,
    RunRecord,
    current_member,
    deny_in_sandbox,
    get_state,
    inner_credential,
)
from .sse import stream_response

log = logging.getLogger(__name__)

QUERY_ROW_CAP = QUERY_MAX_LIMIT
SEED_DIR_NAME = "seed"

router = APIRouter(dependencies=[Depends(current_member)])
# Joining and calendar subscriptions work without a member token.
public_router = APIRouter()


class RunBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    mode: Literal["graph", "baseline", "both"] = "both"
    about: str | None = Field(default=None, max_length=300)
    # With ``about``: the sender's answer to "cancelled, or someone else?".
    change: Literal["cancel", "cover"] | None = None


class OverruleBody(BaseModel):
    message_id: str = Field(min_length=1, max_length=128)


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    find_fix: bool = False
    about: str | None = Field(default=None, max_length=300)
    # With ``about``: the sender's answer to "cancelled, or someone else?".
    change: Literal["cancel", "cover"] | None = None
    client_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


class ApprovalBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)
    decision: Literal["approve", "decline"]
    reason: str | None = Field(default=None, max_length=DECLINE_REASON_MAX_CHARS)


class QueryBody(BaseModel):
    cypher: str = Field(min_length=1, max_length=4000)


class BuilderConfirmBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)
    proposal_ids: list[str] = Field(default_factory=list)
    flexibility: dict[str, Literal["fixed", "movable", "droppable"]] = Field(default_factory=dict)


class JoinBody(BaseModel):
    code: str = Field(min_length=1, max_length=200)


class InviteBody(BaseModel):
    person_id: str = Field(min_length=1, max_length=64)


CHANGED = "Something in the calendars changed since this plan was made. Ask wegotchu again."
PLAN_ERRORS = {
    PlanNotFound: (404, "We can’t find that plan any more."),
    HouseholdChanged: (409, CHANGED),
    NotApproved: (409, "Someone still has to say yes."),
    AlreadyApplied: (409, "This plan is already done. The calendars are updated."),
    PlanClosed: (409, "It’s too late to answer this one."),
    PlanSuperseded: (409, "Another plan replaced this one."),
    PlanCancelled: (409, "This plan was cancelled."),
    PlanNotApplicable: (409, "This plan can’t be used."),
}
WHAT_CHANGED = "What changed? Tell us the new time, or say it’s cancelled."
CHAT_SENT_KEPT = 20
AI_SILENT = "The AI isn’t answering right now. Try again in a minute."


async def _in_time(state: AppState, call):
    """An AI call somebody is waiting on: one limit over all of its tries and waits."""
    try:
        return await asyncio.wait_for(call, state.settings.llm_interactive_timeout_s)
    except TimeoutError:
        raise HTTPException(status_code=502, detail=AI_SILENT) from None


async def _too_long(request: Request, exc: RequestValidationError):
    """A too long name or title is answered with a sentence; other errors stay as they are."""
    for error in exc.errors():
        name = str(error["loc"][-1])
        if error["type"] == "string_too_long" and name in ("name", "title", "household_name"):
            word = "title" if name == "title" else "name"
            limit = error["ctx"]["max_length"]
            detail = f"That {word} is too long. Keep it to {limit} characters."
            return JSONResponse(status_code=422, content={"detail": detail})
    return await request_validation_exception_handler(request, exc)


def register_errors(app: FastAPI) -> None:
    def mapper(status: int, detail: str):
        async def handler(_request: Request, _exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": detail})

        return handler

    async def limited(_request: Request, exc: RateLimited):
        seconds = max(1, math.ceil(exc.retry_after_s))
        return JSONResponse(
            status_code=429,
            content={"detail": f"too many requests, try again in {seconds} seconds"},
            headers={"Retry-After": str(seconds)},
        )

    async def busy(_request: Request, exc: Exception):
        if isinstance(exc, ExplorerBusy):
            status, detail = 429, "another query is still running, try again in a moment"
        else:
            status, detail = 503, "the household is busy, try again"
        return JSONResponse(
            status_code=status, content={"detail": detail}, headers={"Retry-After": "1"}
        )

    app.add_exception_handler(RateLimited, limited)
    app.add_exception_handler(ExplorerBusy, busy)
    app.add_exception_handler(StoreBusy, busy)
    for error, (status, detail) in PLAN_ERRORS.items():
        app.add_exception_handler(error, mapper(status, detail))
    app.add_exception_handler(RequestValidationError, _too_long)


def _safe(value):
    return json.loads(json.dumps(value, default=str))


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _zone_iso(value, zone):
    return None if value is None else instant(value).astimezone(zone).isoformat()


def _running(state: AppState) -> bool:
    return any(not record.finished for record in state.runs.values())


def _plan_decision_lock(request: Request) -> asyncio.Lock:
    """Serialize apply and overrule across their read checks and write transaction."""
    return get_state(request).plan_decision_lock


def _rerun_hooks(state: AppState) -> RerunHooks:
    """What the decline module needs to start a re-run: the lock, the guards and the starter."""

    def llm_factory(log_):
        return get_llm(state.settings, log_)

    def ready() -> bool:
        try:
            _require_budget(state)
            llm_factory(CallLog(0))
        except (HTTPException, MissingApiKey, ValueError):
            return False
        return True

    def reserve(text, reporter, retry_of):
        record = RunRecord(run_id=uuid4().hex)
        _thread_metadata(record, text, reporter, "graph")
        record.retry_of = retry_of
        state.runs[record.run_id] = record
        return record

    def release(record):
        record.finished = True

    def start(record, text, reporter, overrules, reasons, excluded, retry_of):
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
                text,
                "graph",
                llm_factory,
                reporter,
                overrules,
                retry_of,
                excluded,
                reasons,
            )
        )
        state.tasks.add(task)
        task.add_done_callback(state.tasks.discard)

    lock = getattr(state, "plan_decision_lock", None) or asyncio.Lock()
    return RerunHooks(
        lock=lock,
        busy=lambda: _running(state),
        ready=ready,
        has_reserved=lambda run_id: any(
            getattr(record, "retry_of", None) == run_id for record in state.runs.values()
        ),
        reserve=reserve,
        release=release,
        start=start,
        agent_people=lambda: set(state.private),
    )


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
    # A demo whose live allowance is gone falls back to the practice model instead (choose_ai).
    if state.budget is None or state.sandbox is not None:
        return
    try:
        state.budget.ensure_available()
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None


def _spend_quota(state: AppState, kind: str) -> None:
    """Charge a demo's run or chat allowance; the main household has none."""
    quota = getattr(state, "quota", None)
    if quota is None:
        return
    try:
        quota.spend_run() if kind == "run" else quota.spend_chat()
    except QuotaSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None


async def _persist_budget(state: AppState) -> None:
    if state.budget is None:
        return
    try:
        await state.budget.persist()
    except Exception:  # saving usage must never fail the operation it follows
        log.exception("saving today's AI usage failed")


def _deny_guest(request: Request, what: str) -> None:
    if request.state.member.guest:
        raise HTTPException(status_code=403, detail=f"guests cannot {what}")


def _guest_run_quota(request: Request) -> None:
    if getattr(request.state.member, "guest", False) and not getattr(
        request.state, "guest_run_charged", False
    ):
        get_state(request).limiter.hit(
            "guest-run",
            request.state.member.person_id,
            limit=GUEST_RUNS_PER_HOUR,
            window_s=GUEST_RUN_WINDOW_S,
        )
        # /chat calls start_run with this same request, so one request spends one hit.
        request.state.guest_run_charged = True


def _run_quota(request: Request) -> None:
    """One shared hourly allowance of runs per member; spent only once a run will start."""
    get_state(request).limiter.hit(
        "run",
        request.state.member.person_id,
        limit=RUN_CALLS_PER_HOUR,
        window_s=RUN_WINDOW_S,
    )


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
        "timezone": get_state(request).onboarding.household_zone().key,
    }


@router.post("/me/calendar-feed", status_code=201)
async def create_calendar_feed(request: Request):
    deny_in_sandbox(request)
    state = get_state(request)
    token = await state.auth.create_feed(request.state.member.person_id)
    url = f"{api_base_url(state.settings, request)}/calendar/{token}.ics"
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
    deny_in_sandbox(request)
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
    frontend = app_base_url(get_state(request).settings, request)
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
            raise HTTPException(status_code=409, detail=BUSY_FIX)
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
    revoked = await state.auth.revoke_tokens(person_id)
    state.notifier.end(person_id)
    return {"revoked": revoked}


@router.post("/auth/logout", status_code=204)
async def auth_logout(request: Request):
    state = get_state(request)
    await state.auth.revoke(request.state.token)
    state.notifier.end(request.state.member.person_id)
    return Response(status_code=204)


@router.post("/household/invites")
async def create_invite(body: InviteBody, request: Request):
    deny_in_sandbox(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    if await get_state(request).auth.has_live_token(body.person_id):
        raise HTTPException(
            status_code=409, detail="already joined; use a device link or the recovery code"
        )
    try:
        code, expires_at = await get_state(request).auth.issue_invite(body.person_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"code": code, "expires_at": expires_at.isoformat()}


async def rebuild(state: AppState, seed_dir, *, empty: bool) -> list[str]:
    """Reset through the registry; disk directories and keys are retained."""
    await state.onboarding.registry.reset()
    await state.auth.remove_all_google_links()
    await state.household.write("MATCH (n) DETACH DELETE n")
    state.onboarding._timezone = None
    if empty:
        await apply_schema(state.household, HOUSEHOLD_CONSTRAINTS)
        await state.auth.revoke_all()
        print(
            "wegotchu setup link: "
            + await state.onboarding.issue_setup_link(startup_app_url(state.settings))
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
    people = {row["id"] for row in await state.household.read("MATCH (p:Person) RETURN p.id AS id")}
    data_dir = state.onboarding.registry.data_dir
    retained = sorted(
        [
            f"private/{path.name}"
            for path in (data_dir / "private").glob("*")
            if path.is_dir() and path.name not in people
        ]
        + [
            f"keys/{path.name}"
            for path in (data_dir / "keys").glob("*.key")
            if path.is_file() and path.stem not in people
        ]
    )
    log.warning("%d retained paths; remove these by hand if that family is gone", len(retained))
    return retained


@router.post("/household/reset")
async def reset(request: Request, empty: int = 0):
    deny_in_sandbox(request)
    state = get_state(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    if not state.settings.allow_reset:
        raise HTTPException(status_code=403, detail="reset is disabled; set ALLOW_RESET=true")
    if _running(state):
        raise HTTPException(status_code=409, detail=BUSY_FIX)
    try:
        retained = await rebuild(state, request.app.state.seed_dir, empty=bool(empty))
    except Exception as err:  # noqa: BLE001 - the catch-all would log the engine message
        log.error("reset failed (%s)", type(err).__name__)
        raise HTTPException(status_code=500, detail="internal error") from None
    return {"status": "reset", "empty": bool(empty), "retained": retained}


@router.post("/household/import-ics")
async def import_ics(request: Request):
    state = get_state(request)
    async with request.form(max_files=1, max_fields=4) as form:
        person_id, file = form.get("person_id"), form.get("file")
        if not isinstance(person_id, str) or not hasattr(file, "read"):
            raise HTTPException(status_code=422, detail="person_id and calendar file are required")
        _require_self(request, person_id)
        state.limiter.hit(
            "import", person_id, limit=IMPORT_CALLS_PER_HOUR, window_s=IMPORT_WINDOW_S
        )
        data = await file.read(CALENDAR_FETCH_MAX_BYTES + 1)
    if len(data) > CALENDAR_FETCH_MAX_BYTES:
        raise HTTPException(status_code=413, detail=CALENDAR_TOO_BIG)
    return await state.sources.ingest(person_id, data, replace=False, keep_copy=True)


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
    locations = await household.read(
        "MATCH (l:Location) WHERE l.name <> '' RETURN l.id AS id, l.name AS name"
    )
    placed = {loc["id"] for loc in locations}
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
            if kind == "AT" and row["target"] not in placed:
                continue
            if kind == "TRAVEL" and not {row["source"], row["target"]} <= placed:
                continue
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
    return {"person_id": person_id, "proposals": state.pending.for_person(person_id)}


@router.get("/builder/pending")
async def builder_pending(request: Request):
    person_id = request.state.member.person_id
    return {person_id: get_state(request).pending.for_person(person_id)}


@router.post("/builder/confirm")
async def builder_confirm(body: BuilderConfirmBody, request: Request):
    state = get_state(request)
    _require_self(request, body.person_id)
    try:
        proposals = (
            state.pending.selected(body.person_id, body.proposal_ids) if body.proposal_ids else []
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown proposal id") from None
    try:
        result = await confirm(
            state.household,
            state.private.get(body.person_id),
            proposals,
            body.person_id,
            flexibility=body.flexibility,
        )
    except ForeignTarget:
        raise HTTPException(status_code=403, detail="person scope denied") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if body.proposal_ids:
        state.pending.pop(body.person_id, body.proposal_ids)
    return result


# ---- runs ------------------------------------------------------------------------------


async def _notification_plans(household, run_id=None):
    rows = await household.read(
        "MATCH (person:Person) WITH collect({id: person.id, name: person.name, "
        "dependent: person.is_dependent}) AS people "
        "MATCH (r:Run {mode: 'graph'})-[:PROPOSED]->(p:Plan) "
        "WHERE ($run IS NULL OR r.id = $run) "
        "WITH r, p, people ORDER BY r.started_at DESC, p.id LIMIT 100 "
        "OPTIONAL MATCH (p)-[:HAS_CHANGE]->(change:Change) "
        "OPTIONAL MATCH (commitment:Commitment {id: change.commitment_id}) "
        "OPTIONAL MATCH (removed:RemovedCommitment {id: change.commitment_id}) "
        "OPTIONAL MATCH (commitment)-[:REQUIRES]->(required:Person) "
        "WITH r, p, people, collect(DISTINCT {id: change.id, original: change.from_value, "
        "change: change.to_value, owner: commitment.owner_id, required: required.id, "
        "version: change.version, live: commitment.version, "
        "kind: change.kind, title: coalesce(commitment.title, removed.title), "
        "start: coalesce(commitment.start, removed.start), "
        "owner_id: coalesce(commitment.owner_id, removed.owner_id)}) AS changes "
        "OPTIONAL MATCH (r)-[:TRIGGERED_BY]->(disruption:Disruption) "
        "OPTIONAL MATCH (disruption)-[affects:AFFECTS]->(hit) "
        "OPTIONAL MATCH (trigger:Commitment {id: hit.id}) "
        "WITH r, p, people, changes, collect(DISTINCT trigger.start) AS trigger_starts, "
        "collect(DISTINCT CASE WHEN affects IS NOT NULL "
        "THEN {version: affects.version, live: trigger.version} END) AS triggers, "
        "collect(DISTINCT disruption.reported_by) AS reporters "
        "OPTIONAL MATCH (p)-[:APPROVED_BY]->(approval:Approval) "
        "WITH r, p, people, changes, trigger_starts, triggers, reporters, "
        "collect(DISTINCT approval.person_id) AS approvals, "
        "collect(DISTINCT CASE WHEN approval.decision = 'decline' THEN approval.person_id END) "
        "AS declines, "
        "collect(DISTINCT CASE WHEN approval.decision = 'decline' "
        "THEN {person_id: approval.person_id, ts: approval.ts} END) AS decline_times "
        "OPTIONAL MATCH (p)-[rejection:REJECTED_FOR]->() "
        "RETURN r.id AS run_id, r.started_at AS started_at, p.id AS plan_id, "
        "p.valid AS valid, p.applied AS applied, p.applied_at AS applied_at, "
        "p.cancelled_at IS NOT NULL AS cancelled, p.superseded_by AS superseded_by, "
        "p.applied_at >= datetime($cutoff) AS recent, "
        "p.rejected_for AS rejected_for, p.last_resort AS last_resort, people, changes, trigger_starts, triggers, reporters, "
        "approvals, p.cancelled_by AS cancelled_by, p.cancelled_at AS cancelled_at, "
        "declines, decline_times, "
        "count(rejection) AS rejection_count ORDER BY r.started_at DESC, p.id",
        {"run": run_id, "cutoff": (datetime.now(UTC) - timedelta(days=7)).isoformat()},
    )
    for row in rows:
        row["rejected"] = bool(row["rejected_for"] or row["rejection_count"])
    return rows


def _log_unreadable(plan_id: str, err: Exception) -> None:
    # Id and class name only: the stored text may quote private data.
    log.error("plan %s has an unreadable stored change (%s)", plan_id, type(err).__name__)


@contextmanager
def _reading_plan(plan_id: str):
    """A stored change that is not JSON fails its own plan with a 409, not a 500."""
    try:
        yield
    except json.JSONDecodeError as err:
        _log_unreadable(plan_id, err)
        raise HTTPException(status_code=409, detail="this plan cannot be read") from None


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


def row_plan_state(row, now, zone) -> tuple[str, datetime]:
    """The plan's state and close time from one `_notification_plans` row."""
    originals = [json.loads(c["original"] or "{}") for c in row["changes"] if c["id"] is not None]
    trigger_day = (
        datetime.fromisoformat(str(row["trigger_starts"][0])).date()
        if row["trigger_starts"] and not any(o.get("start") for o in originals)
        else None
    )
    close_at = close_at_from_rows(originals, row["started_at"], zone, trigger_day)
    state = plan_state(
        applied=bool(row["applied"]),
        superseded=bool(row["superseded_by"]),
        cancelled=bool(row["cancelled"]),
        closed=now >= close_at,
        rejected=not row["valid"] or bool(row["rejected"]),
        declined=bool(row["declines"]),
    )
    return state, close_at


def row_outdated(row) -> bool:
    """``is_outdated`` from one `_notification_plans` row, for a plan that has not ended."""
    pairs = [(c["version"], c["live"]) for c in row["changes"] if c["id"] is not None]
    return is_outdated(pairs + [(t["version"], t["live"]) for t in row["triggers"] if t])


def _last_resort_person(row) -> dict | None:
    """Who a last resort leans on, from one `_notification_plans` row."""
    if not row["last_resort"]:
        return None
    names = {p["id"]: p["name"] for p in row["people"]}
    for change in sorted(
        (c for c in row["changes"] if c["id"] is not None and c["kind"] == "reassign"),
        key=lambda c: c["id"],
    ):
        person = json.loads(change["change"] or "{}").get("to_person_id")
        if person in names:
            return {"person_id": person, "name": names[person]}
    return None


def _event_title(row) -> str | None:
    """The stored title of what the plan was about: the reassigned one first; a private one is null."""
    changes = sorted((c for c in row["changes"] if c["id"] is not None), key=lambda c: c["id"])
    changes.sort(key=lambda c: c["kind"] != "reassign")
    title = changes[0]["title"] if changes else None
    return None if title == "Busy" else title


def _cancel_item(row, person, now, zone):
    """The inbox line for a cancelled plan, for the people it concerned, until it closes."""
    if not row["cancelled"] or row["applied"] or not row["valid"] or row["rejected"]:
        return None
    if person not in set(affected_from_rows(row)) | set(row["reporters"]):
        return None
    state, close_at = row_plan_state(row, now, zone)
    if state != "cancelled" or now >= close_at:
        return None
    return {
        "kind": "plan_cancelled",
        "run_id": row["run_id"],
        "plan_id": row["plan_id"],
        "person_id": row["cancelled_by"],
        "event": _event_title(row),
        "cancelled_at": _zone_iso(row["cancelled_at"], zone),
    }


def _decline_item(row, person, now, zone):
    """The inbox line for a declined plan, for the people it concerns, until it closes."""
    people = {p["id"]: p for p in row["people"]}
    told = set(affected_from_rows(row)) | {r for r in row["reporters"] if r in people}
    declined = sorted(d for d in row["declines"] if d)
    if person not in told or not declined or not row["valid"] or row["applied"]:
        return None
    state = row_plan_state(row, now, zone)[0]
    if (
        state not in ("declined", "rejected")
        or row_outdated(row)
        or (state == "rejected" and row["rejected_for"] != "declined")
    ):
        return None
    return {
        "kind": "plan_declined",
        "run_id": row["run_id"],
        "plan_id": row["plan_id"],
        "person_id": declined[0],
        "declined_at": next(
            (
                _zone_iso(d["ts"], zone)
                for d in row["decline_times"]
                if d["person_id"] == declined[0]
            ),
            None,
        ),
    }


@router.get("/me/inbox")
async def inbox(request: Request):
    state = get_state(request)
    person = request.state.member.person_id
    now = state.onboarding.household_now()
    zone = state.onboarding.household_zone()
    items = []

    def words(row, *, taker=False):
        text = inbox_text(row, person, zone, now)
        shown = {k: v for k, v in text.items() if taker or not k.startswith("taker_")}
        return {
            **shown,
            "last_resort": bool(row["last_resort"]),
            "last_resort_person": _last_resort_person(row),
        }

    for row in await _notification_plans(state.household):
        try:
            if len(items) >= 20:
                break
            if ended := _decline_item(row, person, now, zone) or _cancel_item(
                row, person, now, zone
            ):
                items.append({**ended, **words(row)})
                continue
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
                        "applied_at": _zone_iso(applied_at, zone),
                        **words(row, taker=True),
                    }
                )
            elif (
                not approved
                and (plan := row_plan_state(row, now, zone))[0] == "open"
                and not row_outdated(row)
            ):
                items.append(
                    {
                        "kind": "approval_requested",
                        "run_id": row["run_id"],
                        "plan_id": row["plan_id"],
                        "created_at": _iso(row["started_at"]),
                        "closes_at": plan[1].astimezone(zone).isoformat(),
                        "closes_text": day_time(plan[1].astimezone(zone), now),
                        **words(row),
                    }
                )
        except (ValueError, TypeError, KeyError, AttributeError) as err:
            _log_unreadable(row["plan_id"], err)
    running = next((r.run_id for r in state.runs.values() if not r.finished), None)
    return {"items": items, "running_run_id": running}


@router.get("/me/events")
async def member_events(request: Request):
    state = get_state(request)
    person = request.state.member.person_id
    if state.notifier.open_streams(person) >= state.notifier.max_per_member:
        raise HTTPException(
            status_code=429,
            detail="too many open streams for this member",
            headers={"Retry-After": "5"},
        )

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


def _provider_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    reason = f"status {status}" if status else type(exc).__name__
    return f"The AI provider didn't answer ({reason}). Check LLM_PROVIDER, LLM_MODEL and the key in .env."


def _error_text(exc: Exception) -> str:
    if isinstance(exc, DailyBudgetSpent | AILimitReached):
        return str(exc)
    return "The run failed. An admin can check the server log."


async def _run_baseline(
    state: AppState,
    record: RunRecord,
    text: str,
    llm_factory,
    about: str | None,
    day: date,
    understood: DisruptionMatch | None = None,
) -> dict:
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
            about=about,
            understood=understood,
        )
        result = await run_baseline(ctx, text, day=day)
        plan = result.plans[0] if result.plans else None
        record.baseline_run_id = result.run_id
        return {
            "status": "ok",
            "run_id": result.run_id,
            "valid": plan.sandbox.valid if plan else None,
            "violations": [v.model_dump() for v in plan.sandbox.violations] if plan else [],
        }
    except Exception as exc:  # noqa: BLE001 - baseline must never fail the graph run
        log.warning("baseline run failed: %s", exc)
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
        "note": getattr(record, "note", None),
    }
    if not rows:
        await state.household.transaction(
            [
                (
                    (
                        "CREATE (r:Run {id: $id, mode: 'graph', started_at: datetime($started), "
                        "status: $status, note: $note, llm_provider: $provider, llm_model: $model}) "
                        "CREATE (d:Disruption {id: $disruption, text: $text, reported_by: $person, "
                        "created_at: datetime($started)}) CREATE (r)-[:TRIGGERED_BY]->(d)"
                    ),
                    params,
                ),
                ("MATCH (p:PendingRun {id: $id}) DELETE p", {"id": record.run_id}),
            ]
        )
    else:
        await state.household.write(
            "MATCH (r:Run {id: $id}) "
            "SET r.status = $status, r.note = $note, r.started_at = datetime($started)",
            {
                "id": record.run_id,
                "status": status,
                "note": params["note"],
                "started": params["started"],
            },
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
    excluded: dict[str, set[str]] | None = None,
    overrule_reasons: dict[str, str] | None = None,
    ai: str | None = None,
    about: str | None = None,
    day: date | None = None,
    understood: DisruptionMatch | None = None,
) -> None:
    reporter_token = reporter_context.set(reported_by)
    retry_token = retry_context.set(retry_of)
    baseline_tasks: list[asyncio.Task] = []

    async def body() -> None:
        # Everything a run does, so one deadline bounds all of it.
        status = "ok"
        baseline_task = None
        picked, run_day, read = about, day, understood
        today = state.onboarding.household_day()
        if picked is None and retry_of is not None:  # a re-run is about the same plan
            rows = await state.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c:Commitment) "
                "RETURN c.id AS id, c.start AS start",
                {"id": retry_of},
            )
            settled = await state.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[a:AFFECTS]->() "
                "RETURN a.kind AS kind",
                {"id": retry_of},
            )
            if rows and 0 <= (instant(rows[0]["start"]).date() - today).days <= DAYS_AHEAD:
                picked, run_day = rows[0]["id"], instant(rows[0]["start"]).date()
                kind = {"drop": "cancel", "cover": "cover"}.get(settled[0]["kind"])
                if read is None and kind and live(llm_factory(CallLog(0))):
                    read = (
                        await _understand(
                            state, text, picked, llm_factory, reported_by, change=kind
                        )
                    ).match
        if run_day is None:
            run_day = await fix_day(state.household, text, today=today, reporter=reported_by)
        if ai is not None:
            await record.publish("start", {"run_id": record.run_id, "ai": ai})
        if mode in ("baseline", "both"):
            baseline_task = asyncio.create_task(
                _run_baseline(state, record, text, llm_factory, picked, run_day, read)
            )
            baseline_tasks.append(baseline_task)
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
                    overrule_reasons=overrule_reasons or {},
                    excluded=excluded or {},
                    about=picked,
                    understood=read,
                )
                await run_graph(
                    ctx,
                    text,
                    run_id=record.run_id,
                    day=run_day,
                    status="running",
                )
                try:
                    await supersede_earlier(
                        state.household, record.run_id, state.onboarding.household_now()
                    )
                except Exception:
                    log.exception("closing earlier plans failed")
                try:
                    now = state.onboarding.household_now()
                    zone = state.onboarding.household_zone()
                    for plan in await _notification_plans(state.household, record.run_id):
                        if row_plan_state(plan, now, zone)[0] == "open":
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
            except Exception as exc:
                status = "error"
                if isinstance(exc, AILimitReached):
                    record.note = str(exc)  # the thread says why
                log.exception("graph run failed")
                await record.publish("error", {"message": _error_text(exc)})
        baseline = await baseline_task if baseline_task else {"status": "skipped"}
        await _finish_thread_run(state, record, "done" if status == "ok" else "error")
        if baseline.get("status") == "ok" and mode != "baseline":
            try:
                await link_comparison(state.household, record.run_id, baseline["run_id"])
            except Exception:
                log.exception("comparison link failed")
        await record.publish(
            "done", {"run_id": record.run_id, "status": status, "baseline": baseline}, finish=True
        )

    async def say(event: str, data: dict, **kwargs) -> None:
        try:
            await record.publish(event, data, **kwargs)
        except Exception:
            log.exception("run event publish failed")

    try:
        try:
            await asyncio.wait_for(body(), RUN_DEADLINE_S)
        except TimeoutError:
            log.error("run %s hit the %s second deadline", record.run_id, RUN_DEADLINE_S)
            for task in baseline_tasks:
                task.cancel()
            await asyncio.gather(*baseline_tasks, return_exceptions=True)
            try:
                await _finish_thread_run(state, record, "error")
            except Exception:
                log.exception("persisting timed out run status failed")
            await say("error", {"message": "the run took too long and was stopped"})
            await say("done", {"run_id": record.run_id, "status": "error"}, finish=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("run failed")
            try:
                await _finish_thread_run(state, record, "error")
            except Exception:
                log.exception("persisting failed run status failed")
            await say("error", {"message": _error_text(exc)})
            await say("done", {"run_id": record.run_id, "status": "error"}, finish=True)
    finally:
        # Whatever happened above, this run must stop counting as running.
        record.finished = True
        await _persist_budget(state)
        reporter_context.reset(reporter_token)
        retry_context.reset(retry_token)
    # A decline that had to wait for this run gets its re-run now (not on shutdown).
    if getattr(state, "plan_decision_lock", None) is not None:
        try:
            await retry_waiting(state, _rerun_hooks(state))
        except Exception:
            log.exception("starting a waiting re-run failed")


async def _require_plan(state: AppState, about: str) -> date:
    """The day of a picked plan, which must be one of the next seven."""
    plans = await visible_plans(
        state.household, state.onboarding.household_day(), days=DAYS_AHEAD + 1
    )
    for plan in plans:
        if plan["id"] == about:
            return instant(plan["start"]).date()
    raise HTTPException(status_code=422, detail=PLAN_ERRORS[PlanNotFound][1])


async def _understand(
    state: AppState, text: str, about: str | None, llm_factory, reporter: str | None, change=None
) -> Understood:
    """The one reading of a message by a live model, with the usual error replies."""
    try:
        return await _in_time(
            state,
            understand(
                state.household,
                state.embedder,
                llm_factory(_call_log(state)),
                text,
                today=state.onboarding.household_day(),
                reporter=reporter,
                about=about,
                change=change,
                now=state.onboarding.household_now(),
            ),
        )
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    except AILimitReached as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (openai.APIError, LLMOutputError) as exc:
        raise HTTPException(status_code=502, detail=_provider_error(exc)) from None
    finally:
        await _persist_budget(state)


async def _require_change(state: AppState, text: str, about: str, llm_factory, day: date) -> None:
    """For a picked plan, ask before starting a run that could not read what changed."""
    try:
        await _in_time(
            state,
            match_disruption(
                state.household,
                state.embedder,
                llm_factory(_call_log(state)),
                text,
                day=day,
                about=about,
            ),
        )
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    except openai.APIError as exc:
        raise HTTPException(status_code=502, detail=_provider_error(exc)) from None
    except AILimitReached as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (ValueError, LLMOutputError):
        raise HTTPException(status_code=422, detail=WHAT_CHANGED) from None
    finally:
        await _persist_budget(state)


@router.post("/runs", status_code=202)
async def start_run(body: RunBody, request: Request):
    return await _start_run(body, request)


async def _start_run(body: RunBody, request: Request, understood: Understood | None = None):
    """Start a run; ``understood`` is the reading ``/chat`` already made."""
    state = get_state(request)
    _require_budget(state)
    _guest_run_quota(request)
    if _running(state):
        raise HTTPException(status_code=409, detail=BUSY_FIX)
    run_settings, ai = choose_ai(state)

    def llm_factory(log_):
        return get_llm(run_settings, log_)

    try:
        llm_factory(CallLog(0))
    except MissingApiKey as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    today, now = state.onboarding.household_day(), state.onboarding.household_now()
    reporter = request.state.member.person_id
    # A live model reads the message itself; a bare time still just asks which plan.
    if body.change is not None and body.about is None:
        raise HTTPException(status_code=422, detail=WHAT_CHANGED)
    reads = body.change is not None or (
        live(llm_factory(CallLog(0))) and not (body.about is None and is_bare_time(body.text))
    )
    match = None
    if reads:
        if body.about is not None:
            await _require_plan(state, body.about)
        if understood is None:
            understood = await _understand(
                state, body.text, body.about, llm_factory, reporter, body.change
            )
        if understood.match is None:
            detail = understood.detail or await which_plan_question(
                state.household, reporter, day=today, text=body.text, now=now
            )
            raise HTTPException(status_code=422, detail=detail)
        match, day = understood.match, understood.match.day
    elif body.about is not None:
        day = await _require_plan(state, body.about)
    else:
        try:
            day = await fix_day(state.household, body.text, today=today, reporter=reporter)
        except TooFar:
            raise HTTPException(status_code=422, detail=TOO_FAR) from None
    if reads:
        pass
    elif not has_words(body.text) and not (body.about and has_clock_time(body.text)):
        if has_clock_time(body.text) and request.state.member.person_id:
            raise HTTPException(
                status_code=422,
                detail=await which_plan_question(
                    state.household,
                    request.state.member.person_id,
                    day=day,
                    text=body.text,
                    now=now,
                ),
            )
        raise HTTPException(
            status_code=422,
            detail="describe the change in words, for example: Sarah's meeting runs till 18:30",
        )
    if reads:
        pass
    elif body.about is not None:
        await _require_change(state, body.text, body.about, llm_factory, day)
    else:
        try:
            await check_hash_match(
                state.household,
                state.embedder,
                body.text,
                day=day,
                reporter=reporter,
                now=now,
            )
        except NoMatch as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    _run_quota(request)
    _spend_quota(state, "run")
    record = RunRecord(run_id=uuid4().hex)
    _thread_metadata(record, body.text, request.state.member.person_id, body.mode)
    state.runs[record.run_id] = record
    if body.mode != "baseline":
        # Kept until the run is written, so a restart cannot lose the message.
        try:
            await state.household.write(
                "CREATE (:PendingRun {id: $id, text: $text, person_id: $person, "
                "ts: datetime($ts)})",
                {
                    "id": record.run_id,
                    "text": body.text,
                    "person": reporter,
                    "ts": record.started_at.isoformat(),
                },
            )
        except BaseException:
            record.finished = True
            raise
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
            body.text,
            body.mode,
            llm_factory,
            request.state.member.person_id,
            ai=ai,
            about=body.about,
            day=day,
            understood=match,
        )
    )
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    started = {"run_id": record.run_id} if ai is None else {"run_id": record.run_id, "ai": ai}
    if understood is not None and understood.more:
        started["more"] = True
    return started


@router.post("/chat")
async def chat(body: ChatBody, request: Request):
    if body.client_id is None:
        return await _chat(body, request)
    # shortcut: kept in memory, so a restart forgets them; store them if that ever matters.
    sent = get_state(request).chat_sent.setdefault(request.state.member.person_id, {})
    if (first := sent.get(body.client_id)) is not None:
        return await asyncio.shield(first)
    first = sent[body.client_id] = asyncio.get_running_loop().create_future()
    while len(sent) > CHAT_SENT_KEPT:
        sent.pop(next(iter(sent)))
    try:
        reply = await _chat(body, request)
    except BaseException as exc:
        sent.pop(body.client_id, None)  # nothing was answered, so a retry tries again
        if isinstance(exc, Exception):
            first.set_exception(exc)
            first.exception()  # read it, so no warning when nobody else was waiting
        else:
            first.cancel()
        raise
    first.set_result(reply)
    return reply


async def _chat(body: ChatBody, request: Request):
    state = get_state(request)
    person = request.state.member.person_id
    state.limiter.hit("chat", person, limit=CHAT_CALLS_PER_MINUTE, window_s=CHAT_WINDOW_S)
    day = state.onboarding.household_day()
    now = state.onboarding.household_now()
    if body.change is not None and body.about is None:
        raise HTTPException(status_code=422, detail=WHAT_CHANGED)
    if body.about is not None:
        await _require_plan(state, body.about)
    if body.find_fix or body.about:  # the sender tapped the offer: nothing to route or sort
        route = "change"
    else:
        route = chat_route(body.text, await plan_words(state.household, day))
    text = without_name(body.text) if route == "called" else body.text
    if route != "change":
        if is_bare_time(text):
            route = "change"  # start_run asks which plan
        elif not has_words(text) and not any(ch.isalpha() for ch in clean_text(text)):
            raise HTTPException(
                status_code=422,
                detail="describe the change in words, for example: Sarah's meeting runs till 18:30",
            )

    async def answer(llm):
        call = answer_question(
            text, request.state.member, state.household, llm, state.embedder, day=day, now=now
        )
        return await (call if llm is None else _in_time(state, call))

    reply = None
    try:
        if route == "answer" or route == "called" and graph_question(text):
            reply = await answer(None)  # these shapes never reach the AI
        elif route in ("called", "change"):
            # Only now does the message cost anything: guest, demo and daily AI allowances.
            _guest_run_quota(request)
            _spend_quota(state, "chat")
            kind, understood = "change", None
            chat_settings, _ai = choose_ai(state)
            try:
                llm = get_llm(chat_settings, _call_log(state))
            except (MissingApiKey, ValueError) as exc:
                if route == "called":
                    raise HTTPException(status_code=400, detail=str(exc)) from None
                llm = None  # a fix that cannot start says why itself
            # A find-a-fix while one runs is refused below without spending a call.
            reads = body.change is not None or (
                live(llm) and not is_bare_time(text) and not (route == "change" and _running(state))
            )
            if reads:
                if body.about is not None:
                    await _require_plan(state, body.about)
                understood = await _understand(
                    state, text, body.about, lambda _log: llm, person, body.change
                )
                if route == "called" and understood.kind in ("question", "other"):
                    kind = understood.kind
                elif understood.match is None:
                    return {
                        "kind": "answer",
                        "text": understood.detail or "Which plan changed?",
                        "cypher": None,
                        "rows": [],
                        **({"choices": understood.choices} if understood.choices else {}),
                    }
            elif route == "called":
                kind = await _in_time(state, sort_message(text, llm))
            if kind == "change":
                try:
                    result = await _start_run(
                        RunBody(text=text, about=body.about, change=body.change),
                        request,
                        understood,
                    )
                except HTTPException as exc:
                    if exc.status_code != 422 or not (has_words(text) or has_clock_time(text)):
                        raise
                    answered = {"kind": "answer", "text": exc.detail, "cypher": None, "rows": []}
                    if exc.detail.startswith("Which plan changed"):
                        answered["choices"] = await plan_choices(
                            state.household,
                            person,
                            day=await fix_day(state.household, text, today=day, reporter=person),
                            text=text,
                            now=now,
                        )
                    return answered
                return {"kind": "change", **result}
            if kind == "question":
                reply = await answer(llm)
    except DailyBudgetSpent as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    except AILimitReached as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (openai.APIError, LLMOutputError) as exc:
        # A retired model, a bad key or an outage: say so plainly instead of a bare 500.
        raise HTTPException(status_code=502, detail=_provider_error(exc)) from None
    finally:
        await _persist_budget(state)
    # Asked of wegotchu stays private; a question it cannot answer otherwise is for the family.
    if reply and (reply.found or route == "called"):
        return _safe({"kind": "answer", **reply.model_dump()})
    message = await post_message(state.household, person, body.text)
    try:
        state.notifier.publish(None, {"kind": "message_posted", "run_id": None, "plan_id": None})
    except Exception:
        log.exception("message notification failed")
    posted = {"kind": "message", "message": message}
    # Called by name and not understood is offered too: never silence after @wegotchu.
    return {**posted, "offer": True} if route in ("offer", "called") else posted


@router.get("/thread")
async def family_thread(request: Request, before: datetime | None = None, limit: int = 30):
    if not 1 <= limit <= 50 or before is not None and before.tzinfo is None:
        raise HTTPException(
            status_code=422, detail="use a timezone-aware cursor and a limit from 1 to 50"
        )
    state = get_state(request)
    return await timeline(
        state.household,
        state.runs,
        before=before,
        limit=limit,
        now=state.onboarding.household_now(),
        practice=state.settings.needs_provider_key,
    )


@router.get("/plans/{plan_id}/card")
async def card(plan_id: str, request: Request):
    state = get_state(request)
    with _reading_plan(plan_id):
        return await plan_card(
            state.household,
            plan_id,
            request.state.member.person_id,
            zone=state.onboarding.household_zone(),
            now=state.onboarding.household_now(),
            signed_in=await state.auth.signed_in_ids(),
            busy=_running(state),
        )


@router.post("/runs/{run_id}/overrule", status_code=202)
async def overrule(run_id: str, body: OverruleBody, request: Request):
    state = get_state(request)
    _require_budget(state)
    _guest_run_quota(request)
    try:
        target = await load_target(
            state.household, run_id, body.message_id, request.state.member.person_id
        )
        if _running(state):
            raise OverruleError(409, BUSY_FIX)
        applied = await state.household.read(
            "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan {applied: true}) RETURN p.id AS id LIMIT 1",
            {"id": run_id},
        )
        if applied or _running(state):
            raise OverruleError(409, PLAN_ERRORS[AlreadyApplied][1] if applied else BUSY_FIX)
        run_settings, ai = choose_ai(state)

        def llm_factory(log_):
            return get_llm(run_settings, log_)

        try:
            llm_factory(CallLog(0))
        except (MissingApiKey, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        _run_quota(request)
        _spend_quota(state, "run")
        # Reserve before the transaction yields, so another start/overrule cannot race it.
        record = RunRecord(run_id=uuid4().hex)
        _thread_metadata(record, target.text, target.reported_by, "graph")
        # For the thread only: has_reserved reads retry_of, and a failed overrule must not hold it.
        record.overrule_of = run_id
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
            ai=ai,
        )
    )
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return {"run_id": record.run_id} if ai is None else {"run_id": record.run_id, "ai": ai}


@router.get("/runs/{run_id}/stream")
async def run_stream(run_id: str, request: Request):
    state = get_state(request)
    record = state.runs.get(run_id)
    if record is None:
        rows = await state.household.read(
            "MATCH (r:Run {id: $id}) RETURN r.status AS status", {"id": run_id}
        )
        if not rows:
            raise HTTPException(status_code=404, detail="unknown run")
        record = RunRecord(run_id=run_id)
        await record.publish(
            "done", {"run_id": run_id, "status": rows[0]["status"] or "done"}, finish=True
        )
    return stream_response(record)


async def _plan_rows(household, run_id: str) -> list[dict]:
    plans = await household.read(
        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan) "
        "RETURN p.id AS plan_id, p.score AS score, p.valid AS valid, "
        "p.score_breakdown_json AS breakdown, p.applied AS applied, "
        "p.last_resort AS last_resort",
        {"run": run_id},
    )
    rows = []
    for plan in plans:
        try:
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
                "MATCH (:Plan {id: $id})-[r:REJECTED_FOR]->(p) "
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
                    "last_resort": bool(plan["last_resort"]),
                    "rejected_person": rejected[0]["person_id"] if rejected else None,
                    "approvals": approvals,
                    "affected_people": await affected_people(household, pid),
                }
            )
        except (ValueError, TypeError, KeyError, AttributeError) as err:
            _log_unreadable(plan["plan_id"], err)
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
        "r.llm_model AS model, r.started_at AS started_at, r.status AS status",
        {"id": run_id},
    )
    record = state.runs.get(run_id)
    if not runs:
        if record is None:
            raise HTTPException(status_code=404, detail="unknown run")
        return {
            "run_id": run_id,
            "status": "running" if not record.finished else "no result",
            "baseline_run_id": None,
        }
    comparison = await household.read(
        "MATCH (:Run {id: $id})-[:COMPARED_WITH]->(baseline:Run) RETURN baseline.id AS id",
        {"id": run_id},
    )
    disruption = await household.read(
        "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption)-[a:AFFECTS]->(c) "
        "WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN d.text AS text, a.kind AS kind, a.new_start AS new_start, a.new_end AS new_end, "
        "c.id AS commitment_id, c.title AS title, c:RemovedCommitment AS removed",
        {"id": run_id},
    )
    breaks = await household.read(
        "MATCH (:Run {id: $id})-[b:BROKE]->(c) "
        "WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN c.id AS commitment_id, c.title AS title, b.hop AS hop, b.reason AS reason, "
        "c:RemovedCommitment AS removed "
        "ORDER BY b.hop, c.id",
        {"id": run_id},
    )
    called = await household.read(
        "MATCH (:Run {id: $id})-[:CALLED]->(m:Message) RETURN m.id AS id", {"id": run_id}
    )
    skip = {row["id"] for row in called}
    messages = await household.read(
        "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message) "
        "OPTIONAL MATCH (m)-[:ABOUT]->(c) WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN m.id AS id, m.ts AS ts, m.from_agent AS from_agent, m.to_agent AS to_agent, "
        "m.kind AS kind, m.public_text AS public_text, c.id AS commitment_id ORDER BY m.ts",
        {"id": run_id},
    )
    messages = [m for m in messages if m["id"] not in skip]
    run = runs[0]
    return _safe(
        {
            "run_id": run_id,
            "status": run["status"] or "done"
            if record is None
            else (
                ("error" if getattr(record, "status", None) == "error" else "done")
                if record.finished
                else "running"
            ),
            "mode": run["mode"],
            "provider": run["provider"],
            "model": run["model"],
            "started_at": run["started_at"],
            "baseline_run_id": comparison[0]["id"] if comparison else None,
            "disruption": disruption[0] if disruption else None,
            "breaks": breaks,
            "messages": messages,
            "plans": await _plan_rows(household, run_id),
        }
    )


@router.get("/runs/{run_id}/why/{person_id}")
async def run_why(run_id: str, person_id: str, request: Request):
    state = get_state(request)
    household = state.household
    runs = await household.read("MATCH (r:Run {id: $id}) RETURN r.id AS id", {"id": run_id})
    if not runs:
        raise HTTPException(status_code=404, detail="unknown run")
    answer = await why_not(household, run_id, person_id, now=state.onboarding.household_now())
    return _safe(answer.model_dump())


# ---- plans -----------------------------------------------------------------------------


@router.post("/plans/{plan_id}/approve")
async def approve(plan_id: str, body: ApprovalBody, request: Request):
    state = get_state(request)
    household = state.household
    caller = request.state.member.person_id
    signed_in = await state.auth.signed_in_ids()
    # Someone who has joined decides for themselves, whatever the plan.
    if body.person_id != caller and await is_joined(household, signed_in, body.person_id):
        raise HTTPException(status_code=403, detail="person scope denied")
    with _reading_plan(plan_id):
        affected = await affected_people(household, plan_id)
    if body.person_id not in affected:
        raise HTTPException(status_code=422, detail="person is not affected by this plan")
    decided_by = None
    if body.person_id != caller:
        # For the rest, ADR-023 names who may decide.
        if caller not in await who_may_decide_for(household, signed_in, body.person_id):
            raise HTTPException(status_code=403, detail="person scope denied")
        decided_by = caller
    reason, left_out = None, False
    if body.reason is not None:
        if body.decision != "decline":
            raise HTTPException(status_code=422, detail="a reason is only for a decline")
        try:
            reason = clean_reason(body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        # What the decider's own notes say never leaves their store through this box.
        written = reason
        reason = await guard_reason(state.private.get(body.person_id), reason)
        # Told only to the notes' owner: anyone else could use it to probe them.
        left_out = bool(written) and reason is None and decided_by is None
    previous = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: $person}) "
        "RETURN a.decision AS decision",
        {"id": plan_id, "person": body.person_id},
    )
    async with _plan_decision_lock(request):
        await record_approval(
            household,
            plan_id,
            body.person_id,
            body.decision,
            now=state.onboarding.household_now(),
            decided_by=decided_by,
        )
    if body.decision == "approve":
        # A decline sends its own; without this, other devices keep showing the request.
        try:
            rows = await household.read(
                "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $id}) RETURN r.id AS id", {"id": plan_id}
            )
            state.notifier.publish(
                affected, {"kind": "run_updated", "run_id": rows[0]["id"], "plan_id": plan_id}
            )
        except Exception:
            log.exception("approval notification failed")
    if body.decision == "decline":
        try:
            await handle_decline(
                state,
                plan_id,
                body.person_id,
                reason,
                hooks=_rerun_hooks(state),
                fresh=not any(row["decision"] == "decline" for row in previous),
            )
        except json.JSONDecodeError as err:
            # The decline is saved; an unreadable sibling plan only stops the follow-up.
            _log_unreadable(plan_id, err)
    reply = {"plan_id": plan_id, "person_id": body.person_id, "decision": body.decision}
    return {**reply, "reason_left_out": True} if left_out else reply


@router.post("/plans/{plan_id}/cancel")
async def cancel(plan_id: str, request: Request):
    state = get_state(request)
    with _reading_plan(plan_id):
        affected = await affected_people(state.household, plan_id)
    if not request.state.member.admin and request.state.member.person_id not in affected:
        raise HTTPException(status_code=403, detail="person scope denied")
    async with _plan_decision_lock(request):
        run_id, changed = await cancel_plan(
            state.household, plan_id, request.state.member.person_id
        )
    if changed:
        try:
            state.notifier.publish(
                affected, {"kind": "run_updated", "run_id": run_id, "plan_id": plan_id}
            )
        except Exception:
            log.exception("cancel notification failed")
    return {"plan_id": plan_id, "status": "cancelled"}


@router.post("/plans/{plan_id}/apply")
async def apply(plan_id: str, request: Request):
    state = get_state(request)
    with _reading_plan(plan_id):
        affected = await affected_people(state.household, plan_id)
    if not request.state.member.admin and request.state.member.person_id not in affected:
        raise HTTPException(status_code=403, detail="person scope denied")
    async with _plan_decision_lock(request):
        bookmark = await apply_plan(
            state.household,
            plan_id,
            private=state.private,
            now=state.onboarding.household_now(),
        )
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


LEDGER_ROWS = (
    "MATCH (a)-[c:COVERED_FOR]->(b) {where}"
    "OPTIONAL MATCH (:Run {{id: c.run_id}})-[:TRIGGERED_BY]->(d:Disruption) "
    "RETURN toString(c.date) AS date, a.id AS by_id, a.name AS by, b.id AS for_id, "
    "b.name AS for, d.text AS reason ORDER BY date DESC, by_id, for_id LIMIT $limit"
)


@router.get("/ledger")
async def ledger(request: Request):
    state = get_state(request)
    household = state.household
    day = state.onboarding.household_day()
    people = await household.read(
        "MATCH (p:Person) WHERE coalesce(p.is_dependent, false) = false "
        "RETURN p.id AS id, p.name AS name ORDER BY p.id"
    )
    cutoff = state.onboarding.household_now() - timedelta(days=OVERLOAD_WINDOW_DAYS)
    declines = await household.read(
        "MATCH (p:Plan)-[:APPROVED_BY]->(a:Approval {decision: 'decline'}) "
        "WHERE a.ts >= datetime($cutoff) RETURN a.person_id AS person_id, count(DISTINCT p) AS n",
        {"cutoff": cutoff.astimezone(UTC).isoformat()},
    )
    declined = {row["person_id"]: row["n"] for row in declines}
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
                "overloaded": overloaded(covered, await owes_break(household, person["id"])),
                "declined": declined.get(person["id"], 0),
            }
        )
    history = await household.read(LEDGER_ROWS.format(where=""), {"limit": LEDGER_HISTORY_ROWS})
    mine = await household.read(
        LEDGER_ROWS.format(where="WHERE a.id = $me OR b.id = $me "),
        {"me": request.state.member.person_id, "limit": 3},
    )
    return {
        "day": day.isoformat(),
        "window_days": OVERLOAD_WINDOW_DAYS,
        "half_life_days": LEDGER_HALF_LIFE_DAYS,
        "people": result,
        "history": history,
        "mine": mine,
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
    person = request.state.member.person_id
    # One budget for /query and /query/viz-ticket, so the two cannot double the allowance.
    state.limiter.hit("explorer", person, limit=QUERY_CALLS_PER_MINUTE, window_s=QUERY_WINDOW_S)
    started = time.perf_counter()
    try:
        async with state.explorer.slot(person):
            answer = await household.read_with(
                body.cypher,
                answer_reader(QUERY_ROW_CAP),
                max_limit=QUERY_MAX_LIMIT,
                timeout_ms=QUERY_TIMEOUT_MS,
                lane=LANE_BACKGROUND,
                queue_wait_ms=QUERY_QUEUE_WAIT_MS,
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
        "explorer",
        request.state.member.person_id,
        limit=QUERY_CALLS_PER_MINUTE,
        window_s=QUERY_WINDOW_S,
    )
    try:
        # A ticket always stands for a bounded query; the read-only check runs at redeem.
        require_limit(body.cypher, QUERY_MAX_LIMIT)
    except LimitRequired as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    ticket = state.viz_tickets.issue(body.cypher)
    if state.sandbox is not None:
        ticket = f"{SANDBOX_PREFIX}{state.sandbox}_{ticket}"
    return {"url": f"{api_base_url(state.settings, request)}/query/viz/{ticket}"}


_STORAGE_SHIM = (
    "<script>/*wg-storage-shim*/(function(){try{window.localStorage;return}catch(e){}"
    "function S(){var d={};return{getItem:function(k){return k in d?d[k]:null},"
    "setItem:function(k,v){d[k]=String(v)},removeItem:function(k){delete d[k]},"
    "clear:function(){d={}},key:function(i){return Object.keys(d)[i]||null},"
    "get length(){return Object.keys(d).length}}}"
    "['localStorage','sessionStorage'].forEach(function(n){"
    "Object.defineProperty(window,n,{value:S(),configurable:true})})})()</script>"
)


@public_router.get("/query/viz/{ticket}")
async def query_viz(ticket: str, request: Request):
    """The drawing of one query, for an iframe on the frontend origin. The ticket is the auth."""
    _client_limit(request, "viz", QUERY_CALLS_PER_MINUTE, QUERY_WINDOW_S)
    state = get_state(request)
    cypher = state.viz_tickets.redeem(inner_credential(ticket) if state.sandbox else ticket)
    if cypher is None:
        raise HTTPException(status_code=404, detail="not found")
    status, page = 200, ""
    try:
        async with state.explorer.slot(None):
            page = await state.household.read_with(
                cypher,
                draw,
                timeout_ms=QUERY_TIMEOUT_MS,
                lane=LANE_BACKGROUND,
                queue_wait_ms=QUERY_QUEUE_WAIT_MS,
            )
    except ReadOnlyViolation:
        status, page = 400, message_page(WRITE_REFUSED)
    except relate.Error as exc:
        status, page = 400, message_page(str(exc))
    app_base = app_base_url(state.settings, request)
    parts = urlsplit(app_base)
    origin = f"{parts.scheme}://{parts.netloc}"
    # relate.viz needs scripts and its own storage, so the frame is sandboxed. When the app is
    # served here, allow-same-origin would let the page read the member token (whatever the
    # proxy or settings say about origins), so the frame gets an opaque origin instead. Only a
    # split deploy, where the app is elsewhere, keeps it.
    sandbox = "sandbox allow-scripts"
    served = getattr(request.app.state, "spa_dir", None) is not None
    if not served and not same_origin(app_base, api_base_url(state.settings, request)):
        sandbox += " allow-same-origin"
    else:
        # An opaque origin makes window.localStorage throw, and the viz bundle reads it unguarded.
        page = page.replace("<head>", "<head>" + _STORAGE_SHIM, 1)
    return HTMLResponse(
        page,
        status_code=status,
        headers={
            "Content-Security-Policy": f"{sandbox}; frame-ancestors {origin}",
            "X-Frame-Options": f"ALLOW-FROM {origin}",
            "Cache-Control": "no-store",
        },
    )
