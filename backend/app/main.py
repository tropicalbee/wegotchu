"""FastAPI application: opens the store actors on startup and closes them on shutdown."""

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import links
from .api import calendar_routes, onboarding_routes
from .api.routes import public_router, register_errors, router
from .bodylimit import BodyLimit
from .config import (
    MAX_JSON_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    PROVIDER_KEY_NOTICE,
    SANDBOX_SWEEP_S,
    Settings,
)
from .datadir import resolve_storage
from .embed.embedder import get_embedder
from .health import failing_stores
from .ingest.seed import load_seed
from .ingest.sources import CALENDAR_TOO_BIG, calendar_sync_loop
from .openstate import close_household, open_household
from .planning.reminders import plan_reminder_loop
from .sandbox import Sandboxes
from .spa import mount_spa, resolve_spa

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
                elif re.search(r"wg[ctsird]_[A-Za-z0-9_-]+", target) or re.search(
                    r"wg[ctsird]_[A-Za-z0-9_-]+", decoded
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
                if scope.get("path", "").startswith(("/me", "/auth", "/runs", "/demo")):
                    headers = [(k, v) for k, v in headers if k.lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, protected)


async def sandbox_sweep_loop(sandboxes: Sandboxes) -> None:
    """Expire demos and clear crash leftovers; the first pass runs at once."""
    while True:
        try:
            await sandboxes.sweep(datetime.now(UTC))
        except Exception:
            log.exception("sweeping the demo sandboxes failed")
        await asyncio.sleep(SANDBOX_SWEEP_S)


def create_app(settings: Settings | None = None) -> FastAPI:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, OAuthAccessFilter) for item in access.filters):
        access.addFilter(OAuthAccessFilter())
    settings = settings or Settings()
    seed_dir = ROOT / "seed"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        storage = resolve_storage(settings, ROOT)
        data_dir = storage.data_dir
        seed = load_seed(seed_dir)
        embedder = get_embedder(settings)
        state = await open_household(
            data_dir,
            settings,
            seed,
            seed_dir,
            embedder,
            imports_dir=storage.imports_dir,
        )
        try:
            if not storage.demo:
                print("wegotchu data folder: " + str(data_dir))
            if settings.needs_provider_key:
                print("wegotchu: " + PROVIDER_KEY_NOTICE)
            if (await state.onboarding.status())["state"] == "empty":
                print(
                    "wegotchu setup link: "
                    + await state.onboarding.issue_setup_link(links.startup_app_url(settings))
                )
            if (
                app.state.spa_dir is not None
                and not links.is_loopback(settings.bind_host)
                and links.advertise_lan(settings)
            ):
                address = links.lan_ip()
                if address:
                    print(f"wegotchu on your network: http://{address}:{settings.port}/app")
            app.state.plan_decision_lock = state.plan_decision_lock
            # The hourly sync runs for the app's life, so it stays out of `state.tasks`, which
            # holds one-off work (Google sync after apply) that callers may wait to finish.
            app.state.calendar_sync = asyncio.create_task(calendar_sync_loop(state.sources))
            app.state.plan_reminders = asyncio.create_task(plan_reminder_loop(state))
            app.state.wegotchu = state
            app.state.seed_dir = seed_dir
            app.state.sandboxes = None
            if settings.demo_sandbox:
                root = (
                    _resolve(settings.demo_sandbox_dir)
                    if settings.demo_sandbox_dir is not None
                    else data_dir.parent / "demo-sandboxes"
                )
                app.state.sandboxes = Sandboxes(settings, seed, seed_dir, embedder, root)
                app.state.sandbox_sweep = asyncio.create_task(
                    sandbox_sweep_loop(app.state.sandboxes)
                )
            yield
        finally:
            sweeper = getattr(app.state, "sandbox_sweep", None)
            if sweeper is not None:
                sweeper.cancel()
                await asyncio.gather(sweeper, return_exceptions=True)
            sandboxes = getattr(app.state, "sandboxes", None)
            if sandboxes is not None:
                try:
                    await sandboxes.close_all()
                except Exception:
                    log.exception("closing the demo sandboxes failed")
            app.state.sandboxes = None
            loops = [
                task
                for task in (
                    getattr(app.state, "calendar_sync", None),
                    getattr(app.state, "plan_reminders", None),
                )
                if task
            ]
            try:
                await close_household(state, loops)
            except Exception as err:  # noqa: BLE001 - shutdown must finish
                log.error("shutdown could not close every store (%s)", type(err).__name__)
            finally:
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
        messages={"/household/import-ics": CALENDAR_TOO_BIG},
    )

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz():
        failed = await failing_stores(getattr(app.state, "wegotchu", None))
        return JSONResponse(
            {"ok": not failed, "failed": failed},
            status_code=503 if failed else 200,
            headers={"Cache-Control": "no-store"},
        )

    app.include_router(onboarding_routes.public_router)
    app.include_router(onboarding_routes.router)
    onboarding_routes.register_errors(app)
    app.include_router(calendar_routes.router)
    calendar_routes.register_errors(app)
    app.include_router(public_router)
    app.include_router(router)
    register_errors(app)
    app.state.spa_dir = resolve_spa()
    if app.state.spa_dir is not None:
        mount_spa(app, app.state.spa_dir)

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    return app


app = create_app()
