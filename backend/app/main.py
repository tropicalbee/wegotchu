"""FastAPI application: opens the store actors on startup and closes them on shutdown."""

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import calendar_routes, onboarding_routes
from .api.deps import AppState
from .api.routes import public_router, register_errors, router
from .auth.tokens import AuthStore
from .bodylimit import BodyLimit
from .config import MAX_JSON_BODY_BYTES, MAX_UPLOAD_BODY_BYTES, Settings
from .embed.embedder import get_embedder
from .gcal import GoogleCalendar
from .graph.actor import StoreActor
from .graph.household import build_household
from .graph.private import PrivateRegistry, PrivateStore
from .graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema, initialize_auth
from .graph.vault import KeyRing
from .ingest.seed import load_seed
from .ingest.sources import CalendarSources, calendar_sync_loop
from .llm.budget import DailyBudget
from .onboarding import Onboarding
from .planning.provenance import mark_interrupted_runs
from .planning.reminders import plan_reminder_loop

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger(__name__)


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() else ROOT / path


class OAuthAccessFilter(logging.Filter):
    """Hide credentials without decoding untrusted text into access records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            target = args[2]
            if isinstance(target, str):
                decoded = unquote(target)
                if decoded.split("?", 1)[0].rstrip("/") == "/google/callback":
                    target = "/google/callback?[redacted]"
                elif re.fullmatch(r"/query/viz/[^/]+", decoded.split("?", 1)[0]):
                    target = "/query/viz/[redacted]"
                elif re.fullmatch(r"/calendar/[^/?]+\.ics", decoded.split("?", 1)[0]):
                    target = "/calendar/[redacted].ics"
                elif re.search(r"wg[ctsir]_[A-Za-z0-9_-]+", target) or re.search(
                    r"wg[ctsir]_[A-Za-z0-9_-]+", decoded
                ):
                    # Encoded credentials cannot safely be replaced by writing the
                    # decoded path: it may also contain encoded line breaks.
                    target = "<redacted>"
                args[2] = target
                record.args = tuple(args)
        return True


class SecurityHeaders:
    """Attach response metadata without buffering or changing SSE bodies."""

    def __init__(self, app, *, hsts: bool = False):
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def protected(message):
            if message["type"] == "http.response.start":
                own = message.get("headers", [])
                # The one drawing route names the single origin allowed to frame it.
                frame = next((v for k, v in own if k.lower() == b"x-frame-options"), b"DENY")
                headers = [
                    (k, v)
                    for k, v in own
                    if k.lower()
                    not in (
                        b"x-content-type-options",
                        b"referrer-policy",
                        b"x-frame-options",
                        b"strict-transport-security",
                    )
                ]
                headers += [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", frame),
                ]
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=15552000"))
                if scope.get("path", "").startswith(("/me", "/auth", "/runs")):
                    headers = [(k, v) for k, v in headers if k.lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, protected)


def create_app(settings: Settings | None = None) -> FastAPI:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, OAuthAccessFilter) for item in access.filters):
        access.addFilter(OAuthAccessFilter())
    settings = settings or Settings()
    data_dir = _resolve(settings.data_dir)
    seed_dir = ROOT / "seed"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        seed = load_seed(seed_dir)
        embedder = get_embedder(settings)
        household_path = data_dir / "household"
        fresh = not household_path.exists()
        actors: list[StoreActor] = []
        private: dict[str, PrivateStore] = {}
        keys = KeyRing(settings.resolved_keys_dir(data_dir))
        registry = PrivateRegistry(data_dir, keys, private)
        try:
            household = StoreActor(household_path)
            actors.append(household)
            await household.start()
            if fresh:
                if settings.start_empty:
                    await apply_schema(household, HOUSEHOLD_CONSTRAINTS)
                else:
                    await build_household(household, seed, seed_dir, embedder, keys=keys)
            else:
                await apply_schema(household, HOUSEHOLD_CONSTRAINTS)
            auth_actor = StoreActor(data_dir / "auth")
            actors.append(auth_actor)
            await auth_actor.start()
            await initialize_auth(auth_actor)
            people = await household.read("MATCH (p:Person {has_agent: true}) RETURN p.id AS id")
            for person in people:
                person_id = person["id"]
                path = data_dir / "private" / person_id
                if fresh and not settings.start_empty:
                    await registry.open(person_id, build=seed.private[person_id])
                elif path.exists():
                    await registry.open(person_id)
            state = AppState(
                settings=settings,
                household=household,
                private=private,
                embedder=embedder,
                auth=AuthStore(auth_actor, household),
                auth_actor=auth_actor,
            )
            state.onboarding = Onboarding(household, state.auth, registry, keys, data_dir)
            state.onboarding.demo_guests = settings.demo_guests
            await state.onboarding.load()
            state.budget = DailyBudget(
                auth_actor, settings.llm_daily_calls, state.onboarding.household_zone
            )
            await state.budget.load()
            if (await state.onboarding.status())["state"] == "empty":
                print(
                    "wegotchu setup link: "
                    + await state.onboarding.issue_setup_link(settings.public_app_url)
                )
            await mark_interrupted_runs(household)
            state.google = GoogleCalendar(settings, state.auth, household, keys)
            app.state.plan_decision_lock = asyncio.Lock()
            state.sources = CalendarSources(
                household,
                state.auth,
                state.onboarding,
                embedder,
                keys,
                _resolve(settings.imports_dir),
                app.state.plan_decision_lock,
                lambda: any(not record.finished for record in state.runs.values()),
            )
            state.sources.limiter = state.limiter
            # The hourly sync runs for the app's life, so it stays out of `state.tasks`, which
            # holds one-off work (Google sync after apply) that callers may wait to finish.
            app.state.calendar_sync = asyncio.create_task(calendar_sync_loop(state.sources))
            app.state.plan_reminders = asyncio.create_task(plan_reminder_loop(state))
            app.state.wegotchu = state
            app.state.seed_dir = seed_dir
            yield
        finally:
            state = getattr(app.state, "wegotchu", None)
            if state is not None:
                loops = [
                    task
                    for task in (
                        getattr(app.state, "calendar_sync", None),
                        getattr(app.state, "plan_reminders", None),
                    )
                    if task
                ]
                running = [*state.tasks, *loops]
                for task in running:
                    task.cancel()
                await asyncio.gather(*running, return_exceptions=True)
                if state.budget is not None:
                    try:
                        await state.budget.persist()
                    except Exception:
                        log.exception("saving today's AI usage failed")
                await state.google.close()
            await registry.close_all()
            for actor in actors:
                try:
                    await actor.flush()
                finally:
                    await actor.close()
            app.state.wegotchu = None

    app = FastAPI(
        title="wegotchu",
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    app.add_middleware(
        SecurityHeaders, hsts=settings.public_base_url.lower().startswith("https://")
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_middleware(
        BodyLimit,
        default=MAX_JSON_BODY_BYTES,
        overrides={"/household/import-ics": MAX_UPLOAD_BODY_BYTES},
    )

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    app.include_router(onboarding_routes.public_router)
    app.include_router(onboarding_routes.router)
    onboarding_routes.register_errors(app)
    app.include_router(calendar_routes.router)
    calendar_routes.register_errors(app)
    app.include_router(public_router)
    app.include_router(router)
    register_errors(app)

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    return app


app = create_app()
