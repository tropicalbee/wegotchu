import asyncio
import time

import pytest
from backend.app.graph.actor import StoreClosed
from backend.tests.test_api import running
from backend.tests.test_sameorigin import (  # noqa: F401
    clean_env,
    client_for,
    make_dist,
    plain_app,
    use_dist,
)


def test_readyz_is_ok_when_every_store_answers(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            client.headers.pop("Authorization")
            response = await client.get("/readyz")
            assert response.status_code == 200
            assert response.json() == {"ok": True, "failed": []}
            assert response.headers["cache-control"] == "no-store"
            assert (await client.get("/healthz")).status_code == 200

    asyncio.run(scenario())


def probe_with_store_closed(tmp_path, pick):
    """Close the store `pick(state)` names, then return [readyz, healthz, store].

    Nothing is asserted inside the `with`: the shutdown error would replace a failed assertion.
    """

    async def scenario():
        seen = []
        # Shutdown flushes the store this test closed, so the lifespan exit raises StoreClosed.
        with pytest.raises(StoreClosed):
            async with running(tmp_path) as (app, client):
                client.headers.pop("Authorization")
                store = pick(app.state.wegotchu)
                await store.close()
                seen = [await client.get("/readyz"), await client.get("/healthz"), store]
        return seen

    return asyncio.run(scenario())


@pytest.mark.parametrize(("name", "label"), [("household", "household"), ("auth_actor", "auth")])
def test_readyz_fails_when_a_shared_store_is_closed(tmp_path, name, label):
    ready, health, _store = probe_with_store_closed(tmp_path, lambda state: getattr(state, name))
    assert ready.status_code == 503
    assert ready.json() == {"ok": False, "failed": [label]}
    assert health.status_code == 200


def test_readyz_names_no_person_when_a_private_store_fails(tmp_path):
    ready, _health, store = probe_with_store_closed(
        tmp_path, lambda state: next(iter(state.registry.stores.values()))
    )
    assert ready.status_code == 503
    assert ready.json() == {"ok": False, "failed": ["private"]}
    assert store.person_id not in ready.text
    assert "private/" not in ready.text


def test_readyz_gives_up_on_a_hung_store(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.app.health.READY_TIMEOUT_S", 0.2)

    async def hang(*_args, **_kwargs):
        await asyncio.sleep(5)

    async def scenario():
        async with running(tmp_path) as (app, client):
            client.headers.pop("Authorization")
            monkeypatch.setattr(app.state.wegotchu.household, "read", hang)
            started = time.monotonic()
            response = await client.get("/readyz")
            assert time.monotonic() - started < 2
            assert response.status_code == 503
            assert response.json() == {"ok": False, "failed": ["household"]}

    asyncio.run(scenario())


def test_readyz_is_503_before_start_and_after_stop(tmp_path):
    async def scenario():
        app = plain_app(tmp_path)
        async with client_for(app) as client:
            before = await client.get("/readyz")
            assert before.status_code == 503
            assert before.headers["content-type"].startswith("application/json")
            assert before.json() == {"ok": False, "failed": ["starting"]}
            async with app.router.lifespan_context(app):
                assert (await client.get("/readyz")).status_code == 200
            after = await client.get("/readyz")
            assert after.status_code == 503
            assert after.json() == {"ok": False, "failed": ["starting"]}

    asyncio.run(scenario())


def test_readyz_is_not_swallowed_by_the_app_page(tmp_path, monkeypatch):
    use_dist(monkeypatch, make_dist(tmp_path))

    async def scenario():
        async with client_for(plain_app(tmp_path)) as client:
            response = await client.get("/readyz")
            assert response.headers["content-type"].startswith("application/json")
            assert "priya-home" not in response.text
            assert (await client.get("/app")).text == "<html>priya-home</html>"

    asyncio.run(scenario())
