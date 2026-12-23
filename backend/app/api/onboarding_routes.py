"""Thin authenticated routes onto household onboarding."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..auth.tokens import InvalidRecovery, UnknownDevice
from ..config import (
    BUSY_FIX,
    DEVICE_LINK_CALLS_PER_WINDOW,
    DEVICE_LINK_WINDOW_S,
    GUEST_CALLS_PER_WINDOW,
    GUEST_WINDOW_S,
    PROVIDER_KEY_NOTICE,
    RECOVER_CALLS_PER_WINDOW,
    RECOVER_WINDOW_S,
    SETUP_CALLS_PER_WINDOW,
    SETUP_WINDOW_S,
    STATUS_CALLS_PER_WINDOW,
    STATUS_WINDOW_S,
)
from ..onboarding import OnboardingError
from ..push import BadSubscription
from ..ratelimit import client_key
from ..sandbox import SandboxError
from .deps import current_member, deny_in_sandbox, get_state, main_state

public_router = APIRouter()
DEMO_CALENDAR = "demo-upload.ics"
router = APIRouter(dependencies=[Depends(current_member)])


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class YouBody(Body):
    name: str = Field(min_length=1, max_length=40)
    role: str = Field(default="", max_length=40)
    can_drive: bool = False
    has_work: bool = True


class SetupBody(Body):
    setup_code: str = Field(min_length=1, max_length=200)
    household_name: str = Field(min_length=1, max_length=60)
    timezone: str
    you: YouBody

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone") from None
        return value


class PersonBody(Body):
    name: str = Field(min_length=1, max_length=40)
    role: str = Field(default="", max_length=40)
    can_drive: bool = False
    is_dependent: bool = False
    has_agent: bool = True
    has_work: bool | None = None
    cares_for: list[str] = Field(default_factory=list, max_length=30)
    cared_for_by: list[str] = Field(default_factory=list, max_length=30)


class PersonPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    role: str | None = Field(default=None, max_length=40)
    can_drive: bool | None = None
    # Admin only. A person id names who decides for this person when they have not joined;
    # the empty string removes the proxy.
    proxy_id: str | None = Field(default=None, max_length=64)
    # Admin only: make an adult with their own phone an admin, or stop.
    admin: bool | None = None


class PushKeys(Body):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=64)


class PushBody(Body):
    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushKeys


class PushEndpoint(Body):
    endpoint: str = Field(min_length=1, max_length=2048)


class PlaceBody(Body):
    name: str = Field(min_length=1, max_length=60)
    owner_id: str | None = None


class PlacePatch(Body):
    name: str = Field(min_length=1, max_length=60)


class TravelBody(Body):
    from_id: str
    to_id: str
    minutes: int = Field(ge=1, le=600)


class ImportedTravelBody(Body):
    to_id: str
    minutes: int = Field(ge=1, le=600)


class ImportedPlaceBody(Body):
    name: str = Field(min_length=1, max_length=60)
    travel: list[ImportedTravelBody] = Field(min_length=1, max_length=200)


class NoteBody(Body):
    kind: Literal["preference", "limit"]
    text: str = Field(min_length=1, max_length=280)


class GuestBody(Body):
    name: str = Field(min_length=1, max_length=40)


class RecoverBody(Body):
    # No length rule here: a malformed code must get the same 401 as a wrong one.
    recovery_code: str


def register_errors(app: FastAPI):
    @app.exception_handler(SandboxError)
    async def sandbox_error(_request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.exception_handler(OnboardingError)
    async def error(_request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})


@public_router.get("/setup/status")
async def status(request: Request):
    state = get_state(request)
    result = await state.onboarding.status()
    body = {key: value for key, value in result.items() if key != "household_name"}
    if state.settings.needs_provider_key:
        body["provider_key_notice"] = PROVIDER_KEY_NOTICE
    return body


@public_router.post("/setup")
async def setup(body: SetupBody, request: Request):
    state = get_state(request)
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit("setup", key, limit=SETUP_CALLS_PER_WINDOW, window_s=SETUP_WINDOW_S)
    member, token = await state.onboarding.setup(
        body.setup_code, body.household_name, body.timezone, body.you.model_dump()
    )
    return {
        "token": token,
        "person_id": member.person_id,
        "admin": member.admin,
        "recovery_code": await state.auth.issue_recovery_code(member.person_id),
    }


@public_router.get("/auth/status")
async def auth_status(request: Request):
    state = get_state(request)
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit("status", key, limit=STATUS_CALLS_PER_WINDOW, window_s=STATUS_WINDOW_S)
    return {"household_ready": (await state.onboarding.status())["state"] == "ready"}


@public_router.post("/auth/recover")
async def recover(body: RecoverBody, request: Request):
    state = get_state(request)
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit("recover", key, limit=RECOVER_CALLS_PER_WINDOW, window_s=RECOVER_WINDOW_S)
    try:
        member, token, recovery_code = await state.auth.recover(body.recovery_code)
    except InvalidRecovery as exc:
        raise HTTPException(
            status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from None
    return {
        "token": token,
        "person_id": member.person_id,
        "admin": member.admin,
        "recovery_code": recovery_code,
    }


@router.post("/me/device-link")
async def device_link(request: Request):
    deny_in_sandbox(request)
    state = get_state(request)
    person_id = request.state.member.person_id
    state.limiter.hit(
        "device-link", person_id, limit=DEVICE_LINK_CALLS_PER_WINDOW, window_s=DEVICE_LINK_WINDOW_S
    )
    code, expires_at = await state.auth.create_device_link(person_id)
    return {"code": code, "url": f"/app/join#code={code}", "expires_at": expires_at.isoformat()}


@router.get("/me/devices")
async def devices(request: Request):
    return await get_state(request).auth.list_devices(
        request.state.member.person_id, request.state.token
    )


@router.delete("/me/devices/{device_id}", status_code=204)
async def revoke_device(device_id: str, request: Request):
    state = get_state(request)
    try:
        await state.auth.revoke_device(request.state.member.person_id, device_id)
    except UnknownDevice as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    state.notifier.end(request.state.member.person_id)
    return Response(status_code=204)


def _push(request: Request):
    deny_in_sandbox(request)
    return get_state(request).notifier.push


@router.get("/me/push")
async def push_status(request: Request):
    push = _push(request)
    devices = await push.devices(request.state.member.person_id)
    return {"public_key": push.public_key, "devices": devices}


@router.put("/me/push", status_code=204)
async def push_subscribe(body: PushBody, request: Request):
    push = _push(request)
    token_id = await get_state(request).auth.token_id(request.state.token)
    try:
        await push.subscribe(request.state.member.person_id, token_id, body.model_dump())
    except BadSubscription as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return Response(status_code=204)


@router.delete("/me/push", status_code=204)
async def push_unsubscribe(body: PushEndpoint, request: Request):
    await _push(request).unsubscribe(request.state.member.person_id, body.endpoint)
    return Response(status_code=204)


@router.delete("/household/people/{person_id}", status_code=204)
async def remove_person(person_id: str, request: Request):
    from .routes import _plan_decision_lock, _running

    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    state = get_state(request)
    async with _plan_decision_lock(request):
        await state.onboarding.remove_person(request.state.member, person_id, busy=_running(state))
        state.notifier.end(person_id)
    return Response(status_code=204)


@router.post("/me/recovery-code")
async def rotate_recovery_code(request: Request):
    deny_in_sandbox(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    code = await get_state(request).auth.issue_recovery_code(request.state.member.person_id)
    return {"recovery_code": code}


@router.get("/household/usage")
async def usage(request: Request):
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    return get_state(request).budget.status()


@router.post("/household/people", status_code=201)
async def add_person(body: PersonBody, request: Request):
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    return await get_state(request).onboarding.add_person(body.model_dump())


@router.patch("/household/people/{person_id}")
async def update_person(person_id: str, body: PersonPatch, request: Request):
    from .routes import _plan_decision_lock, _running

    patch = body.model_dump(exclude_unset=True)
    if any(v is None for v in patch.values()):
        raise HTTPException(status_code=422, detail="person properties cannot be null")
    state = get_state(request)
    await state.onboarding.person_for_edit(request.state.member, person_id)
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail=BUSY_FIX)
        return await state.onboarding.update_person(request.state.member, person_id, patch)


@router.post("/household/places", status_code=201)
async def add_place(body: PlaceBody, request: Request):
    from .routes import _deny_guest, _plan_decision_lock, _running

    _deny_guest(request, "edit places")
    state = get_state(request)
    await state.onboarding.check_place_owner(request.state.member, body.owner_id)
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail=BUSY_FIX)
        return await state.onboarding.add_place(request.state.member, body.name, body.owner_id)


@router.post("/household/places/from-import")
async def place_from_import(body: ImportedPlaceBody, request: Request):
    from .routes import _deny_guest, _plan_decision_lock, _running

    _deny_guest(request, "edit places")
    state = get_state(request)
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail=BUSY_FIX)
        return await state.onboarding.place_from_import(
            request.state.member, body.name, [entry.model_dump() for entry in body.travel]
        )


@router.get("/household/places")
async def places(request: Request):
    return await get_state(request).onboarding.places()


@router.get("/household/admin")
async def household_admin(request: Request):
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    return await get_state(request).onboarding.admin_view(request.state.member.person_id)


@router.get("/household/places/suggestions")
async def suggestions(request: Request):
    return await get_state(request).onboarding.place_suggestions()


@router.patch("/household/places/{place_id}")
async def rename(place_id: str, body: PlacePatch, request: Request):
    from .routes import _deny_guest, _plan_decision_lock, _running

    _deny_guest(request, "edit places")
    state = get_state(request)
    await state.onboarding.place_for_edit(request.state.member, place_id)
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail=BUSY_FIX)
        return await state.onboarding.rename_place(request.state.member, place_id, body.name)


@router.put("/household/travel")
async def travel(body: TravelBody, request: Request):
    from .routes import _plan_decision_lock, _running

    state = get_state(request)
    if not request.state.member.admin:
        raise HTTPException(status_code=403, detail="admin required")
    async with _plan_decision_lock(request):
        if _running(state):
            raise HTTPException(status_code=409, detail=BUSY_FIX)
        return await state.onboarding.set_travel(body.from_id, body.to_id, body.minutes)


@router.post("/me/notes", status_code=201)
async def add_note(body: NoteBody, request: Request):
    return await get_state(request).onboarding.add_note(request.state.member, body.kind, body.text)


@router.get("/me/notes")
async def notes(request: Request):
    return await get_state(request).onboarding.notes(request.state.member)


@router.delete("/me/notes/{note_id}", status_code=204)
async def remove_note(note_id: str, request: Request):
    await get_state(request).onboarding.remove_note(request.state.member, note_id)
    return Response(status_code=204)


@router.get("/household/checklist")
async def checklist(request: Request):
    return await get_state(request).onboarding.checklist()


@public_router.post("/demo/guest")
async def guest(body: GuestBody, request: Request):
    state = get_state(request)
    if not state.settings.demo_guests:
        raise HTTPException(status_code=404, detail="guest admission is disabled")
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit("guest", key, limit=GUEST_CALLS_PER_WINDOW, window_s=GUEST_WINDOW_S)
    return await state.onboarding.guest(body.name, key)


@public_router.post("/demo/sandbox")
async def demo_sandbox(request: Request):
    # Always the main state: a stale sandbox credential on this request must not matter.
    state = main_state(request)
    sandboxes = getattr(request.app.state, "sandboxes", None)
    if not state.settings.demo_sandbox or sandboxes is None:
        raise HTTPException(status_code=404, detail="demos are disabled")
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    now = datetime.now(UTC)
    _id, token, person_id = await sandboxes.create(key, now)
    expires_at = now + timedelta(minutes=state.settings.demo_sandbox_ttl_min)
    return {"token": token, "person_id": person_id, "expires_at": expires_at.isoformat()}


@public_router.get("/demo/status")
async def demo_status(request: Request):
    state = main_state(request)
    sandboxes = getattr(request.app.state, "sandboxes", None)
    if not state.settings.demo_sandbox or sandboxes is None:
        return {"enabled": False, "live": 0, "max": 0}
    return {
        "enabled": True,
        "live": sandboxes.live(),
        "max": state.settings.demo_sandbox_max,
        "ai": sandboxes.new_demo_ai(),
    }


@public_router.get("/demo/calendar.ics")
async def demo_calendar(request: Request):
    state = main_state(request)
    if not state.settings.demo_sandbox:
        raise HTTPException(status_code=404, detail="demos are disabled")
    key = client_key(
        request, trust_proxy=state.settings.trust_proxy, hops=state.settings.trust_proxy_hops
    )
    state.limiter.hit("demo-calendar", key, limit=GUEST_CALLS_PER_WINDOW, window_s=GUEST_WINDOW_S)
    try:
        data = (request.app.state.seed_dir / DEMO_CALENDAR).read_bytes()
    except OSError:
        raise HTTPException(status_code=404, detail="no demo calendar") from None
    return Response(content=data, media_type="text/calendar")
