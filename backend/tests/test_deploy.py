import asyncio

import httpx
from backend.app.config import Settings
from backend.app.graph.actor import StoreActor
from backend.app.main import create_app
from tasks import prepare_serve


def test_health_and_configured_cors(tmp_path):
    async def scenario():
        settings = Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            embeddings="mock",
            cors_origins=["https://family.test"],
        )
        app = create_app(settings)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            response = await client.get("/healthz")
            assert response.status_code == 200 and response.json() == {"ok": True}
            for origin, allowed in (("https://family.test", True), ("https://outside.test", False)):
                preflight = await client.options(
                    "/chat",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "authorization,content-type",
                    },
                )
                assert (preflight.headers.get("access-control-allow-origin") == origin) is allowed
                assert preflight.status_code == (200 if allowed else 400)

    asyncio.run(scenario())


def test_serve_prepares_empty_and_preserves_existing_stores(tmp_path):
    async def scenario():
        directory = tmp_path / "data"
        directory.mkdir(parents=True)
        keys = tmp_path / "separate-keys"
        settings = Settings(
            _env_file=None,
            data_dir=directory,
            keys_dir=keys,
            embeddings="mock",
            llm_provider="mock",
        )
        await prepare_serve(settings)
        for suffix in (
            "household",
            "auth",
            "private/sarah",
            "private/william",
            "private/ellie",
            "private/emma",
        ):
            assert (directory / suffix / "graph.json").is_file()
        assert (keys / "ellie.key").is_file()
        assert not (directory / "keys").exists()
        key_before = (keys / "ellie.key").read_bytes()
        household = StoreActor(directory / "household")
        try:
            await household.start()
            people = await household.read("MATCH (p:Person) RETURN count(p) AS n")
            assert people[0]["n"] == 5
            await household.write(
                "CREATE (:Commitment {id: 'user-kept', title: 'Keep this', version: 3})"
            )
            await household.flush()
        finally:
            await household.close()
        await prepare_serve(settings)
        household = StoreActor(directory / "household")
        try:
            await household.start()
            rows = await household.read(
                "MATCH (c:Commitment {id: 'user-kept'}) RETURN c.title AS title, c.version AS version"
            )
            assert rows == [{"title": "Keep this", "version": 3}]
        finally:
            await household.close()
        assert (keys / "ellie.key").read_bytes() == key_before

    asyncio.run(scenario())
