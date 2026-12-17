import asyncio
import hashlib
import json
import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import pytest
from backend.app.agents.graph_builder import PendingStore, Proposal
from backend.app.agents.tools import CoordinatorTools
from backend.app.api.deps import RunRecord, RunRegistry
from backend.app.auth.tokens import Unauthenticated
from backend.app.graph.redact import strip_vectors
from backend.app.ingest.ics import export_calendar
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM
from backend.app.main import create_app
from backend.app.planning.apply import affected_people
from backend.app.ratelimit import RateLimited, RateLimiter, client_key
from backend.tests.test_api import parse_sse, running, use_member
from backend.tests.test_e2e import run_to_done
from backend.tests.test_onboarding import calendar_bytes, import_calendar
from icalendar import Calendar


def test_limiter_sliding_retry_eviction_and_buckets():
    clock = [0.0]
    limiter = RateLimiter(clock=lambda: clock[0], max_keys=3)
    limiter.hit("join", "a", limit=2, window_s=10)
    clock[0] = 1
    limiter.hit("join", "a", limit=2, window_s=10)
    clock[0] = 5
    with pytest.raises(RateLimited) as blocked:
        limiter.hit("join", "a", limit=2, window_s=10)
    assert blocked.value.retry_after_s == pytest.approx(5)
    clock[0] = 6
    with pytest.raises(RateLimited) as blocked_again:
        limiter.hit("join", "a", limit=2, window_s=10)
    assert blocked_again.value.retry_after_s == pytest.approx(4)
    clock[0] = 10.1
    limiter.hit("join", "a", limit=2, window_s=10)
    clock[0] = 11.1
    limiter.hit("join", "a", limit=2, window_s=10)
    # Rejected hits at 5 and 6 must not extend this key's window.
    limiter.hit("feed", "a", limit=1, window_s=10)
    for key, stamp in (("oldest", 20), ("middle", 21), ("newest", 22), ("fourth", 23)):
        clock[0] = stamp
        limiter.hit("bounded", key, limit=1, window_s=100)
    with pytest.raises(RateLimited):
        limiter.hit("bounded", "middle", limit=1, window_s=100)
    limiter.hit("bounded", "oldest", limit=1, window_s=100)
    # Re-inserting the evicted key consumes a slot and evicts the next oldest key.
    limiter.hit("bounded", "middle", limit=1, window_s=100)
    with pytest.raises(RateLimited):
        limiter.hit("bounded", "fourth", limit=1, window_s=100)


def test_client_key_respects_explicit_proxy_trust():
    request = SimpleNamespace(
        client=SimpleNamespace(host="10.0.0.7"), headers={"x-forwarded-for": "1.1.1.1, 9.9.9.9"}
    )
    assert client_key(request, trust_proxy=False) == "10.0.0.7"
    assert client_key(request, trust_proxy=True, hops=1) == "9.9.9.9"
    assert client_key(request, trust_proxy=True, hops=2) == "1.1.1.1"
    for header, hops in (("garbage", 1), ("1.1.1.1", 2), ("1.1.1.1, garbage", 1), ("", 1)):
        request.headers["x-forwarded-for"] = header
        assert client_key(request, trust_proxy=True, hops=hops) == "10.0.0.7"


def test_http_limits_retry_after_and_spoofed_headers(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_, client):
            for n in range(10):
                response = await client.post(
                    "/auth/join",
                    json={"code": "invalid"},
                    headers={"X-Forwarded-For": f"1.1.1.{n + 1}"},
                )
                assert response.status_code == 401
            join = await client.post(
                "/auth/join", json={"code": "invalid"}, headers={"X-Forwarded-For": "8.8.8.8"}
            )
            assert join.status_code == 429
            for _ in range(60):
                assert (await client.get("/calendar/invalid.ics")).status_code == 404
            feed = await client.get("/calendar/invalid.ics")
            assert feed.status_code == 429
            body = {"cypher": "MATCH (p:Person) RETURN p.id AS id LIMIT 1"}
            for _ in range(20):
                assert (await client.post("/query", json=body)).status_code == 200
            query = await client.post("/query", json=body)
            assert query.status_code == 429
            evidence = {}
            for name, response in (("join", join), ("feed", feed), ("query", query)):
                assert int(response.headers["retry-after"]) >= 1
                assert "too many requests" in response.json()["detail"]
                evidence[name] = {
                    "body": response.json(),
                    "retry_after": response.headers["retry-after"],
                }
            (tmp_path / "rate-evidence.json").write_text(json.dumps(evidence), encoding="utf-8")

    asyncio.run(scenario())


def test_run_registry_pending_bounds_and_graph_fallback(tmp_path):
    clock = [0.0]
    pending = PendingStore(clock=lambda: clock[0], ttl_s=3600, max_proposals=200)
    proposal = Proposal(
        kind="flexibility",
        from_id="event",
        props={"flexibility": "fixed"},
        confidence=1,
        reason="Scheduled meeting",
    )
    pending.set("first", [proposal] * 150)
    clock[0] = 1
    pending.set("second", [proposal] * 100)
    assert pending.get("first") == []
    assert len(pending.get("second")) == 100
    pending.set("second", [proposal] * 250)
    assert len(pending.get("second")) == 200
    pending.set("second", [proposal])
    assert len(pending.get("second")) == 1
    clock[0] = 3602
    assert pending.get("second") == [] and pending.as_dict() == {}
    with pytest.raises(KeyError):
        pending.selected("second", ["p0"])

    async def scenario():
        async with running(tmp_path) as (app, client):
            old_id, _ = await run_to_done(client)
            registry = app.state.wegotchu.runs
            assert isinstance(registry, RunRegistry)
            running_record = RunRecord("keep-running")
            registry[running_record.run_id] = running_record
            for n in range(60):
                record = RunRecord(f"finished-{n}", finished=True)
                registry[record.run_id] = record
            assert len(registry) <= 51 and registry["keep-running"] is running_record
            assert old_id not in registry
            old = await client.get(f"/runs/{old_id}")
            assert old.status_code == 200 and old.json()["plans"]
            evicted = await client.get(f"/runs/{old_id}/stream")
            assert evicted.status_code == 200
            assert [name for name, _ in parse_sse(evicted.text)] == ["done"]
            assert (await client.get("/runs/unknown-run/stream")).status_code == 404

    asyncio.run(scenario())


def test_token_expiry_sliding_single_write_and_legacy(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            auth = app.state.wegotchu.auth
            origin = datetime(2026, 1, 1, tzinfo=UTC)
            clock = [origin]
            auth.now = lambda: clock[0]

            async def issued():
                invite = await auth.create_invite("ellie")
                return (await auth.join(invite))[1]

            token_89, untouched, sliding = await issued(), await issued(), await issued()
            clock[0] = origin + timedelta(days=89)
            assert (await auth.authenticate(token_89)).person_id == "ellie"
            clock[0] = origin + timedelta(days=91)
            with pytest.raises(Unauthenticated, match="^unauthenticated$"):
                await auth.authenticate(untouched)
            client.headers["Authorization"] = "Bearer " + untouched
            assert (await client.get("/me")).status_code == 401
            clock[0] = origin + timedelta(days=80)
            original_write = auth.auth.write
            writes = []

            async def counted(*args, **kwargs):
                writes.append(args)
                return await original_write(*args, **kwargs)

            auth.auth.write = counted
            try:
                await auth.authenticate(sliding)
                assert len(writes) == 1

                async def token_times():
                    return (
                        await auth.auth.read(
                            "MATCH (t:Token {token_hash: $hash}) "
                            "RETURN t.expires_at AS expires_at, t.refreshed_at AS refreshed_at, "
                            "t.last_used_at AS last_used_at",
                            {"hash": hashlib.sha256(sliding.encode()).hexdigest()},
                        )
                    )[0]

                expected_refresh = origin + timedelta(days=80)
                expected_expiry = origin + timedelta(days=170)
                assert await token_times() == {
                    "expires_at": expected_expiry,
                    "refreshed_at": expected_refresh,
                    "last_used_at": expected_refresh,
                }
                clock[0] = expected_refresh + timedelta(minutes=30)
                await auth.authenticate(sliding)
                assert len(writes) == 1
                assert await token_times() == {
                    "expires_at": expected_expiry,
                    "refreshed_at": expected_refresh,
                    "last_used_at": expected_refresh,
                }
                clock[0] = expected_refresh + timedelta(hours=5)
                await auth.authenticate(sliding)
                assert len(writes) == 2
                assert await token_times() == {
                    "expires_at": expected_expiry,
                    "refreshed_at": expected_refresh,
                    "last_used_at": expected_refresh + timedelta(hours=5),
                }
            finally:
                auth.auth.write = original_write
            clock[0] = origin + timedelta(days=120)
            assert (await auth.authenticate(sliding)).person_id == "ellie"
            for suffix in ("valid", "expired"):
                token = "wgt_legacy_" + suffix
                await auth.auth.write(
                    "CREATE (:Token {id: $id, person_id: 'ellie', token_hash: $hash, created_at: $created, revoked_at: NULL})",
                    {
                        "id": "legacy-" + suffix,
                        "hash": hashlib.sha256(token.encode()).hexdigest(),
                        "created": origin,
                    },
                )
            clock[0] = origin + timedelta(days=89)
            assert (await auth.authenticate("wgt_legacy_valid")).person_id == "ellie"
            clock[0] = origin + timedelta(days=91)
            with pytest.raises(Unauthenticated, match="^unauthenticated$"):
                await auth.authenticate("wgt_legacy_expired")

    asyncio.run(scenario())


def test_admin_revoke_tokens_feed_and_logout(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            admin = client.headers["Authorization"]
            tokens = []
            for _ in range(2):
                code = await app.state.wegotchu.auth.create_invite("ellie")
                tokens.append((await app.state.wegotchu.auth.join(code))[1])
            client.headers["Authorization"] = "Bearer " + tokens[0]
            feed = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path
            assert (await client.post("/household/people/sarah/revoke-tokens")).status_code == 403
            client.headers["Authorization"] = admin
            assert (await client.post("/household/people/missing/revoke-tokens")).status_code == 404
            revoked = await client.post("/household/people/ellie/revoke-tokens")
            assert revoked.status_code == 200 and revoked.json() == {"revoked": 2}
            for token in tokens:
                client.headers["Authorization"] = "Bearer " + token
                assert (await client.get("/me")).status_code == 401
            assert (await client.get(feed)).status_code == 404
            client.headers["Authorization"] = admin
            assert (await client.post("/auth/logout")).status_code == 204
            assert (await client.get("/me")).status_code == 401

    asyncio.run(scenario())


def test_vector_redaction_and_hybrid_retrieval(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            evidence = None
            for cypher in (
                "MATCH (c:Commitment) RETURN c.emb LIMIT 1",
                "MATCH (c:Commitment) RETURN c.emb AS v LIMIT 1",
            ):
                response = await client.post("/query", json={"cypher": cypher})
                assert response.status_code == 200
                body = response.json()
                assert body["vectors_hidden"] is True
                assert list(body["rows"][0].values()) == ["<vector hidden>"]
                evidence = body
                tools = CoordinatorTools(
                    app.state.wegotchu.household,
                    {},
                    {},
                    app.state.wegotchu.embedder,
                    MockLLM(CallLog(20)),
                    date(2026, 12, 15),
                    "redaction-probe",
                )
                tool = await tools.read_graph(cypher, {})
                assert isinstance(tool, list)
                assert list(tool[0].values()) == ["<vector hidden>"]
            rows, hidden = strip_vectors(
                [{"aliased": [0.1] * 32, "nested": {"title_sealed": "sealed-value"}}]
            )
            assert hidden is True and rows == [
                {"aliased": "<vector hidden>", "nested": {"title_sealed": "<vector hidden>"}}
            ]
            (tmp_path / "query-evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
            run_id, events = await run_to_done(client)
            match = next(data for kind, data in events if kind == "match")
            assert match["title"] == "Weekly sync" and match["owner_id"] == "sarah"
            assert run_id and events[-1][1]["status"] == "ok"

    asyncio.run(scenario())


def test_access_log_redacts_all_credential_kinds(caplog):
    create_app()
    logger = logging.getLogger("uvicorn.access")
    caplog.set_level(logging.INFO, logger="uvicorn.access")
    secrets = ("wgc_feed-secret", "wgt_bearer-secret", "wgi_invite-secret", "wgs_setup-secret")
    for secret in secrets:
        for value in (secret, quote(secret, safe="").replace("w", "%77", 1)):
            logger.info(
                '%s - "%s %s HTTP/%s" %d', "127.0.0.1", "GET", "/inspect/" + value, "1.1", 200
            )
    assert all(secret not in caplog.text for secret in secrets)
    assert "<redacted>" in caplog.text


def test_inbox_one_plan_read_and_membership_matches_apply(tmp_path):
    from backend.app.api import routes

    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            run = (await client.get(f"/runs/{run_id}")).json()
            chosen = next(p for p in run["plans"] if p["valid"] and not p["rejected_for"])
            excluded = {p["plan_id"] for p in run["plans"] if not p["valid"] or p["rejected_for"]}
            household = app.state.wegotchu.household
            original = household.read
            captured = []

            async def counted(cypher, *args, **kwargs):
                rows = await original(cypher, *args, **kwargs)
                if ":Plan" in cypher:
                    captured.append(rows)
                return rows

            for person in ("william", "ellie", "sarah", "emma"):
                await use_member(app, client, person)
                captured.clear()
                household.read = counted
                try:
                    response = await client.get("/me/inbox")
                finally:
                    household.read = original
                assert response.status_code == 200 and len(captured) == 1
                items = response.json()["items"]
                assert all(item["plan_id"] not in excluded for item in items)
                assert any(item["plan_id"] == chosen["plan_id"] for item in items) is (
                    person in chosen["affected_people"]
                )
                for row in captured[0]:
                    expected = await affected_people(household, row["plan_id"])
                    assert set(routes.affected_from_rows(row)) == set(expected)

    asyncio.run(scenario())


def test_busy_only_titles_exports_visibility_and_reimport(tmp_path, monkeypatch):
    from backend.app.agents.baseline import flat_calendar_text, load_day_rows
    from backend.app.api import routes

    async def scenario():
        logs = []
        original_llm = routes.get_llm

        def recorded(settings, log):
            logs.append(log)
            return original_llm(settings, log)

        monkeypatch.setattr(routes, "get_llm", recorded)
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            state = app.state.wegotchu
            household = state.household
            busy_id = "emma-busy@wegotchu|2026-12-17"
            stored = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.title_sealed AS sealed",
                {"id": busy_id},
            )
            assert stored and stored[0]["title"] == "Busy"
            assert stored[0]["sealed"].startswith("wgs1:") and "Therapy" not in stored[0]["sealed"]
            public = await client.post(
                "/query",
                json={
                    "cypher": "MATCH (c:Commitment) RETURN c.title AS title, c.title_sealed AS title_sealed LIMIT 50"
                },
            )
            assert public.status_code == 200 and "Therapy" not in public.text
            assert "wgs1:" not in public.text
            sarah_graph = await client.get("/household/graph")
            assert "Therapy" not in sarah_graph.text
            assert (await client.get("/export/emma.ics")).status_code == 403
            foreign = await export_calendar(
                household, "emma", viewer_id="sarah", keys=state.onboarding.keys
            )
            busy = next(
                e
                for e in Calendar.from_ical(foreign).walk("VEVENT")
                if str(e["UID"]) == "emma-busy@wegotchu"
            )
            assert str(busy["SUMMARY"]) == "Busy" and "LOCATION" not in busy
            assert b"Therapy" not in foreign
            flat = flat_calendar_text(await load_day_rows(household, date(2026, 12, 17)))
            assert "Busy" in flat and "Therapy" not in flat
            run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok"
            run = (await client.get(f"/runs/{run_id}")).json()
            assert "Therapy" not in json.dumps(run["messages"])
            winner = next(p for p in run["plans"] if p["valid"] and not p["rejected_for"])
            assert any(
                c["kind"] == "move"
                and c["commitment_id"].startswith("ellie-appointment@")
                and "16:30" in c["new_start"]
                for c in winner["changes"]
            )
            prompts = [
                record.user
                for log in logs
                for record in log.records
                if record.agent == "coordinator"
            ]
            assert prompts and all("Therapy" not in prompt for prompt in prompts)
            await household.flush()
            assert "Therapy" not in (tmp_path / "data/household/graph.json").read_text(
                encoding="utf-8"
            )
            await use_member(app, client, "ellie")
            assert (
                await client.patch(f"/me/commitments/{busy_id}", json={"visibility": "shared"})
            ).status_code == 403
            await use_member(app, client, "emma")
            assert "Therapy" in (await client.get("/export/emma.ics")).text
            assert "Therapy" in (await client.get("/household/graph")).text
            feed = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path
            assert "Therapy" in (await client.get(feed)).text
            data = calendar_bytes(
                date(2026, 12, 15),
                [("emma-private@test", "Private appointment", "12:00", "12:30", "Home")],
            )
            await import_calendar(client, "emma", data)
            event_id = "emma-private@test|2026-12-15"
            original = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.emb AS emb, c.version AS version",
                {"id": event_id},
            )
            before_emb = json.dumps(original[0]["emb"], default=str)
            changed = await client.patch(
                f"/me/commitments/{event_id}", json={"visibility": "busy_only"}
            )
            assert changed.status_code == 200
            concealed = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.emb AS emb, c.version AS version",
                {"id": event_id},
            )
            assert (
                concealed[0]["title"] == "Busy" and concealed[0]["version"] > original[0]["version"]
            )
            assert json.dumps(concealed[0]["emb"], default=str) != before_emb
            await import_calendar(client, "emma", data)
            repeated = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.visibility AS visibility",
                {"id": event_id},
            )
            assert repeated == [{"title": "Busy", "visibility": "busy_only"}]
            restored = await client.patch(
                f"/me/commitments/{event_id}", json={"visibility": "shared"}
            )
            assert restored.status_code == 200
            rows = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.emb AS emb",
                {"id": event_id},
            )
            assert rows[0]["title"] == "Private appointment"
            assert json.dumps(rows[0]["emb"], default=str) == before_emb
            assert (
                await client.patch(f"/me/commitments/{event_id}", json={"visibility": "busy_only"})
            ).status_code == 200
            await import_calendar(
                client, "emma", data.replace(b"Private appointment", b"Updated private appointment")
            )
            refreshed = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.visibility AS visibility",
                {"id": event_id},
            )
            assert refreshed == [{"title": "Busy", "visibility": "busy_only"}]
            assert "Updated private appointment" in (await client.get("/export/emma.ics")).text

    asyncio.run(scenario())


def test_import_place_atomic_linking_and_security_headers(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            admin = client.headers["Authorization"]
            data = calendar_bytes(
                date(2026, 12, 15),
                [("new-place@test", "Community meeting", "08:00", "08:30", "Community Hall")],
            )
            await import_calendar(client, "sarah", data)
            household = app.state.wegotchu.household
            imported = await household.read(
                "MATCH (:Commitment {id: 'new-place@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert imported[0]["id"].startswith("import-")
            body = {"name": "community hall", "travel": [{"to_id": "home", "minutes": 15}]}
            await use_member(app, client, "ellie")
            assert (
                await client.post("/household/places/from-import", json=body)
            ).status_code == 404
            client.headers["Authorization"] = admin
            for travel in (
                [],
                [{"to_id": "missing", "minutes": 15}],
                [{"to_id": "home", "minutes": 0}],
                [{"to_id": "home", "minutes": 15}, {"to_id": "home", "minutes": 20}],
            ):
                response = await client.post(
                    "/household/places/from-import",
                    json={"name": "Community Hall", "travel": travel},
                )
                assert response.status_code == 422
            response = await client.post("/household/places/from-import", json=body)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["linked"] == 1 and result["travel"] == 1
            place_id = result["place_id"]
            linked = await household.read(
                "MATCH (:Commitment {id: 'new-place@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert linked == [{"id": place_id}]
            assert (
                await household.read(
                    "MATCH (l:Location {id: $id}) RETURN l.id AS id", {"id": imported[0]["id"]}
                )
                == []
            )
            travel = await household.read(
                "MATCH (a:Location)-[t:TRAVEL]->(b:Location) WHERE a.id = $id OR b.id = $id RETURN a.id AS a, b.id AS b, t.minutes AS minutes",
                {"id": place_id},
            )
            assert {(r["a"], r["b"], r["minutes"]) for r in travel} == {
                (place_id, "home", 15),
                ("home", place_id, 15),
            }
            assert (await client.post("/household/places/from-import", json=body)).status_code in (
                404,
                409,
            )
            await import_calendar(client, "sarah", data)
            repeated = await household.read(
                "MATCH (:Commitment {id: 'new-place@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert repeated == [{"id": place_id}]
            checklist = (await client.get("/household/checklist")).json()
            assert place_id not in {p["id"] for p in checklist["places_without_travel"]}
            for response in (
                await client.get("/me"),
                await client.get("/missing-route"),
                await client.post("/auth/join", json={"code": "invalid"}),
            ):
                assert response.headers["x-content-type-options"] == "nosniff"
                assert response.headers["referrer-policy"] == "no-referrer"
                assert response.headers["x-frame-options"] == "DENY"
            assert (await client.get("/me")).headers["cache-control"] == "no-store"
            auth_response = await client.post("/auth/join", json={"code": "invalid"})
            assert auth_response.headers["cache-control"] == "no-store"
            run_id, _ = await run_to_done(client)
            assert (await client.get(f"/runs/{run_id}")).headers["cache-control"] == "no-store"
            feed = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path
            assert "no-store" not in (await client.get(feed)).headers.get("cache-control", "")
            sent = asyncio.Queue()
            first = True

            async def receive():
                nonlocal first
                if first:
                    first = False
                    return {"type": "http.request", "body": b"", "more_body": False}
                await asyncio.Event().wait()

            async def send(message):
                await sent.put(message)

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/me/events",
                "raw_path": b"/me/events",
                "query_string": b"",
                "root_path": "",
                "headers": [(b"authorization", client.headers["Authorization"].encode())],
                "client": ("test", 1),
                "server": ("test", 80),
            }
            task = asyncio.create_task(app(scope, receive, send))
            try:
                started = await asyncio.wait_for(sent.get(), 3)
                assert started["status"] == 200
                headers = dict(started["headers"])
                assert headers[b"x-content-type-options"] == b"nosniff"
                assert headers[b"referrer-policy"] == b"no-referrer"
                assert headers[b"x-frame-options"] == b"DENY"
                assert headers[b"cache-control"] == b"no-store"
                while not app.state.wegotchu.notifier._subscribers:
                    await asyncio.sleep(0)
                app.state.wegotchu.notifier.publish(
                    None, {"kind": "run_started", "run_id": "hint", "plan_id": None}
                )
                event = await asyncio.wait_for(sent.get(), 3)
                assert b"run_started" in event["body"]
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

            shared_calendars = {}
            for person in ("william", "ellie"):
                await use_member(app, client, person)
                shared_calendars[person] = calendar_bytes(
                    date(2026, 12, 15),
                    [(f"shared-{person}@test", "Studio visit", "08:00", "08:30", "Shared Studio")],
                )
                await import_calendar(client, person, shared_calendars[person])
            placeholder = await household.read(
                "MATCH (:Commitment {id: 'shared-william@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert placeholder[0]["id"].startswith("import-")
            converted = await client.post(
                "/household/places/from-import",
                json={"name": "Shared Studio", "travel": [{"to_id": "home", "minutes": 10}]},
            )
            assert converted.status_code == 200, converted.text
            shared_place = converted.json()["place_id"]
            assert converted.json()["linked"] == 1
            foreign = await household.read(
                "MATCH (:Commitment {id: 'shared-william@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert foreign == placeholder
            await import_calendar(client, "ellie", shared_calendars["ellie"])
            repeated = await household.read(
                "MATCH (:Commitment {id: 'shared-ellie@test|2026-12-15'})-[:AT]->(l:Location) RETURN l.id AS id"
            )
            assert repeated == [{"id": shared_place}]

            prefixed = await client.post("/household/places", json={"name": "Import Studio"})
            assert prefixed.status_code == 201, prefixed.text
            prefixed_id = prefixed.json()["id"]
            assert not prefixed_id.startswith("import-")
            reserve_data = calendar_bytes(
                date(2026, 12, 15),
                [("prefix-place@test", "Workshop", "09:00", "09:30", "Workshop Hall")],
            )
            await import_calendar(client, "ellie", reserve_data)
            prefixed_destination = await client.post(
                "/household/places/from-import",
                json={"name": "Workshop Hall", "travel": [{"to_id": prefixed_id, "minutes": 5}]},
            )
            assert prefixed_destination.status_code == 200, prefixed_destination.text

    asyncio.run(scenario())
