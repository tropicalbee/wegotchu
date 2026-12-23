"""ADR-020: live AI in demos, per-sandbox quotas, the daily live cap and the demo calendar."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from backend.app.api import routes
from backend.app.config import Settings
from backend.app.llm.budget import DailyBudget
from backend.app.llm.client import get_llm as real_get_llm
from backend.app.main import create_app
from backend.app.sandbox import SandboxQuota, choose_ai
from icalendar import Calendar

CHANGE = "Sarah's weekly sync is running till 18:30"


@asynccontextmanager
async def running(tmp_path, **kw):
    kw.setdefault("demo_sandbox", True)
    kw.setdefault("llm_provider", "mock")
    settings = Settings(
        data_dir=tmp_path / "data",
        demo_sandbox_dir=tmp_path / "sandboxes",
        embeddings="mock",
        _env_file=None,
        **kw,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


async def visit(client):
    response = await client.post("/demo/sandbox")
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def main_member(app, person_id="sarah"):
    code = await app.state.wegotchu.auth.create_invite(person_id)
    _, token = await app.state.wegotchu.auth.join(code)
    return token


class FakeProvider:
    """Stands in for the live client: counts every build and replays the mock answers."""

    def __init__(self, monkeypatch):
        self.providers: list[str] = []
        monkeypatch.setattr(routes, "get_llm", self)

    def __call__(self, settings, log, **kw):
        self.providers.append(settings.llm_provider)
        return real_get_llm(settings.model_copy(update={"llm_provider": "mock"}), log, **kw)


def live_kw(**kw):
    kw.setdefault("llm_provider", "groq")
    kw.setdefault("groq_api_key", "dummy-key-never-used")
    kw.setdefault("demo_live_ai", True)
    return kw


def sandbox_state(app, token):
    return app.state.sandboxes.resolve(token, datetime.now(UTC))


async def finish(app, token):
    state = sandbox_state(app, token)
    await asyncio.gather(*state.tasks)


async def post_run(client, token):
    return await client.post("/runs", json={"text": CHANGE}, headers=bearer(token))


def start_event(app, token, run_id):
    record = sandbox_state(app, token).runs[run_id]
    return next(e for e in record.events if e["event"] == "start")


def test_run_quota_stops_run_n_plus_one_with_the_fixed_sentence(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, demo_runs_per_sandbox=1) as (app, client):
            token = (await visit(client))["token"]
            first = await post_run(client, token)
            assert first.status_code == 202, first.text
            await finish(app, token)
            second = await post_run(client, token)
            assert second.status_code == 429
            assert second.json()["detail"] == (
                "this demo allows 1 runs; start a new demo to try more"
            )

    asyncio.run(scenario())


def test_chat_quota_stops_message_n_plus_one(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, demo_chats_per_sandbox=2) as (_app, client):
            token = (await visit(client))["token"]
            for _ in range(2):
                ok = await client.post(
                    "/chat", json={"text": "hello wegotchu"}, headers=bearer(token)
                )
                assert ok.status_code == 200, ok.text
            blocked = await client.post(
                "/chat", json={"text": "hello wegotchu"}, headers=bearer(token)
            )
            assert blocked.status_code == 429
            assert blocked.json()["detail"] == (
                "this demo allows 2 chat messages; start a new demo to try more"
            )

    asyncio.run(scenario())


def test_a_chat_that_starts_a_run_spends_a_chat_and_a_run(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, demo_chats_per_sandbox=2, demo_runs_per_sandbox=1) as (
            app,
            client,
        ):
            token = (await visit(client))["token"]
            started = await client.post(
                "/chat", json={"text": "@wegotchu " + CHANGE}, headers=bearer(token)
            )
            assert started.status_code == 200 and started.json()["kind"] == "change"
            await finish(app, token)
            # One chat is left, so a plain message still goes through.
            ok = await client.post("/chat", json={"text": "hello wegotchu"}, headers=bearer(token))
            assert ok.status_code == 200, ok.text
            # The run allowance went with the first chat.
            run = await post_run(client, token)
            assert run.status_code == 429 and "1 runs" in run.json()["detail"]
            # And the second chat used the last chat.
            chat = await client.post(
                "/chat", json={"text": "hello wegotchu"}, headers=bearer(token)
            )
            assert chat.status_code == 429 and "2 chat messages" in chat.json()["detail"]

    asyncio.run(scenario())


def test_daily_cap_reached_switches_new_runs_to_practice(tmp_path, monkeypatch):
    fake = FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, **live_kw(demo_daily_live_calls=1)) as (app, client):
            token = (await visit(client))["token"]
            first = await post_run(client, token)
            assert first.status_code == 202 and first.json()["ai"] == "live"
            await finish(app, token)
            assert start_event(app, token, first.json()["run_id"])["data"]["ai"] == "live"
            assert fake.providers[-1] == "groq"
            app.state.sandboxes.budget.take()  # the site-wide allowance is now gone
            second = await post_run(client, token)
            assert second.status_code == 202, second.text
            assert second.json()["ai"] == "practice"
            await finish(app, token)
            assert start_event(app, token, second.json()["run_id"])["data"]["ai"] == "practice"
            assert fake.providers[-1] == "mock"

    asyncio.run(scenario())


def test_demo_live_ai_off_is_always_practice(tmp_path, monkeypatch):
    fake = FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, **live_kw(demo_live_ai=False)) as (app, client):
            token = (await visit(client))["token"]
            run = await post_run(client, token)
            assert run.status_code == 202 and run.json()["ai"] == "practice"
            await finish(app, token)
            assert set(fake.providers) == {"mock"}
            assert (await client.get("/demo/status")).json()["ai"] == "practice"

    asyncio.run(scenario())


def test_status_reports_live_for_a_new_demo_when_live_is_possible(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, **live_kw()) as (_app, client):
            assert (await client.get("/demo/status")).json()["ai"] == "live"

    asyncio.run(scenario())


def test_mock_provider_is_practice_even_with_live_ai_on(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, demo_live_ai=True) as (app, client):
            token = (await visit(client))["token"]
            assert choose_ai(sandbox_state(app, token))[1] == "practice"

    asyncio.run(scenario())


def test_sandbox_spending_never_touches_the_main_household_budget(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, **live_kw()) as (app, client):
            token = (await visit(client))["token"]
            state = sandbox_state(app, token)
            main = app.state.wegotchu
            assert state.budget is app.state.sandboxes.budget
            state.budget.take()
            state.budget.take()
            assert app.state.sandboxes.budget.status()["used"] == 2
            assert main.budget.status()["used"] == 0

    asyncio.run(scenario())


def test_main_household_has_no_quota_and_keeps_its_settings(tmp_path, monkeypatch):
    FakeProvider(monkeypatch)

    async def scenario():
        async with running(tmp_path, **live_kw()) as (app, client):
            main = app.state.wegotchu
            assert getattr(main, "quota", None) is None
            assert choose_ai(main) == (main.settings, None)
            token = await main_member(app)
            for _ in range(7):  # more than any sandbox allowance
                chat = await client.post("/chat", json={"text": "hello"}, headers=bearer(token))
                assert chat.status_code == 200, chat.text

    asyncio.run(scenario())


def test_quota_raises_with_the_limit_in_the_sentence():
    quota = SandboxQuota(runs=1, chats=1)
    quota.spend_run()
    with pytest.raises(Exception) as run:
        quota.spend_run()
    assert str(run.value) == "this demo allows 1 runs; start a new demo to try more"
    quota.spend_chat()
    with pytest.raises(Exception) as chat:
        quota.spend_chat()
    assert str(chat.value) == "this demo allows 1 chat messages; start a new demo to try more"


def test_demo_calendar_is_a_public_ics_file(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            response = await client.get("/demo/calendar.ics")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/calendar")
            calendar = Calendar.from_ical(response.content)
            events = [part for part in calendar.walk() if part.name == "VEVENT"]
            assert 1 <= len(events) <= 3
            assert all(str(e["UID"]).startswith("sarah-demo-") for e in events)

    asyncio.run(scenario())


def test_demo_calendar_is_404_when_demos_are_off(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox=False) as (_app, client):
            assert (await client.get("/demo/calendar.ics")).status_code == 404

    asyncio.run(scenario())


def test_demo_calendar_imports_into_that_sandbox_only(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            mine = (await visit(client))["token"]
            other = (await visit(client))["token"]
            ics = (await client.get("/demo/calendar.ics")).content
            sent = await client.post(
                "/household/import-ics",
                data={"person_id": "sarah"},
                files={"file": ("demo.ics", ics, "text/calendar")},
                headers=bearer(mine),
            )
            assert sent.status_code == 200, sent.text
            graph = await client.get("/household/graph", headers=bearer(mine))
            assert "Design review" in graph.text
            for token in (other, await main_member(app)):
                untouched = await client.get("/household/graph", headers=bearer(token))
                assert "Design review" not in untouched.text

    asyncio.run(scenario())


def test_a_budget_without_a_store_neither_loads_nor_persists():
    async def scenario():
        budget = DailyBudget(None, 3, lambda: ZoneInfo("UTC"))
        await budget.load()
        budget.take()
        await budget.persist()
        assert budget.status()["used"] == 1

    asyncio.run(scenario())
