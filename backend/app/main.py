"""FastAPI application: opens the store actors on startup and closes them on shutdown."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api.deps import AppState
from .api.routes import public_router, register_errors, router
from .auth.tokens import AuthStore
from .config import Settings
from .embed.embedder import get_embedder
from .graph.actor import StoreActor
from .graph.household import build_household
from .graph.private import PrivateStore, build_private
from .graph.schema import initialize_auth
from .graph.vault import KeyRing
from .ingest.seed import load_seed

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger(__name__)


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() else ROOT / path


def create_app(settings: Settings | None = None) -> FastAPI:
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
        try:
            household = StoreActor(household_path)
            actors.append(household)
            await household.start()
            if fresh:
                await build_household(household, seed, seed_dir, embedder)
            auth_actor = StoreActor(data_dir / "auth")
            actors.append(auth_actor)
            await auth_actor.start()
            await initialize_auth(auth_actor)
            for person in seed.household.people:
                path = data_dir / "private" / person.id
                existed = path.exists()
                if not person.has_agent or not (fresh or existed):
                    continue
                if existed and not keys.has_key(person.id):
                    raise RuntimeError(
                        f"private store for {person.id} exists but its key is missing; "
                        "run: python tasks.py reset"
                    )
                actor = StoreActor(path)
                actors.append(actor)
                await actor.start()
                store = PrivateStore(actor, person.id, keys)
                private[person.id] = store
                if not existed:
                    await build_private(store, seed.private[person.id])
            state = AppState(
                settings=settings,
                household=household,
                private=private,
                embedder=embedder,
                auth=AuthStore(auth_actor, household),
                auth_actor=auth_actor,
            )
            app.state.wegotchu = state
            app.state.seed_dir = seed_dir
            yield
        finally:
            state = getattr(app.state, "wegotchu", None)
            if state is not None:
                for task in list(state.tasks):
                    task.cancel()
                await asyncio.gather(*state.tasks, return_exceptions=True)
            for actor in actors:
                try:
                    await actor.flush()
                finally:
                    await actor.close()
            app.state.wegotchu = None

    app = FastAPI(title="wegotchu", lifespan=lifespan)
    app.include_router(public_router)
    app.include_router(router)
    register_errors(app)

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    return app


app = create_app()
