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
from backend.app.graph.private import build_private
from backend.app.ingest.seed import load_seed
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM


@pytest.fixture
def seed_dir():
    return Path(__file__).resolve().parents[2] / "seed"


@pytest.fixture
def household_store(tmp_path, seed_dir):
    async def create():
        actor = StoreActor(tmp_path / "household")
        try:
            await actor.start()
            await build_household(actor, load_seed(seed_dir), seed_dir, HashEmbedder())
        except Exception:
            await actor.close()
            raise
        return actor

    return create


DEMO_DISRUPTION = "Sarah's weekly sync is running till 18:30"


@pytest.fixture
def seed_demo(household_store, seed_dir, tmp_path):
    """Async context manager: seeded stores plus one completed mock graph run."""

    @asynccontextmanager
    async def run():
        household = await household_store()
        private = {}
        try:
            for person_id, data in load_seed(seed_dir).private.items():
                actor = StoreActor(tmp_path / "private" / person_id)
                await actor.start()
                private[person_id] = actor
                await build_private(actor, data)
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
