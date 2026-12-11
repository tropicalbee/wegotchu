import asyncio
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done
from icalendar import Calendar

GOOGLE = {
    "google_client_id": "client-id",
    "google_client_secret": "client-secret",
    "google_redirect_uri": "http://test/google/callback",
    "frontend_url": "https://frontend.test",
}


class GoogleAPI:
    def __init__(self):
        self.calls = []
        self.events = {}
        self.fail = False

    def __call__(self, request):
        self.calls.append(request)
        if self.fail:
            return httpx.Response(500, json={"error": "upstream unavailable"})
        path = request.url.path
        if path == "/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "private-access-token",
                    "refresh_token": "private-refresh-token",
                },
            )
        if path == "/revoke":
            return httpx.Response(200)
        if path == "/calendar/v3/calendars":
            assert json.loads(request.content) == {"summary": "wegotchu"}
            return httpx.Response(200, json={"id": "secondary@google"})
        if request.method == "GET":
            uid = request.url.params["iCalUID"]
            return httpx.Response(
                200, json={"items": [self.events[uid]] if uid in self.events else []}
            )
        payload = json.loads(request.content)
        if request.method == "POST":
            assert path.endswith("/events/import")
            assert payload["iCalUID"] not in self.events
            self.events[payload["iCalUID"]] = {**payload, "id": str(len(self.events))}
        elif request.method == "PUT":
            assert payload["iCalUID"] in self.events
            self.events[payload["iCalUID"]].update(payload)
        else:
            raise AssertionError(f"unexpected Google request {request.method}")
        return httpx.Response(200, json=self.events[payload["iCalUID"]])


async def mock_google(app):
    google = app.state.wegotchu.google
    await google.client.aclose()
    api = GoogleAPI()
    google.client = httpx.AsyncClient(transport=httpx.MockTransport(api))
    return api


async def connect_ellie(app, client):
    await use_member(app, client, "ellie")
    response = await client.get("/google/connect")
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["auth_url"]).query)
    assert query["scope"] == ["https://www.googleapis.com/auth/calendar.app.created"]
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    assert query["redirect_uri"] == [GOOGLE["google_redirect_uri"]]
    state = query["state"][0]
    assert len(state) >= 43
    callback = await client.get("/google/callback", params={"code": "code", "state": state})
    assert callback.status_code == 302
    assert callback.headers["location"] == "https://frontend.test/app?google=connected"
    return state


async def finish_tasks(app):
    pending = list(app.state.wegotchu.tasks)
    if pending:
        await asyncio.gather(*pending)


def test_google_not_configured_and_auth(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_, client):
            assert (await client.get("/google/status")).json() == {
                "configured": False,
                "connected": False,
            }
            for method, path in (
                ("GET", "/google/connect"),
                ("GET", "/google/callback"),
                ("DELETE", "/google/connection"),
            ):
                response = await client.request(method, path)
                assert response.status_code == 404
                assert response.json() == {"detail": "google not configured"}
            client.headers.pop("Authorization")
            for method, path in (
                ("GET", "/google/connect"),
                ("GET", "/google/status"),
                ("DELETE", "/google/connection"),
            ):
                assert (await client.request(method, path)).status_code == 401

    asyncio.run(scenario())


def test_google_oauth_storage_state_and_disconnect(tmp_path):
    async def scenario():
        async with running(tmp_path, **GOOGLE) as (app, client):
            api = await mock_google(app)
            state = await connect_ellie(app, client)
            assert (await client.get("/google/status")).json() == {
                "configured": True,
                "connected": True,
            }
            link = await app.state.wegotchu.auth.google_link("ellie")
            assert link["calendar_id"] == "secondary@google"
            assert link["refresh_token_sealed"].startswith("wgs1:")
            await app.state.wegotchu.auth_actor.flush()
            snapshot = (tmp_path / "data/auth/graph.json").read_text()
            assert "private-refresh-token" not in snapshot
            assert "private-access-token" not in snapshot
            assert state not in snapshot
            before = len(api.calls)
            used = await client.get("/google/callback", params={"code": "code", "state": state})
            assert used.status_code == 302 and used.headers["location"].endswith("?google=error")
            assert len(api.calls) == before
            # A token from one member does not expose another member's link.
            await use_member(app, client, "sarah")
            assert (await client.get("/google/status")).json()["connected"] is False
            await use_member(app, client, "ellie")
            assert (await client.delete("/google/connection")).status_code == 204
            revoke = [r for r in api.calls if r.url.path == "/revoke"]
            assert len(revoke) == 1
            assert parse_qs(revoke[0].content.decode())["token"] == ["private-refresh-token"]
            assert (await client.get("/google/status")).json()["connected"] is False
            assert (await client.delete("/google/connection")).status_code == 204
            assert len([r for r in api.calls if r.url.path == "/revoke"]) == 1

    asyncio.run(scenario())


def test_google_expired_or_bad_state_and_missing_auth(tmp_path):
    async def scenario():
        async with running(tmp_path, **GOOGLE) as (app, client):
            api = await mock_google(app)
            response = await client.get("/google/connect")
            state = parse_qs(urlsplit(response.json()["auth_url"]).query)["state"][0]
            auth = app.state.wegotchu.auth
            original_now = auth.now
            auth.now = lambda: original_now() + timedelta(minutes=11)
            for value in (state, "unknown-state"):
                response = await client.get(
                    "/google/callback", params={"code": "code", "state": value}
                )
                assert response.status_code == 302
                assert response.headers["location"].endswith("?google=error")
            assert not api.calls
            client.headers.pop("Authorization")
            for method, path in (
                ("GET", "/google/connect"),
                ("GET", "/google/status"),
                ("DELETE", "/google/connection"),
            ):
                assert (await client.request(method, path)).status_code == 401

    asyncio.run(scenario())


def test_google_apply_sync_and_repeat_updates(tmp_path):
    async def scenario():
        async with running(tmp_path, **GOOGLE) as (app, client):
            api = await mock_google(app)
            await connect_ellie(app, client)
            before = Calendar.from_ical((await client.get("/export/ellie.ics")).content)
            before_starts = {
                str(e["UID"]): e.decoded("DTSTART").isoformat() for e in before.walk("VEVENT")
            }
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            await finish_tasks(app)
            await use_member(app, client, "ellie")
            exported = Calendar.from_ical((await client.get("/export/ellie.ics")).content)
            expected = {
                str(e["UID"]): e.decoded("DTSTART").isoformat() for e in exported.walk("VEVENT")
            }
            assert expected != before_starts
            imported = [r for r in api.calls if r.url.path.endswith("/events/import")]
            assert len(imported) == len(expected)
            assert {
                uid: event["start"]["dateTime"] for uid, event in api.events.items()
            } == expected
            await app.state.wegotchu.google.sync_person("ellie")
            assert len([r for r in api.calls if r.url.path.endswith("/events/import")]) == len(
                expected
            )
            assert len([r for r in api.calls if r.method == "PUT"]) == len(expected)

    asyncio.run(scenario())


def test_google_failure_keeps_apply_successful(tmp_path, caplog):
    async def scenario():
        async with running(tmp_path, **GOOGLE) as (app, client):
            api = await mock_google(app)
            await connect_ellie(app, client)
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            api.fail = True
            response = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert response.status_code == 200
            await finish_tasks(app)
            row = await app.state.wegotchu.household.read(
                "MATCH (p:Plan {id: $id}) RETURN p.applied AS applied", {"id": plan["plan_id"]}
            )
            assert row[0]["applied"] is True
            assert "Google calendar sync failed" in caplog.text
            assert (
                "private-refresh-token" not in caplog.text
                and "private-access-token" not in caplog.text
            )

    asyncio.run(scenario())


def test_oauth_access_log_redacts_credentials():
    import logging

    from backend.app.main import create_app

    create_app()
    logger = logging.getLogger("uvicorn.access")
    for path in ("/google/callback", "/google/callback/", "/%67oogle/callback"):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", path + "?code=secret-code&state=secret-state", "1.1", 302),
            None,
        )
        assert logger.filter(record)
        rendered = record.getMessage()
        assert "secret-code" not in rendered and "secret-state" not in rendered
        assert "/google/callback?[redacted]" in rendered
