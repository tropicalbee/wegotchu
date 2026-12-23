"""Open and close one household's stores and the services built on them."""

import asyncio
import logging
from collections.abc import Iterable
from pathlib import Path

from .api.deps import AppState
from .auth.tokens import AuthStore
from .config import Settings
from .gcal import GoogleCalendar
from .graph.actor import StoreActor
from .graph.household import build_household
from .graph.migrate import migrate
from .graph.private import PrivateRegistry, PrivateStore
from .graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema, initialize_auth
from .graph.vault import KeyRing
from .ingest.sources import CalendarSources
from .llm.budget import DailyBudget
from .onboarding import Onboarding
from .planning.provenance import mark_interrupted_runs
from .push import Push

log = logging.getLogger(__name__)


async def open_household(
    data_dir: Path,
    settings: Settings,
    seed,
    seed_dir: Path,
    embedder,
    *,
    imports_dir: Path,
    sandbox: str | None = None,
) -> AppState:
    """Open every store under `data_dir` and return the state built on them.

    A fresh directory is built from the seed (or left empty when `start_empty`). On any
    failure the stores opened so far are closed again before the error propagates.
    """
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
        await migrate(household, fresh=fresh)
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
            actors=actors,
            sandbox=sandbox,
            plan_decision_lock=asyncio.Lock(),
            registry=registry,
        )
        state.onboarding = Onboarding(household, state.auth, registry, keys, data_dir)
        state.onboarding.demo_guests = settings.demo_guests
        await state.onboarding.load()
        state.onboarding.imports_dir = Path(imports_dir)
        state.budget = DailyBudget(
            auth_actor, settings.llm_daily_calls, state.onboarding.household_zone
        )
        await state.budget.load()
        await mark_interrupted_runs(household)
        state.google = GoogleCalendar(settings, state.auth, household, keys)
        state.onboarding.google = state.google
        if sandbox is None:
            state.notifier.push = Push(state.auth, keys, settings.public_base_url)
        await state.onboarding.finish_removals()
        state.sources = CalendarSources(
            household,
            state.auth,
            state.onboarding,
            embedder,
            keys,
            imports_dir,
            state.plan_decision_lock,
            lambda: any(not record.finished for record in state.runs.values()),
        )
        state.sources.limiter = state.limiter
        return state
    except BaseException:
        await _close_stores(registry, actors)
        raise


async def close_household(state: AppState, extra_tasks: Iterable[asyncio.Task] = ()) -> None:
    """Stop background work, save usage, then flush and close every store.

    Every step runs even when an earlier one fails; the first error is raised at the end.
    """
    running = [*state.tasks, *extra_tasks]
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)
    if state.notifier.push is not None:
        await state.notifier.push.close()
    if state.budget is not None:
        try:
            await state.budget.persist()
        except Exception:
            log.exception("saving today's AI usage failed")
    if state.google is not None:
        try:
            await state.google.close()
        except Exception:
            log.exception("closing Google Calendar failed")
    await _close_stores(state.registry, state.actors)


async def _close_stores(registry: PrivateRegistry, actors: list[StoreActor]) -> None:
    first: BaseException | None = None
    try:
        await registry.close_all()
    except Exception as err:  # noqa: BLE001 - keep closing the rest, raise the first
        first = err
    for actor in actors:
        try:
            try:
                await actor.flush()
            finally:
                await actor.close()
        except Exception as err:  # noqa: BLE001 - keep closing the rest, raise the first
            log.error("closing the %s store failed (%s)", Path(actor.path).name, type(err).__name__)
            first = first or err
    if first is not None:
        raise first
