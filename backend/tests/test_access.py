"""Passwordless access: second devices, device list, recovery code, daily budget, status."""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from backend.app.api import routes
from backend.app.config import Settings
from backend.app.graph.actor import StoreActor
from backend.app.llm.budget import DailyBudget, DailyBudgetSpent
from backend.app.llm.client import CallBudgetExceeded, CallLog, get_llm
from backend.app.llm.mock import MockLLM
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import run_to_done
from backend.tests.test_onboarding import ZONE, add_adult, empty_app, join_invite, setup_family

BASE = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
SPENT = "today's AI budget is used up; it resets at midnight"


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at


def bearer(token):
    return {"Authorization": "Bearer " + token}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def device_link(client, **kwargs):
    response = await client.post("/me/device-link", **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


# ---- device link -----------------------------------------------------------------------


def test_device_link_single_use_ttl_same_person_old_token_stays(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            state = app.state.wegotchu
            state.auth.now = Clock(BASE)
            link = await device_link(client)
            assert link["url"] == "/app/join#code=" + link["code"]
            assert datetime.fromisoformat(link["expires_at"]) == BASE + timedelta(minutes=15)
            joined = await client.post("/auth/join", json={"code": link["code"]})
            assert joined.status_code == 200, joined.text
            body = joined.json()
            assert body["person_id"] == admin["person_id"] and body["admin"] is True
            assert body["token"] != admin["token"]
            again = await client.post("/auth/join", json={"code": link["code"]})
            assert again.status_code == 401
            for token in (admin["token"], body["token"]):
                assert (await client.get("/me", headers=bearer(token))).status_code == 200

            fresh, stale = (await device_link(client))["code"], (await device_link(client))["code"]
            state.auth.now = Clock(BASE + timedelta(minutes=14))
            assert (await client.post("/auth/join", json={"code": fresh})).status_code == 200
            state.auth.now = Clock(BASE + timedelta(minutes=16))
            assert (await client.post("/auth/join", json={"code": stale})).status_code == 401

    asyncio.run(scenario())


def test_device_link_sixth_in_an_hour_is_limited(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            for _ in range(5):
                await device_link(client)
            response = await client.post("/me/device-link")
            assert response.status_code == 429
            assert "Retry-After" in response.headers

    asyncio.run(scenario())


def test_device_link_needs_a_member(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            response = await client.post("/me/device-link", headers={"Authorization": "Bearer x"})
            assert response.status_code == 401

    asyncio.run(scenario())


# ---- device list and revoke ------------------------------------------------------------


def test_device_list_never_shows_secrets_and_marks_one_current(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            second = (
                await client.post("/auth/join", json={"code": (await device_link(client))["code"]})
            ).json()["token"]
            response = await client.get("/me/devices")
            assert response.status_code == 200
            rows = response.json()
            assert len(rows) == 2
            assert sum(row["current"] for row in rows) == 1
            assert all(set(row) == {"id", "created_at", "last_used_at", "current"} for row in rows)
            for secret in (admin["token"], second, digest(admin["token"]), digest(second)):
                assert secret not in response.text
            assert "wgt_" not in response.text
            on_second = (await client.get("/me/devices", headers=bearer(second))).json()
            current_here = next(row["id"] for row in rows if row["current"])
            current_there = next(row["id"] for row in on_second if row["current"])
            assert current_here != current_there

    asyncio.run(scenario())


def test_revoke_device_scopes_to_owner_and_hides_existence(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            blake = await add_adult(client)
            blake_token = await join_invite(client, blake["invite_code"])
            blake_device = (await client.get("/me/devices", headers=bearer(blake_token))).json()[0][
                "id"
            ]
            other = await client.delete(f"/me/devices/{blake_device}")
            unknown = await client.delete("/me/devices/" + "0" * 32)
            assert other.status_code == 404 and unknown.status_code == 404
            assert other.json() == unknown.json()
            assert (await client.get("/me", headers=bearer(blake_token))).status_code == 200

            second = (
                await client.post("/auth/join", json={"code": (await device_link(client))["code"]})
            ).json()["token"]
            rows = (await client.get("/me/devices")).json()
            elsewhere = next(row["id"] for row in rows if not row["current"])
            assert (await client.delete(f"/me/devices/{elsewhere}")).status_code == 204
            assert (await client.get("/me", headers=bearer(second))).status_code == 401
            assert (await client.get("/me", headers=bearer(admin["token"]))).status_code == 200
            assert len((await client.get("/me/devices")).json()) == 1
            here = (await client.get("/me/devices")).json()[0]["id"]
            assert (await client.delete(f"/me/devices/{here}")).status_code == 204
            assert (await client.get("/me", headers=bearer(admin["token"]))).status_code == 401

    asyncio.run(scenario())


def test_last_used_is_written_at_most_once_an_hour(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            clock = Clock(BASE)
            app.state.wegotchu.auth.now = clock
            await setup_family(app, client)

            async def last_used():
                row = (await client.get("/me/devices")).json()[0]
                return datetime.fromisoformat(row["last_used_at"])

            clock.at = BASE + timedelta(minutes=30)
            assert await last_used() == BASE
            clock.at = BASE + timedelta(hours=2)
            assert await last_used() == BASE + timedelta(hours=2)
            clock.at = BASE + timedelta(hours=2, minutes=10)
            assert await last_used() == BASE + timedelta(hours=2)

    asyncio.run(scenario())


# ---- recovery code ---------------------------------------------------------------------


async def recover(client, code):
    return await client.post("/auth/recover", json={"recovery_code": code})


def test_recovery_code_single_use_rotates_and_is_stored_hashed(tmp_path):
    seen = []

    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            first = admin["recovery_code"]
            assert first.startswith("wgr_")
            response = await recover(client, first)
            assert response.status_code == 200, response.text
            body = response.json()
            assert set(body) == {"token", "person_id", "admin", "recovery_code"}
            assert body["person_id"] == admin["person_id"] and body["admin"] is True
            second = body["recovery_code"]
            assert second.startswith("wgr_") and second != first
            assert (await client.get("/me", headers=bearer(body["token"]))).status_code == 200
            old = await recover(client, first)
            assert old.status_code == 401 and old.json() == {"detail": "invalid recovery code"}
            third = await recover(client, second)
            assert third.status_code == 200
            assert (await recover(client, second)).status_code == 401
            wrong = await recover(client, "wgr_" + "A" * 43)
            malformed = await recover(client, "not a code")
            empty = await recover(client, "")
            assert wrong.status_code == malformed.status_code == empty.status_code == 401
            assert wrong.json() == malformed.json() == empty.json() == old.json()
            seen.extend([first, second, third.json()["recovery_code"], body["token"]])

    asyncio.run(scenario())
    snapshot = (tmp_path / "data/auth/graph.json").read_text(encoding="utf-8")
    first, second, current, token = seen
    assert digest(current) in snapshot
    for secret in (first, second, current, token):
        assert secret not in snapshot


def test_recovery_attempts_are_limited_on_the_join_bucket(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            for _ in range(10):
                assert (await recover(client, "wgr_" + "B" * 43)).status_code == 401
            response = await recover(client, "wgr_" + "B" * 43)
            assert response.status_code == 429

    asyncio.run(scenario())


def test_admin_rotation_invalidates_the_old_code_and_members_cannot_rotate(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            blake = await add_adult(client)
            blake_token = await join_invite(client, blake["invite_code"])
            denied = await client.post("/me/recovery-code", headers=bearer(blake_token))
            assert denied.status_code == 403
            rotated = await client.post("/me/recovery-code")
            assert rotated.status_code == 200
            assert set(rotated.json()) == {"recovery_code"}
            new = rotated.json()["recovery_code"]
            assert (await recover(client, admin["recovery_code"])).status_code == 401
            assert (await recover(client, new)).status_code == 200

    asyncio.run(scenario())


def test_recovery_needs_a_live_admin_and_a_failed_attempt_keeps_the_code(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            household = app.state.wegotchu.household
            person = admin["person_id"]
            for prop in ("has_agent", "admin"):
                await household.write(
                    f"MATCH (p:Person {{id: $id}}) SET p.{prop} = false", {"id": person}
                )
                denied = await recover(client, admin["recovery_code"])
                assert denied.status_code == 401
                assert denied.json() == {"detail": "invalid recovery code"}
                await household.write(
                    f"MATCH (p:Person {{id: $id}}) SET p.{prop} = true", {"id": person}
                )
            assert (await recover(client, admin["recovery_code"])).status_code == 200

    asyncio.run(scenario())


def test_an_empty_reset_voids_recovery_codes(tmp_path):
    async def scenario():
        async with running(tmp_path, allow_reset=True) as (app, client):
            code = (await client.post("/me/recovery-code")).json()["recovery_code"]
            reset = await client.post("/household/reset", params={"empty": 1})
            assert reset.status_code == 200, reset.text
            assert (await recover(client, code)).status_code == 401
            # The next household may reuse the person id, so the stored hash must be gone.
            left = await app.state.wegotchu.auth_actor.read(
                "MATCH (r:RecoveryCode) RETURN count(r) AS n"
            )
            assert left[0]["n"] == 0

    asyncio.run(scenario())


def test_recovery_code_console_prints_one_code_never_a_token(tmp_path):
    root = Path(__file__).resolve().parents[2]
    data = tmp_path / "data"
    command = [sys.executable, str(root / "tasks.py"), "recovery-code"]
    env = {**os.environ, "DATA_DIR": str(data)}

    async def first_run():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            refusal = await asyncio.to_thread(
                subprocess.run,
                command,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert refusal.returncode == 1 and "stop the server first" in refusal.stderr
            return admin

    admin = asyncio.run(first_run())
    result = subprocess.run(
        command, cwd=root, env=env, capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    printed = result.stdout.strip()
    code = printed.removeprefix("wegotchu recovery code: ")
    assert code.startswith("wgr_") and "wgt_" not in result.stdout
    snapshot = (data / "auth/graph.json").read_text(encoding="utf-8")
    assert code not in snapshot and digest(code) in snapshot
    assert digest(admin["recovery_code"]) not in snapshot

    async def second_run():
        async with empty_app(tmp_path) as (_app, client):
            assert (await recover(client, admin["recovery_code"])).status_code == 401
            response = await recover(client, code)
            assert (
                response.status_code == 200 and response.json()["person_id"] == (admin["person_id"])
            )

    asyncio.run(second_run())


# ---- daily budget ----------------------------------------------------------------------


def test_budget_fourth_call_raises_resets_on_the_household_day_and_reloads(tmp_path):
    async def scenario():
        store = StoreActor(tmp_path / "auth")
        try:
            await store.start()
            clock = Clock(datetime(2026, 12, 15, 7, 30, tzinfo=UTC))
            zone = ZoneInfo(ZONE)
            budget = DailyBudget(store, 3, lambda: zone, now=clock)
            log = CallLog(100, budget)
            for _ in range(3):
                log.reserve()
            with pytest.raises(DailyBudgetSpent) as error:
                log.reserve()
            assert isinstance(error.value, CallBudgetExceeded) and str(error.value) == SPENT
            assert log.count == 3
            status = budget.status()
            assert status["used"] == 3 and status["limit"] == 3
            assert datetime.fromisoformat(status["resets_at"]) == datetime(
                2026, 12, 15, 8, 0, tzinfo=UTC
            )
            await budget.persist()
            reloaded = DailyBudget(store, 3, lambda: zone, now=clock)
            await reloaded.load()
            assert reloaded.status()["used"] == 3
            # 08:30 UTC is 00:30 the next day at home: a new day, while the UTC date is unchanged.
            clock.at = datetime(2026, 12, 15, 8, 30, tzinfo=UTC)
            assert budget.status()["used"] == 0
            budget.take()
            assert budget.status()["used"] == 1
            clock.at = datetime(2026, 12, 15, 7, 30, tzinfo=UTC)
            assert reloaded.status()["used"] == 3
        finally:
            await store.close()

    asyncio.run(scenario())


def test_budget_zero_limit_never_blocks(tmp_path):
    async def scenario():
        store = StoreActor(tmp_path / "auth")
        try:
            await store.start()
            budget = DailyBudget(store, 0, lambda: ZoneInfo(ZONE), now=Clock(BASE))
            log = CallLog(1000, budget)
            for _ in range(500):
                log.reserve()
            assert budget.status()["used"] == 500 and budget.status()["limit"] == 0
        finally:
            await store.close()

    asyncio.run(scenario())


def test_get_llm_exempts_mock_and_keeps_the_budget_for_live_providers(tmp_path):
    async def scenario():
        store = StoreActor(tmp_path / "auth")
        try:
            await store.start()
            budget = DailyBudget(store, 3, lambda: ZoneInfo(ZONE), now=Clock(BASE))
            log = CallLog(10, budget)
            mock = get_llm(Settings(_env_file=None, llm_provider="mock"), log)
            assert log.budget is None and isinstance(mock, MockLLM)
            live = CallLog(10, budget)
            get_llm(Settings(_env_file=None, llm_provider="groq", groq_api_key="not-a-key"), live)
            assert live.budget is budget
        finally:
            await store.close()

    asyncio.run(scenario())


def fake_live_provider(monkeypatch):
    """A non-mock provider: the real call counting, with canned answers."""
    monkeypatch.setattr(routes, "get_llm", lambda settings, log: MockLLM(log))


async def usage(client):
    response = await client.get("/household/usage")
    assert response.status_code == 200, response.text
    return response.json()


def test_budget_blocks_runs_and_chat_with_429_and_survives_a_restart(tmp_path, monkeypatch):
    fake_live_provider(monkeypatch)

    async def scenario():
        async with running(tmp_path, llm_daily_calls=3) as (_app, client):
            started = await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            assert started.status_code == 202
            stream = await client.get(f"/runs/{started.json()['run_id']}/stream")
            assert SPENT in stream.text
            assert (await usage(client))["used"] == 3
            blocked = await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            assert blocked.status_code == 429 and blocked.json() == {"detail": SPENT}
            chat = await client.post("/chat", json={"text": "Who is picking up Sophie today?"})
            assert chat.status_code == 429 and chat.json() == {"detail": SPENT}
            assert (await usage(client))["used"] == 3

    asyncio.run(scenario())

    async def restarted():
        async with running(tmp_path, llm_daily_calls=3) as (_app, client):
            assert (await usage(client))["used"] == 3
            blocked = await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            assert blocked.status_code == 429

    asyncio.run(restarted())


def test_budget_count_is_persisted_after_a_chat_answer(tmp_path, monkeypatch):
    fake_live_provider(monkeypatch)

    async def scenario():
        async with running(tmp_path, llm_daily_calls=50) as (_app, client):
            response = await client.post("/chat", json={"text": "good morning everyone"})
            assert response.status_code == 200, response.text
            assert (await usage(client))["used"] == 1

    asyncio.run(scenario())
    snapshot = json.loads((tmp_path / "data/auth/graph.json").read_text(encoding="utf-8"))
    days = [n["properties"] for n in snapshot["nodes"] if "UsageDay" in n["labels"]]
    assert len(days) == 1 and days[0]["used"] == 1


def test_budget_resets_at_the_household_midnight_not_utc(tmp_path, monkeypatch):
    fake_live_provider(monkeypatch)

    async def scenario():
        async with running(tmp_path, llm_daily_calls=3) as (app, client):
            budget = app.state.wegotchu.budget
            clock = Clock(datetime(2026, 12, 15, 7, 30, tzinfo=UTC))
            budget.now = clock
            for _ in range(3):
                budget.take()
            status = await usage(client)
            assert status["used"] == 3
            assert datetime.fromisoformat(status["resets_at"]) == datetime(
                2026, 12, 15, 8, 0, tzinfo=UTC
            )
            assert (
                await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            ).status_code == 429
            clock.at = datetime(2026, 12, 15, 8, 30, tzinfo=UTC)
            assert (await usage(client))["used"] == 0
            started = await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            assert started.status_code == 202
            await client.get(f"/runs/{started.json()['run_id']}/stream")

    asyncio.run(scenario())


def test_budget_zero_never_blocks_a_run(tmp_path, monkeypatch):
    fake_live_provider(monkeypatch)

    async def scenario():
        async with running(tmp_path, llm_daily_calls=0) as (_app, client):
            _run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok", events[-1]
            status = await usage(client)
            assert status["limit"] == 0 and status["used"] > 3
            assert (
                await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            ).status_code in (202, 409)

    asyncio.run(scenario())


def test_mock_provider_never_counts_a_full_run(tmp_path):
    async def scenario():
        async with running(tmp_path, llm_daily_calls=3) as (_app, client):
            _run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok", events[-1]
            assert (await usage(client))["used"] == 0
            blocked = await client.post("/runs", json={"text": "Sarah's meeting runs till 18:30"})
            assert blocked.status_code == 202
            await client.get(f"/runs/{blocked.json()['run_id']}/stream")

    asyncio.run(scenario())


def test_usage_is_admin_only(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            assert (await client.get("/household/usage")).status_code == 200
            await use_member(app, client, "ellie")
            assert (await client.get("/household/usage")).status_code == 403
            assert (
                await client.get("/household/usage", headers={"Authorization": "Bearer x"})
            ).status_code == 401

    asyncio.run(scenario())


# ---- signed-out status and the setup link ----------------------------------------------


def test_auth_status_is_one_flag_and_names_nobody(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            before = await client.get("/auth/status")
            assert before.status_code == 200 and before.json() == {"household_ready": False}
            await setup_family(app, client, name="Zelda")
            client.headers.pop("Authorization")
            after = await client.get("/auth/status")
            assert after.json() == {"household_ready": True}
            for text in ("Zelda", "Our household", ZONE):
                assert text not in after.text

    asyncio.run(scenario())


def test_setup_code_is_printed_as_a_link_and_stays_hashed(tmp_path, capsys):
    async def scenario():
        async with empty_app(tmp_path, public_app_url="https://family.example/") as (
            _app,
            client,
        ):
            printed = capsys.readouterr().out
            match = re.search(
                r"https://family\.example/app/start#setup=(wgs_[A-Za-z0-9_-]+)", printed
            )
            assert match, printed
            code = match.group(1)
            assert "//app" not in printed
            response = await client.post(
                "/setup",
                json={
                    "setup_code": code,
                    "household_name": "Our household",
                    "timezone": ZONE,
                    "you": {"name": "Alice", "role": "parent", "can_drive": True},
                },
            )
            assert response.status_code == 200, response.text
            return code

    code = asyncio.run(scenario())
    snapshot = (tmp_path / "data/auth/graph.json").read_text(encoding="utf-8")
    assert code not in snapshot and digest(code) in snapshot
