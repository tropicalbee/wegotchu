"""S60 open_household / close_household: one state per store directory."""

import asyncio

import pytest
from backend.app.config import Settings
from backend.app.embed.embedder import get_embedder
from backend.app.graph.actor import StoreActor
from backend.app.ingest.seed import load_seed
from backend.app.main import ROOT
from backend.app.openstate import close_household, open_household

SEED_DIR = ROOT / "seed"


def _settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "data",
        imports_dir=tmp_path / "imports",
        embeddings="mock",
        _env_file=None,
    )


async def _open(tmp_path, name="data"):
    settings = _settings(tmp_path)
    data_dir = tmp_path / name
    return await open_household(
        data_dir,
        settings,
        load_seed(SEED_DIR),
        SEED_DIR,
        get_embedder(settings),
        imports_dir=tmp_path / "imports",
    )


def test_open_on_empty_dir_builds_seed_household_and_private_stores(tmp_path):
    async def scenario():
        state = await _open(tmp_path)
        try:
            people = await state.household.read("MATCH (p:Person) RETURN p.id AS id")
            assert {"sarah", "william", "ellie", "emma"} <= {p["id"] for p in people}
            assert "ellie" in state.private
            private = await state.private["ellie"].read("MATCH (n) RETURN count(n) AS n")
            assert private[0]["n"] > 0
            assert state.sandbox is None
            assert state.plan_decision_lock is not None
            assert len(state.actors) == 2
        finally:
            await close_household(state)

    asyncio.run(scenario())


def test_close_closes_every_actor_even_when_one_close_raises(tmp_path):
    async def scenario():
        state = await _open(tmp_path)
        first = state.actors[0]
        real_close = first.close

        async def failing_close():
            await real_close()
            raise RuntimeError("close failed")

        first.close = failing_close
        with pytest.raises(RuntimeError, match="close failed"):
            await close_household(state)
        # Every store directory can be opened for writing again.
        for path in (tmp_path / "data" / "household", tmp_path / "data" / "auth"):
            again = StoreActor(path)
            await again.start()
            await again.close()
        again = StoreActor(tmp_path / "data" / "private" / "ellie")
        await again.start()
        await again.close()

    asyncio.run(scenario())


def test_close_still_closes_later_actors_when_flush_of_first_raises(tmp_path):
    async def scenario():
        state = await _open(tmp_path)

        async def failing_flush():
            raise RuntimeError("flush failed")

        state.actors[0].flush = failing_flush
        with pytest.raises(RuntimeError, match="flush failed"):
            await close_household(state)
        again = StoreActor(tmp_path / "data" / "auth")
        await again.start()
        await again.close()
        again = StoreActor(tmp_path / "data" / "household")
        await again.start()
        await again.close()

    asyncio.run(scenario())


def test_close_closes_later_private_stores_when_one_fails(tmp_path):
    async def scenario():
        state = await _open(tmp_path)
        stores = list(state.registry.stores.values())

        async def failing_flush():
            raise RuntimeError("private flush failed")

        stores[0].flush = failing_flush
        with pytest.raises(RuntimeError, match="private flush failed"):
            await close_household(state)
        assert len(stores) >= 2
        for store in stores:
            again = StoreActor(store.path)
            await again.start()
            await again.close()

    asyncio.run(scenario())


def test_two_states_have_different_decision_locks(tmp_path):
    async def scenario():
        one = await _open(tmp_path, "one")
        try:
            two = await _open(tmp_path, "two")
            try:
                assert one.plan_decision_lock is not two.plan_decision_lock
            finally:
                await close_household(two)
        finally:
            await close_household(one)

    asyncio.run(scenario())
