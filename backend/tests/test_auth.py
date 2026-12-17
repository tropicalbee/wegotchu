"""S18 authentication contracts (kept strict for integration red checks)."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from backend.app.auth.tokens import AuthStore
from backend.app.config import Settings
from backend.app.main import create_app


def test_admin_cannot_reinvite_live_member(tmp_path):
    from backend.tests.test_api import running as api_running
    from backend.tests.test_api import use_member

    async def scenario():
        async with api_running(tmp_path) as (app, client):
            admin_headers = dict(client.headers)
            await use_member(app, client, "william")
            assert (await client.post("/me/device-link")).status_code == 200
            client.headers.update(admin_headers)
            auth = app.state.wegotchu.auth.auth
            query = "MATCH (i:Invite {person_id: 'william'}) RETURN i.id AS id ORDER BY i.id"
            before = await auth.read(query)
            response = await client.post("/household/invites", json={"person_id": "william"})
            assert response.status_code == 409
            assert (
                response.json()["detail"]
                == "already joined; use a device link or the recovery code"
            )
            assert await auth.read(query) == before
            new = await client.post("/household/invites", json={"person_id": "emma"})
            assert new.status_code == 200 and new.json()["code"].startswith("wgi_")
            revoked = await client.post("/household/people/william/revoke-tokens")
            assert revoked.status_code == 200
            assert (
                await client.post("/household/invites", json={"person_id": "william"})
            ).status_code == 200

    asyncio.run(scenario())


def settings(tmp_path, **extra):
    return Settings(
        data_dir=tmp_path / "data",
        imports_dir=tmp_path / "imports",
        embeddings="mock",
        _env_file=None,
        **extra,
    )


@asynccontextmanager
async def running(tmp_path, **extra):
    app = create_app(settings(tmp_path, **extra))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


async def invite(app, person="sarah"):
    return await app.state.wegotchu.auth.create_invite(person)


async def joined(app, client, person="sarah"):
    response = await client.post("/auth/join", json={"code": await invite(app, person)})
    assert response.status_code == 200
    return response.json()


def test_missing_malformed_and_revoked_tokens_are_401(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            for headers in (
                {},
                {"Authorization": "Bearer malformed"},
                {"Authorization": "Bearer wgt_unknown"},
            ):
                assert (await client.get("/me", headers=headers)).status_code == 401
                assert (
                    await client.post("/runs", headers=headers, json={"text": "late"})
                ).status_code == 401
            member = await joined(app, client)
            headers = {"Authorization": f"Bearer {member['token']}"}
            assert (await client.get("/me", headers=headers)).status_code == 200
            assert (await client.post("/auth/logout", headers=headers)).status_code == 204
            assert (await client.get("/me", headers=headers)).status_code == 401
            assert (
                await client.post("/runs", headers=headers, json={"text": "late"})
            ).status_code == 401
            assert (await client.get("/me", headers=headers)).headers[
                "www-authenticate"
            ] == "Bearer"

    asyncio.run(scenario())


def test_invite_single_use_concurrent_and_old_token_remains_valid(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            code = await invite(app)
            first, second = await asyncio.gather(
                client.post("/auth/join", json={"code": code}),
                client.post("/auth/join", json={"code": code}),
            )
            assert sorted((first.status_code, second.status_code)) == [200, 401]
            old = (first if first.status_code == 200 else second).json()["token"]
            new_code = await invite(app)
            newer = (await client.post("/auth/join", json={"code": new_code})).json()["token"]
            assert (
                await client.get("/me", headers={"Authorization": f"Bearer {old}"})
            ).status_code == 200
            assert (
                await client.get("/me", headers={"Authorization": f"Bearer {newer}"})
            ).status_code == 200
            assert (
                await client.post("/auth/logout", headers={"Authorization": f"Bearer {old}"})
            ).status_code == 204
            assert (
                await client.get("/me", headers={"Authorization": f"Bearer {newer}"})
            ).status_code == 200

    asyncio.run(scenario())


def test_cross_person_guards_and_admin_freshness(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            william = await joined(app, client, "william")
            ellie = await joined(app, client, "ellie")
            wh = {"Authorization": f"Bearer {william['token']}"}
            eh = {"Authorization": f"Bearer {ellie['token']}"}
            assert (
                await client.post("/household/invites", headers=eh, json={"person_id": "emma"})
            ).status_code == 403
            assert (await client.post("/builder/propose/emma", headers=wh)).status_code == 403
            await app.state.wegotchu.household.write(
                "MATCH (p:Person {id: 'william'}) SET p.admin = false"
            )
            assert (
                await client.post("/household/invites", headers=wh, json={"person_id": "emma"})
            ).status_code == 403
            assert (
                await client.post(
                    "/plans/p0/approve",
                    headers=wh,
                    json={"person_id": "ellie", "decision": "approve"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/builder/confirm",
                    headers=wh,
                    json={"person_id": "sarah", "proposal_ids": ["p0"]},
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/household/import-ics",
                    headers=wh,
                    data={"person_id": "emma"},
                    files={"file": ("x.ics", b"BEGIN:VCALENDAR\nEND:VCALENDAR", "text/calendar")},
                )
            ).status_code == 403

    asyncio.run(scenario())


def test_secrets_are_hashed_and_auth_is_not_household_graph(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            raw_code = await invite(app)
            joined_body = await client.post("/auth/join", json={"code": raw_code})
            raw_token = joined_body.json()["token"]
            await app.state.wegotchu.auth_actor.flush()
            auth_graph = (tmp_path / "data" / "auth" / "graph.json").read_text()
            assert raw_code not in auth_graph and raw_token not in auth_graph
            await app.state.wegotchu.household.flush()
            household_graph = (tmp_path / "data" / "household" / "graph.json").read_text()
            assert all(
                value not in household_graph
                for value in ("Token", "Invite", "token_hash", "code_hash", "wgi_", "wgt_")
            )
            assert all(value not in auth_graph for value in ("wgi_", "wgt_"))
            query = await client.post(
                "/query",
                json={"cypher": "MATCH (t:Token) RETURN t LIMIT 5"},
                headers={"Authorization": f"Bearer {joined_body.json()['token']}"},
            )
            assert query.status_code == 200 and query.json()["rows"] == []

    asyncio.run(scenario())


def test_join_rate_limit_and_query_tokens_rejected(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            for _ in range(10):
                assert (
                    await client.post("/auth/join", json={"code": "wgi_bad"})
                ).status_code == 401
            assert (await client.post("/auth/join", json={"code": "wgi_bad"})).status_code == 429
            assert (await client.get("/me?token=wgt_bad")).status_code == 401

    asyncio.run(scenario())


def test_authenticate_removed_person_is_unauthenticated(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            code = await invite(app)
            body = (await client.post("/auth/join", json={"code": code})).json()
            await app.state.wegotchu.household.write(
                "MATCH (p:Person {id: 'sarah'}) SET p.id = 'removed'"
            )
            assert (
                await client.get("/me", headers={"Authorization": f"Bearer {body['token']}"})
            ).status_code == 401

    asyncio.run(scenario())


def test_outsider_and_dependent_cannot_receive_invites(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            with pytest.raises(ValueError):
                await app.state.wegotchu.auth.create_invite("james")
            with pytest.raises(ValueError):
                await app.state.wegotchu.auth.create_invite("sophie")

    asyncio.run(scenario())


def test_expired_invite_is_rejected(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            clock = [datetime.now(UTC)]
            app.state.wegotchu.auth = AuthStore(
                app.state.wegotchu.auth_actor, app.state.wegotchu.household, now=lambda: clock[0]
            )
            code = await app.state.wegotchu.auth.create_invite("sarah", ttl=timedelta(days=1))
            clock[0] += timedelta(days=2)
            assert (await client.post("/auth/join", json={"code": code})).status_code == 401

    asyncio.run(scenario())


def test_export_scope(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            sarah = await joined(app, client, "sarah")
            william = await joined(app, client, "william")
            emma = await joined(app, client, "emma")
            sh = {"Authorization": f"Bearer {sarah['token']}"}
            wh = {"Authorization": f"Bearer {william['token']}"}
            eh = {"Authorization": f"Bearer {emma['token']}"}
            assert (await client.get("/export/sarah.ics", headers=sh)).status_code == 200
            assert (await client.get("/export/sophie.ics", headers=sh)).status_code == 200
            assert (await client.get("/export/ellie.ics", headers=sh)).status_code == 403
            assert (await client.get("/export/william.ics", headers=sh)).status_code == 403
            assert (await client.get("/export/ellie.ics", headers=wh)).status_code == 200
            assert (await client.get("/export/william.ics", headers=eh)).status_code == 403

    asyncio.run(scenario())


def test_approval_records_authenticated_person(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            member = await joined(app, client, "sarah")
            headers = {"Authorization": f"Bearer {member['token']}"}
            created = await client.post(
                "/runs",
                headers=headers,
                json={"text": "Sarah's weekly sync is running till 18:30", "mode": "graph"},
            )
            assert created.status_code == 202
            run_id = created.json()["run_id"]
            stream = await client.get(f"/runs/{run_id}/stream", headers=headers)
            assert stream.status_code == 200
            run = (await client.get(f"/runs/{run_id}", headers=headers)).json()
            plans = run.get("plans", [])
            assert plans
            plan_id = plans[0]["plan_id"]
            approved = await client.post(
                f"/plans/{plan_id}/approve",
                headers=headers,
                json={"person_id": "sarah", "decision": "approve"},
            )
            assert approved.status_code == 200
            # Ellie has joined, so nobody else decides for her, an admin included (ADR-023)
            await joined(app, client, "ellie")
            rogue = await client.post(
                f"/plans/{plan_id}/approve",
                headers=headers,
                json={"person_id": "ellie", "decision": "approve"},
            )
            assert rogue.status_code == 403
            rows = await app.state.wegotchu.household.read(
                "MATCH (a:Approval {person_id: 'sarah'}) RETURN a.person_id AS person_id"
            )
            assert rows and rows[-1]["person_id"] == "sarah"

    asyncio.run(scenario())
