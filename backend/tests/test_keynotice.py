import asyncio

import httpx
from backend.app.config import PROVIDER_KEY_NOTICE, Settings
from backend.app.main import create_app
from backend.tests.test_api import running
from backend.tests.test_onboarding import empty_app, setup_family

MARKER = "A real family needs an AI provider key"


def make(**kw):
    return Settings(_env_file=None, **kw)


def test_needs_provider_key_only_for_a_real_family_on_mock():
    assert make(start_empty=True, llm_provider="mock").needs_provider_key is True
    assert make(start_empty=False, llm_provider="mock").needs_provider_key is False
    for provider, key in (
        ("groq", "groq_api_key"),
        ("gemini", "gemini_api_key"),
        ("nvidia", "nvidia_api_key"),
    ):
        assert make(start_empty=True, llm_provider=provider).needs_provider_key is False
        keyed = make(start_empty=True, llm_provider=provider, **{key: "test-key-dev"})
        assert keyed.needs_provider_key is False


def test_notice_names_the_free_providers_and_where_the_key_goes():
    for part in ("Groq", "Gemini", "GROQ_API_KEY", "GEMINI_API_KEY", ".env", "free"):
        assert part in PROVIDER_KEY_NOTICE
    assert "—" not in PROVIDER_KEY_NOTICE


def test_server_prints_the_notice_once_for_a_real_family_on_mock(tmp_path, capsys):
    async def scenario():
        async with empty_app(tmp_path):
            pass

    asyncio.run(scenario())
    lines = capsys.readouterr().out.splitlines()
    expected = "wegotchu: " + PROVIDER_KEY_NOTICE
    assert lines.count(expected) == 1
    link = next(i for i, line in enumerate(lines) if line.startswith("wegotchu setup link:"))
    assert lines.index(expected) < link


def test_server_prints_nothing_for_the_seed_demo(tmp_path, capsys):
    async def scenario():
        async with running(tmp_path):
            pass

    asyncio.run(scenario())
    assert MARKER not in capsys.readouterr().out


def test_setup_status_carries_the_notice_without_signing_in(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            client.headers.pop("Authorization", None)
            response = await client.get("/setup/status")
            assert response.status_code == 200
            body = response.json()
            assert body["provider_key_notice"] == PROVIDER_KEY_NOTICE
            assert "household_name" not in body
            await setup_family(app, client, "Priya")
            client.headers.pop("Authorization", None)
            after = (await client.get("/setup/status")).json()
            assert after["state"] == "ready"
            assert after["provider_key_notice"] == PROVIDER_KEY_NOTICE
            assert "household_name" not in after

    asyncio.run(scenario())


def test_setup_status_has_no_notice_for_the_seed_demo(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            client.headers.pop("Authorization")
            body = (await client.get("/setup/status")).json()
            assert "provider_key_notice" not in body
            assert "household_name" not in body

    asyncio.run(scenario())


def test_status_and_console_have_no_notice_once_a_provider_is_chosen(tmp_path, capsys):
    async def scenario():
        settings = make(
            data_dir=tmp_path / "data",
            imports_dir=tmp_path / "imports",
            embeddings="mock",
            llm_provider="groq",
            groq_api_key="test-key-priya",
            start_empty=True,
        )
        app = create_app(settings)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            return (await client.get("/setup/status")).json()

    body = asyncio.run(scenario())
    assert "provider_key_notice" not in body
    out = capsys.readouterr().out
    assert MARKER not in out
    assert "test-key-priya" not in out
