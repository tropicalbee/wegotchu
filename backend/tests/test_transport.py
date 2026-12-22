"""Transport hardening: invite expiry, access log, rate buckets, token age, HSTS, bind address."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest
from backend.app.api import onboarding_routes
from backend.app.auth.tokens import Unauthenticated
from backend.app.config import Settings
from backend.app.main import OAuthAccessFilter
from backend.tests.test_access import Clock
from backend.tests.test_api import running
from backend.tests.test_onboarding import add_adult, empty_app, join_invite, setup_family
from tasks import serve_kwargs

FIXED = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


async def count(actor, label):
    rows = await actor.read(f"MATCH (n:{label}) RETURN count(n) AS n")
    return rows[0]["n"]


async def household_nodes(app):
    rows = await app.state.wegotchu.household.read("MATCH (n) RETURN count(n) AS n")
    return rows[0]["n"]


def _as_dt(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


# ---- SEC-23: one source of truth for invite expiry --------------------------------------


def test_issue_invite_returns_the_stored_expiry(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            auth = app.state.wegotchu.auth
            auth.now = lambda: FIXED
            before = await count(auth.auth, "Invite")
            code, expires_at = await auth.issue_invite("william")
            assert code.startswith("wgi_") and expires_at == FIXED + timedelta(hours=24)
            rows = await auth.auth.read(
                "MATCH (i:Invite {person_id: 'william'}) RETURN i.expires_at AS e"
            )
            assert [_as_dt(r["e"]) for r in rows] == [expires_at]
            plain = await auth.create_invite("ellie")
            assert isinstance(plain, str) and plain.startswith("wgi_")
            rows = await auth.auth.read(
                "MATCH (i:Invite {person_id: 'ellie'}) RETURN i.expires_at AS e"
            )
            assert [_as_dt(r["e"]) for r in rows] == [FIXED + timedelta(hours=24)]
            assert await count(auth.auth, "Invite") == before + 2

    asyncio.run(scenario())


def test_issue_invite_refusals_write_no_invite(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            auth = app.state.wegotchu.auth
            before = await count(auth.auth, "Invite")
            with pytest.raises(ValueError):
                await auth.issue_invite("sophie")  # a dependent: no agent
            with pytest.raises(ValueError):
                await auth.issue_invite("william", ttl=timedelta(0))
            assert await count(auth.auth, "Invite") == before

    asyncio.run(scenario())


def test_invite_route_answers_the_stored_expiry_and_refusals_write_nothing(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            auth = app.state.wegotchu.auth
            blake = await add_adult(client)
            person = blake["person"]["id"]
            auth.now = lambda: FIXED
            response = await client.post("/household/invites", json={"person_id": person})
            assert response.status_code == 200, response.text
            body = response.json()
            expected = FIXED + timedelta(hours=24)
            assert body["expires_at"] == expected.isoformat()
            rows = await auth.auth.read(
                "MATCH (i:Invite {person_id: $p}) RETURN i.expires_at AS e", {"p": person}
            )
            assert expected in {_as_dt(r["e"]) for r in rows}
            admin_headers = dict(client.headers)
            token = await join_invite(client, body["code"])
            invites = await count(auth.auth, "Invite")
            denied = await client.post(
                "/household/invites",
                json={"person_id": person},
                headers={"Authorization": "Bearer " + token},
            )
            assert denied.status_code == 403
            client.headers.update(admin_headers)
            joined = await client.post("/household/invites", json={"person_id": person})
            assert joined.status_code == 409
            assert await count(auth.auth, "Invite") == invites

    asyncio.run(scenario())


# ---- SEC-20: viz tickets stay out of the access log -------------------------------------


def _logged(target):
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", target, "1.1", 200),
        None,
    )
    assert OAuthAccessFilter().filter(record)
    return record.args[2], record.getMessage()


@pytest.mark.parametrize(
    "target",
    ["/query/viz/AbC_dEf-123", "/query/viz/AbC_dEf-123?x=1", "/query/viz/AbC%5FdEf%2D123"],
)
def test_viz_ticket_paths_are_redacted(target):
    assert _logged(target)[0] == "/query/viz/[redacted]"


@pytest.mark.parametrize("target", ["/query/viz", "/query/vizz/x", "/healthz", "/query/viz/a/b"])
def test_other_paths_are_not_touched_by_the_viz_branch(target):
    assert _logged(target)[0] == target


def test_encoded_newline_in_a_ticket_is_never_decoded_into_the_log():
    target, message = _logged("/query/viz/ab%0AINFO:forged")
    assert target == "/query/viz/[redacted]" and "\n" not in message and "forged" not in message


def test_feed_paths_are_still_redacted():
    assert _logged("/calendar/wgf_x.ics")[0] == "/calendar/[redacted].ics"


def test_a_real_ticket_never_reaches_the_log(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            issued = await client.post(
                "/query/viz-ticket", json={"cypher": "MATCH (p:Person) RETURN p LIMIT 1"}
            )
            assert issued.status_code == 200, issued.text
            path = "/" + issued.json()["url"].split("//", 1)[1].split("/", 1)[1]
            ticket = path.rsplit("/", 1)[1]
            target, message = _logged(path)
            assert ticket not in target and ticket not in message

    asyncio.run(scenario())


# ---- SEC-15: separate buckets for join, recover and status ------------------------------

BAD_CODE = "wgr_" + "B" * 43


async def bad_join(client):
    return await client.post("/auth/join", json={"code": "wgi_" + "z" * 20})


async def bad_recover(client):
    return await client.post("/auth/recover", json={"recovery_code": BAD_CODE})


def test_exhausting_recover_leaves_join_and_status_usable(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            client.headers.pop("Authorization")
            tokens = await count(app.state.wegotchu.auth_actor, "Token")
            nodes = await household_nodes(app)
            for _ in range(10):
                assert (await bad_recover(client)).status_code == 401
            assert (await bad_recover(client)).status_code == 429
            assert (await bad_join(client)).status_code == 401
            assert (await client.get("/auth/status")).status_code == 200
            assert await count(app.state.wegotchu.auth_actor, "Token") == tokens
            assert await household_nodes(app) == nodes

    asyncio.run(scenario())


def test_exhausting_join_leaves_recover_and_status_usable(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            client.headers.pop("Authorization")
            for _ in range(10):
                assert (await bad_join(client)).status_code == 401
            assert (await bad_join(client)).status_code == 429
            assert (await bad_recover(client)).status_code == 401
            assert (await client.get("/auth/status")).status_code == 200

    asyncio.run(scenario())


def test_exhausting_status_leaves_join_and_recover_usable(tmp_path, monkeypatch):
    # More than the join limit (10), so a shared bucket would lock join out.
    monkeypatch.setattr(onboarding_routes, "STATUS_CALLS_PER_WINDOW", 12)

    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            client.headers.pop("Authorization")
            for _ in range(12):
                assert (await client.get("/auth/status")).status_code == 200
            limited = await client.get("/auth/status")
            assert limited.status_code == 429 and "retry-after" in limited.headers
            assert (await bad_join(client)).status_code == 401
            assert (await bad_recover(client)).status_code == 401

    asyncio.run(scenario())


def test_a_valid_invite_joins_while_recover_and_status_are_exhausted(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding_routes, "STATUS_CALLS_PER_WINDOW", 2)

    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            blake = await add_adult(client)
            client.headers.pop("Authorization")
            for _ in range(10):
                await bad_recover(client)
            for _ in range(3):
                await client.get("/auth/status")
            assert (await bad_recover(client)).status_code == 429
            assert (await client.get("/auth/status")).status_code == 429
            assert (await join_invite(client, blake["invite_code"])).startswith("wgt_")

    asyncio.run(scenario())


# ---- SEC-19 (a): absolute token lifetime ------------------------------------------------


async def token_rows(app, person):
    return await app.state.wegotchu.auth_actor.read(
        "MATCH (t:Token {person_id: $p}) RETURN t.expires_at AS expires_at, "
        "t.revoked_at AS revoked_at, t.last_used_at AS last_used_at, "
        "t.refreshed_at AS refreshed_at, t.created_at AS created_at",
        {"p": person},
    )


def test_a_token_used_monthly_dies_at_the_absolute_limit(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            clock = Clock(FIXED)
            auth = app.state.wegotchu.auth
            auth.now = clock
            admin, _ = await setup_family(app, client)
            token, person = admin["token"], admin["person_id"]
            for day in range(30, 361, 30):
                clock.at = FIXED + timedelta(days=day)
                assert (await auth.authenticate(token)).person_id == person
            (row,) = await token_rows(app, person)
            assert _as_dt(row["expires_at"]) <= FIXED + timedelta(days=365)
            clock.at = FIXED + timedelta(days=364)
            assert (await auth.authenticate(token)).person_id == person
            before = await token_rows(app, person)
            clock.at = FIXED + timedelta(days=366)
            with pytest.raises(Unauthenticated):
                await auth.authenticate(token)
            assert await token_rows(app, person) == before
            assert before[0]["revoked_at"] is None

    asyncio.run(scenario())


def test_a_legacy_token_with_a_far_expiry_still_ages_out(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            clock = Clock(FIXED)
            auth = app.state.wegotchu.auth
            auth.now = clock
            admin, _ = await setup_family(app, client)
            token, person = admin["token"], admin["person_id"]
            clock.at = FIXED + timedelta(days=80)
            assert (await auth.authenticate(token)).person_id == person
            assert person in await auth.signed_in_ids()
            await auth.auth.write(
                "MATCH (t:Token {person_id: $p}) SET t.expires_at = $e",
                {"p": person, "e": FIXED + timedelta(days=500)},
            )
            clock.at = FIXED + timedelta(days=366)
            before = await token_rows(app, person)
            with pytest.raises(Unauthenticated):
                await auth.authenticate(token)
            assert await token_rows(app, person) == before
            assert before[0]["revoked_at"] is None
            assert await auth.signed_in_ids() == set()
            assert await auth.list_devices(person, token) == []

    asyncio.run(scenario())


def test_a_small_absolute_limit_applies_and_recovery_mints_a_fresh_token(tmp_path, monkeypatch):
    from backend.app.auth import tokens

    monkeypatch.setattr(tokens, "TOKEN_ABSOLUTE_DAYS", 10)

    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            clock = Clock(FIXED)
            auth = app.state.wegotchu.auth
            auth.now = clock
            admin, _ = await setup_family(app, client)
            clock.at = FIXED + timedelta(days=9)
            assert (await auth.authenticate(admin["token"])).person_id == admin["person_id"]
            clock.at = FIXED + timedelta(days=11)
            with pytest.raises(Unauthenticated):
                await auth.authenticate(admin["token"])
            member, fresh, _code = await auth.recover(admin["recovery_code"])
            assert (await auth.authenticate(fresh)).person_id == member.person_id

    asyncio.run(scenario())


# ---- SEC-19 (b): HSTS --------------------------------------------------------------------

HSTS = "strict-transport-security"


def test_hsts_is_sent_once_on_every_response_when_the_public_url_is_https(tmp_path):
    async def scenario():
        async with empty_app(tmp_path, public_base_url="https://family.example") as (app, client):
            await setup_family(app, client)
            for path in ("/healthz", "/no-such-route", "/me"):
                response = await client.get(path)
                assert response.headers.get_list(HSTS) == ["max-age=15552000"], path
                assert response.headers["x-content-type-options"] == "nosniff"

    asyncio.run(scenario())


def test_no_hsts_header_on_the_default_http_url(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            for path in ("/healthz", "/no-such-route", "/me"):
                response = await client.get(path)
                assert HSTS not in response.headers, path
                assert response.headers["x-content-type-options"] == "nosniff"

    asyncio.run(scenario())


# ---- SEC-19 (c): bind address ------------------------------------------------------------


def test_serve_kwargs_default_and_override(monkeypatch):
    assert serve_kwargs(Settings(_env_file=None)) == {
        "host": "0.0.0.0",
        "port": 8000,
        "proxy_headers": False,
        "timeout_graceful_shutdown": 20,
    }
    custom = serve_kwargs(Settings(_env_file=None, bind_host="127.0.0.1", port=9001))
    assert custom == {
        "host": "127.0.0.1",
        "port": 9001,
        "proxy_headers": False,
        "timeout_graceful_shutdown": 20,
    }
    monkeypatch.setenv("BIND_HOST", "127.0.0.1")
    assert Settings(_env_file=None).bind_host == "127.0.0.1"


def test_an_aged_out_legacy_token_is_not_live_so_the_invite_route_does_not_refuse(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            clock = Clock(FIXED)
            auth = app.state.wegotchu.auth
            auth.now = clock
            admin, _ = await setup_family(app, client)
            person = admin["person_id"]
            assert await auth.has_live_token(person)
            await auth.auth.write(
                "MATCH (t:Token {person_id: $p}) SET t.expires_at = $e",
                {"p": person, "e": FIXED + timedelta(days=500)},
            )
            clock.at = FIXED + timedelta(days=366)
            assert not await auth.has_live_token(person)
            invites = await count(auth.auth, "Invite")
            fresh = await auth.create_invite(person)
            assert fresh.startswith("wgi_") and await count(auth.auth, "Invite") == invites + 1

    asyncio.run(scenario())
