"""Shared seeded-store fixtures."""

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from backend.app.agents.coordinator import RunContext, run_graph
from backend.app.config import Settings
from backend.app.embed.embedder import HashEmbedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.household import build_household
from backend.app.graph.private import PrivateStore, build_private
from backend.app.graph.vault import KeyRing
from backend.app.ingest.seed import load_seed
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM


@pytest.fixture(autouse=True)
def no_built_frontend(monkeypatch, tmp_path):
    """The suite behaves the same on a machine with and without a frontend build."""
    monkeypatch.setattr("backend.app.spa.DEFAULT_DIST", tmp_path / "no-spa")


@pytest.fixture
def seed_dir():
    return Path(__file__).resolve().parents[2] / "seed"


@pytest.fixture
def household_store(tmp_path, seed_dir):
    async def create():
        actor = StoreActor(tmp_path / "household")
        try:
            await actor.start()
            await build_household(
                actor,
                load_seed(seed_dir),
                seed_dir,
                HashEmbedder(),
                keys=KeyRing(tmp_path / "keys"),
            )
        except Exception:
            await actor.close()
            raise
        return actor

    return create


@pytest.fixture
def private_store(tmp_path):
    """Factory for a PrivateStore on a fresh directory store with keys under tmp_path/keys."""

    def make(person_id, path=None):
        actor = StoreActor(path or tmp_path / "private" / person_id)
        keys = KeyRing(tmp_path / "keys")
        keys.ensure_key(person_id)
        return PrivateStore(actor, person_id, keys)

    return make


DEMO_DISRUPTION = "Sarah's weekly sync is running till 18:30"


@pytest.fixture
def seed_demo(household_store, seed_dir, tmp_path, private_store):
    """Async context manager: seeded stores plus one completed mock graph run."""

    @asynccontextmanager
    async def run():
        household = await household_store()
        private = {}
        try:
            for person_id, data in load_seed(seed_dir).private.items():
                store = private_store(person_id)
                await store.start()
                private[person_id] = store
                await build_private(store, data)
            log = CallLog(200)
            ctx = RunContext(
                household=household,
                private=private,
                embedder=HashEmbedder(),
                llm=MockLLM(log),
                settings=Settings(embeddings="mock"),
                log=log,
            )
            result, tools = await run_graph(ctx, DEMO_DISRUPTION)
            yield SimpleNamespace(
                ctx=ctx,
                household=household,
                private=private,
                result=result,
                tools=tools,
                plan_id=result.plans[0].plan_id,
                run_id=result.run_id,
                household_path=tmp_path / "household",
            )
        finally:
            for actor in private.values():
                await actor.close()
            await household.close()

    return run
