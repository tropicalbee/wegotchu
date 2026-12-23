import asyncio
import json
import logging
import socket
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from backend.app.api.deps import RunRecord
from backend.app.config import CALENDAR_FETCH_MAX_BYTES
from backend.app.ingest.ics import expand_calendar
from backend.app.ingest.sources import calendar_sync_loop
from backend.app.net import (
    FetchError,
    check_public_address,
    fetch_calendar,
    normalize_calendar_url,
    resolve_public,
)
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import run_to_done
from backend.tests.test_onboarding import calendar_bytes, confirm_builder, empty_app, setup_family
from icalendar import Calendar, Event

URL = "https://calendar.example/private-feed-secret/calendar.ics"


async def public_resolver(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def test_public_addresses_normalization_and_mixed_dns():
    blocked = (
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
    )
    for address in blocked:
        with pytest.raises(FetchError) as caught:
            check_public_address(address)
        assert caught.value.code == "blocked"
    for address in (
        "93.184.216.34",
        "2606:4700::1111",
        "::ffff:93.184.216.34",
        "64:ff9b::5db8:d822",
    ):
        check_public_address(address)
    assert normalize_calendar_url("WEBCAL://calendar.example/p") == "https://calendar.example/p"
    for url in (
        "http://calendar.example/",
        "file:///etc/passwd",
        "ftp://h/p",
        "webcals://h/p",
        "https://user:password@h/p",
        "https://h/" + "a" * 2049,
    ):
        with pytest.raises(FetchError) as caught:
            normalize_calendar_url(url)
        assert caught.value.code == "scheme" and url not in str(caught.value)

    async def scenario():
        async def mixed(host, port, **kwargs):
            return await public_resolver(host, port) + [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))
            ]

        with pytest.raises(FetchError) as caught:
            await resolve_public("mixed.example", mixed)
        assert caught.value.code == "blocked"

    asyncio.run(scenario())


def test_fetch_redirects_pinning_and_rebinding():
    async def scenario():
        calls = []

        async def rebinding(host, port, **kwargs):
            calls.append(host)
            ip = "93.184.216.34" if len(calls) == 1 else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

        def good(request):
            assert request.url.host == "93.184.216.34"
            assert request.headers["host"] == "calendar.example"
            assert request.extensions["sni_hostname"] == "calendar.example"
            assert "cookie" not in request.headers and "authorization" not in request.headers
            assert request.headers["user-agent"] == "wegotchu-calendar-sync"
            return httpx.Response(
                200, headers={"Content-Type": "text/calendar; charset=utf-8"}, content=b"calendar"
            )

        assert (
            await fetch_calendar(URL, transport=httpx.MockTransport(good), resolver=rebinding)
            == b"calendar"
        )
        assert calls == ["calendar.example"]
        redirect_hosts = []

        async def redirect_resolver(host, port, **kwargs):
            redirect_hosts.append(host)
            return await public_resolver(host, port, **kwargs)

        def public_redirect(request):
            assert "cookie" not in request.headers and "authorization" not in request.headers
            assert request.url.host == "93.184.216.34"
            if request.headers["host"] == "calendar.example" and request.url.path != "/feed":
                return httpx.Response(
                    302,
                    headers={
                        "location": "/feed",
                        "set-cookie": "secret=value; Path=/",
                    },
                )
            if request.headers["host"] == "calendar.example":
                return httpx.Response(302, headers={"location": "https://other.example/feed"})
            assert request.headers["host"] == request.extensions["sni_hostname"] == "other.example"
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"calendar")

        assert (
            await fetch_calendar(
                URL, transport=httpx.MockTransport(public_redirect), resolver=redirect_resolver
            )
            == b"calendar"
        )
        assert redirect_hosts == ["calendar.example", "calendar.example", "other.example"]
        for destination, expected in (
            ("https://127.0.0.1/x", "blocked"),
            ("https://internal.example/x", "blocked"),
            ("http://calendar.example/x", "scheme"),
        ):
            seen = []

            async def resolver(host, port, **kwargs):
                ip = "10.0.0.5" if host == "internal.example" else "93.184.216.34"
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

            def redirect(request, seen=seen, destination=destination):
                seen.append(request.url.host)
                return httpx.Response(
                    302, headers={"location": destination, "set-cookie": "secret=value"}
                )

            with pytest.raises(FetchError) as caught:
                await fetch_calendar(
                    URL, transport=httpx.MockTransport(redirect), resolver=resolver
                )
            assert caught.value.code == expected and seen == ["93.184.216.34"]
        requests = []

        def forever(request):
            requests.append(request)
            return httpx.Response(302, headers={"location": "/next"})

        with pytest.raises(FetchError) as caught:
            await fetch_calendar(
                URL, transport=httpx.MockTransport(forever), resolver=public_resolver
            )
        assert caught.value.code == "redirects" and len(requests) == 4

    asyncio.run(scenario())


def test_fetch_size_type_status_timeout_and_safe_errors():
    class Chunks(httpx.AsyncByteStream):
        def __init__(self):
            self.yielded = 0

        async def __aiter__(self):
            for _ in range(80):
                self.yielded += 65536
                yield b"x" * 65536

    async def scenario():
        for headers, code, max_bytes in (
            ({"content-type": "text/calendar"}, "too_large", CALENDAR_FETCH_MAX_BYTES + 65536),
            (
                {"content-type": "text/calendar", "content-length": str(5 * 1024 * 1024)},
                "too_large",
                0,
            ),
            ({"content-type": "text/html"}, "content_type", 0),
        ):
            stream = Chunks()
            transport = httpx.MockTransport(
                lambda request, headers=headers, stream=stream: httpx.Response(
                    200, headers=headers, stream=stream
                )
            )
            with pytest.raises(FetchError) as caught:
                await fetch_calendar(URL, transport=transport, resolver=public_resolver)
            assert caught.value.code == code and stream.yielded <= max_bytes
        with pytest.raises(FetchError) as caught:
            await fetch_calendar(
                URL,
                transport=httpx.MockTransport(lambda request: httpx.Response(401)),
                resolver=public_resolver,
            )
        assert caught.value.code == "status"
        for exception, code in (
            (httpx.ConnectError(URL), "network"),
            (httpx.ReadTimeout(URL), "timeout"),
        ):

            def fail(request, exception=exception):
                raise exception

            with pytest.raises(FetchError) as caught:
                await fetch_calendar(
                    URL, transport=httpx.MockTransport(fail), resolver=public_resolver
                )
            assert caught.value.code == code and "private-feed-secret" not in str(caught.value)

    asyncio.run(scenario())


def test_parser_optional_all_day_and_floating_zone():
    day = datetime(2026, 12, 15).date()
    calendar = Calendar()
    calendar.add("version", "2.0")
    all_day = Event()
    all_day.add("uid", "day")
    all_day.add("summary", "Holiday")
    all_day.add("dtstart", day)
    all_day.add("dtend", day + timedelta(days=1))
    calendar.add_component(all_day)
    data = calendar.to_ical()
    with pytest.raises(TypeError):
        expand_calendar(data, "alice", day)
    assert expand_calendar(data, "alice", day, skip_all_day=True) == []
    floating = Event()
    floating.add("uid", "floating")
    floating.add("summary", "Floating")
    floating.add("dtstart", datetime.combine(day, time(9)))
    floating.add("dtend", datetime.combine(day, time(10)))
    floating_calendar = Calendar()
    floating_calendar.add("version", "2.0")
    floating_calendar.add_component(floating)
    data = floating_calendar.to_ical()
    with pytest.raises(ValueError, match="timezone-aware"):
        expand_calendar(data, "alice", day)
    result = expand_calendar(
        data, "alice", day, default_tz=ZoneInfo("Asia/Kolkata"), skip_all_day=True
    )
    assert len(result) == 1
    assert result[0].start.hour == 9 and result[0].start.tzinfo.key == "Asia/Kolkata"


def test_link_routes_secrecy_sync_limits_disconnect_and_reset(tmp_path, caplog):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            sources = app.state.wegotchu.sources
            day = app.state.wegotchu.onboarding.household_day()
            data = calendar_bytes(day, [("linked@test", "Linked event", "09:00", "10:00", "Home")])
            requests = []

            def handler(request):
                requests.append(request)
                return httpx.Response(200, headers={"content-type": "text/calendar"}, content=data)

            async def fetched(url):
                return await fetch_calendar(
                    url, transport=httpx.MockTransport(handler), resolver=public_resolver
                )

            sources.fetch = fetched
            invalid = (
                "http://calendar.example/a",
                "file:///etc/passwd",
                "ftp://h/p",
                "https://u:p@h/p",
                "https://h/" + "x" * 2049,
            )
            for url in invalid:
                response = await client.put("/me/calendar-link", json={"url": url})
                assert response.status_code == 422 and url not in response.text
                assert await app.state.wegotchu.auth.calendar_link("sarah") is None
            # These invalid URLs consume the same member bucket as sync attempts.
            app.state.wegotchu.limiter = sources.limiter = type(sources.limiter)()
            response = await client.put("/me/calendar-link", json={"url": URL})
            assert response.status_code == 200 and response.json()["imported"] == 1
            assert not (tmp_path / "imports").exists()
            status = await client.get("/me/calendar-link")
            assert status.status_code == 200
            assert set(status.json()) == {"connected", "host", "last_synced_at", "last_error"}
            assert (
                status.json()["connected"] is True and status.json()["host"] == "calendar.example"
            )
            (tmp_path / "calendar-link-evidence.json").write_text(
                json.dumps(status.json()), encoding="utf-8"
            )
            for _ in range(10):
                await sources.sync_all()
            for _ in range(5):
                synced = await client.post("/me/calendar-link/sync")
                assert synced.status_code == 200
                assert URL not in synced.text
            assert (await client.post("/me/calendar-link/sync")).status_code == 429
            sources.limiter = type(sources.limiter)()

            async def broken(url):
                def fail(request):
                    raise httpx.ConnectError(url)

                return await fetch_calendar(
                    url, transport=httpx.MockTransport(fail), resolver=public_resolver
                )

            sources.fetch = broken
            failure = await client.post("/me/calendar-link/sync")
            assert failure.status_code == 502 and "private-feed-secret" not in failure.text
            status = await client.get("/me/calendar-link")
            assert status.json()["last_error"] == FetchError("network").message
            assert URL not in response.text + status.text
            await app.state.wegotchu.auth_actor.flush()
            stored = (tmp_path / "data/auth/graph.json").read_text(encoding="utf-8")
            assert "wgs1:" in stored and "private-feed-secret" not in stored and URL not in stored
            assert requests and "private-feed-secret" not in caplog.text
            assert (await client.delete("/me/calendar-link")).status_code == 204
            assert (await client.get("/me/calendar-link")).json()["connected"] is False
            assert (await client.post("/me/calendar-link/sync")).status_code == 404
            sources.fetch = fetched
            assert (await client.put("/me/calendar-link", json={"url": URL})).status_code == 200
            await app.state.wegotchu.auth.revoke_all()
            assert await app.state.wegotchu.auth.calendar_link("sarah") is None

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())


def test_link_replacement_preserves_privacy_edges_versions_and_other_sources(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            entries = [
                ("busy@test", "Private pickup", "09:00", "10:00", "Home"),
                ("steady@test", "Steady event", "11:00", "12:00", "Home"),
                ("removed@test", "Removed event", "13:00", "14:00", "Home"),
            ]
            feed = [calendar_bytes(day, entries)]

            async def fetch(url):
                return feed[0]

            state.sources.fetch = fetch
            created = await client.post(
                "/me/commitments",
                json={
                    "title": "Manual protected",
                    "start": f"{day}T07:00:00",
                    "end": f"{day}T08:00:00",
                },
            )
            assert created.status_code == 201
            manual_id = created.json()["commitments"][0]["id"]
            foreign = await state.household.read(
                "MATCH (c:Commitment {owner_id: 'william'}) RETURN c.id AS id, c.version AS version ORDER BY c.id"
            )
            assert (await client.put("/me/calendar-link", json={"url": URL})).status_code == 200
            busy_id = f"busy@test|{day}"
            await confirm_builder(client, "sarah")
            confirmed = await state.household.read(
                "MATCH (c:Commitment {id: $id})-[:REQUIRES]->(p:Person) RETURN p.id AS id",
                {"id": busy_id},
            )
            assert confirmed == [{"id": "sarah"}]
            assert (
                await client.patch(f"/me/commitments/{busy_id}", json={"visibility": "busy_only"})
            ).status_code == 200
            await state.household.write(
                "MATCH (c:Commitment {id: $id}) CREATE (m:SourceTestMarker {id: 'dropped-reference'})-[:ABOUT]->(c)",
                {"id": f"removed@test|{day}"},
            )
            before = await state.household.read(
                "MATCH (c:Commitment) WHERE c.id IN $ids RETURN c.id AS id, c.version AS version",
                {"ids": [busy_id, f"steady@test|{day}"]},
            )
            versions = {row["id"]: row["version"] for row in before}
            feed[0] = calendar_bytes(
                day,
                [
                    ("busy@test", "Private appointment changed", "09:30", "10:30", "School"),
                    entries[1],
                    ("added@test", "Added event", "15:00", "16:00", "Home"),
                ],
            )
            response = await client.post("/me/calendar-link/sync")
            assert response.status_code == 200 and response.json() == {
                "imported": 1,
                "updated": 1,
                "removed": 1,
                "unknown_locations": [],
                "all_day": 0,
            }
            rows = await state.household.read(
                "MATCH (c:Commitment {owner_id: 'sarah'}) RETURN c.id AS id, c.title AS title, c.title_sealed AS title_sealed, c.version AS version, c.source AS source"
            )
            by_id = {row["id"]: row for row in rows}
            assert f"removed@test|{day}" not in by_id and f"added@test|{day}" in by_id
            # A removed event is retired, not erased: the reference now points at a tombstone.
            dangling = await state.household.read(
                "MATCH (m:SourceTestMarker {id: 'dropped-reference'})-[:ABOUT]->(c) "
                "RETURN labels(c) AS labels"
            )
            assert dangling == [{"labels": ["RemovedCommitment"]}]
            assert by_id[busy_id]["title"] == "Busy"
            assert (
                state.onboarding.keys.unseal("sarah", by_id[busy_id]["title_sealed"])
                == "Private appointment changed"
            )
            assert by_id[busy_id]["version"] == versions[busy_id] + 1
            assert by_id[f"steady@test|{day}"]["version"] == versions[f"steady@test|{day}"]
            assert by_id[manual_id]["source"] == "manual"
            assert (
                await state.household.read(
                    "MATCH (c:Commitment {owner_id: 'william'}) RETURN c.id AS id, c.version AS version ORDER BY c.id"
                )
                == foreign
            )
            edges = await state.household.read(
                "MATCH (c:Commitment {id: $id})-[:REQUIRES]->(p:Person) RETURN p.id AS id",
                {"id": busy_id},
            )
            assert {row["id"] for row in edges} == {"sarah"}
            dependents = await state.household.read(
                "MATCH (c:Commitment {id: $id})-[:FOR]->(p:Person) RETURN p.id AS id",
                {"id": busy_id},
            )
            assert dependents == [{"id": "sophie"}]
            locations = await state.household.read(
                "MATCH (c:Commitment {id: $id})-[:AT]->(l:Location) RETURN l.id AS id",
                {"id": busy_id},
            )
            assert locations == [{"id": "school"}]
            upload = await client.post(
                "/household/import-ics",
                data={"person_id": "sarah"},
                files={"file": ("cal.ics", feed[0], "text/calendar")},
            )
            # The upload repeats the feed already applied by the preceding sync.
            assert upload.status_code == 200 and upload.json()["updated"] == 0
            assert set(upload.json()) == {
                "imported",
                "updated",
                "unknown_locations",
                "removed",
                "all_day",
            }
            after_upload = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.version AS version",
                {"id": f"steady@test|{day}"},
            )
            assert after_upload[0]["version"] == versions[f"steady@test|{day}"]
            manual_uid = manual_id.split("|")[0]
            feed[0] = calendar_bytes(
                day, [(manual_uid, "Must not overwrite", "07:00", "08:00", "Home")]
            )
            assert (await client.post("/me/calendar-link/sync")).status_code == 502
            protected = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.source AS source, c.title AS title",
                {"id": manual_id},
            )
            assert protected == [{"source": "manual", "title": "Manual protected"}]
            state.runs["pending"] = RunRecord("pending")
            assert (await client.post("/me/calendar-link/sync")).status_code == 409
            state.runs["pending"].finished = True

    asyncio.run(scenario())


def test_sync_all_isolation_running_guard_and_loop_cancellation(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            data = calendar_bytes(day, [("link@test", "Event", "09:00", "10:00", "Home")])
            keys = state.onboarding.keys
            await state.auth.save_calendar_link(
                "ellie", keys.seal("ellie", "https://bad.example/secret"), "bad.example"
            )
            await state.auth.save_calendar_link(
                "sarah", keys.seal("sarah", URL), "calendar.example"
            )
            fetched = []

            async def fetch(url):
                fetched.append(url)
                if "bad.example" in url:
                    raise FetchError("network") from None
                return data

            state.sources.fetch = fetch
            await state.sources.sync_all()
            assert len(fetched) == 2
            assert (await state.auth.calendar_link("ellie"))["last_error"] == FetchError(
                "network"
            ).message
            assert (await state.auth.calendar_link("sarah"))["last_error"] is None
            state.runs["running"] = RunRecord("running")
            await state.sources.sync_all()
            assert len(fetched) == 2
            state.runs["running"].finished = True
            rounds = []

            async def flaky():
                rounds.append(1)
                if len(rounds) == 1:
                    raise RuntimeError("private-feed-secret")

            async def sleep(seconds):
                assert 3600 <= seconds <= 3900
                if len(rounds) == 3:
                    raise asyncio.CancelledError

            with pytest.raises(asyncio.CancelledError):
                await calendar_sync_loop(SimpleNamespace(sync_all=flaky), sleep=sleep)
            assert len(rounds) == 3

    asyncio.run(scenario())


def test_manual_recurrence_scope_privacy_validation_and_limits(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            assert day.weekday() == 1
            spec = {
                "title": "Confidential flute lesson",
                "start": f"{day}T09:00:00",
                "end": f"{day}T10:00:00",
                "repeat": "weekdays",
                "place_id": "school",
                "for_person_id": "sophie",
                "visibility": "busy_only",
            }
            response = await client.post("/me/commitments", json=spec)
            assert response.status_code == 201, response.text
            created = response.json()["commitments"]
            assert len(created) == 5
            assert [datetime.fromisoformat(row["start"]).date() for row in created] == [
                day + timedelta(days=n) for n in (0, 1, 2, 3, 6)
            ]
            assert all(row["source"] == "manual" and row["requires"] == "driver" for row in created)
            (tmp_path / "manual-evidence.json").write_text(
                json.dumps(response.json()), encoding="utf-8"
            )
            ids = [row["id"] for row in created]
            vectors = await state.household.read(
                "MATCH (c:Commitment) WHERE c.id IN $ids RETURN c.emb AS emb", {"ids": ids}
            )
            assert len(vectors) == 5 and all(row["emb"] is not None for row in vectors)
            edges = await state.household.read(
                "MATCH (c:Commitment)-[:FOR]->(p:Person) WHERE c.id IN $ids RETURN p.id AS person",
                {"ids": ids},
            )
            assert len(edges) == 5 and all(row["person"] == "sophie" for row in edges)
            places = await state.household.read(
                "MATCH (c:Commitment)-[:AT]->(l:Location) WHERE c.id IN $ids RETURN l.id AS id",
                {"ids": ids},
            )
            assert len(places) == 5 and all(row["id"] == "school" for row in places)
            drivers = await state.household.read(
                "MATCH (c:Commitment)-[r:REQUIRES]->(p:Person) WHERE c.id IN $ids RETURN p.id AS id, r.capability AS capability",
                {"ids": ids},
            )
            assert len(drivers) == 5 and all(
                row == {"id": "sarah", "capability": "driver"} for row in drivers
            )
            own = (await client.get("/me/commitments")).json()["commitments"]
            assert {row["id"] for row in own} >= set(ids)
            assert all(row["title"] == spec["title"] for row in own if row["id"] in ids)
            await state.household.flush()
            stored = (tmp_path / "data/household/graph.json").read_text(encoding="utf-8")
            assert "wgs1:" in stored and spec["title"] not in stored
            await use_member(app, client, "ellie")
            unknown = await client.delete("/me/commitments/unknown")
            denied = await client.delete(f"/me/commitments/{ids[0]}")
            assert (
                unknown.status_code == denied.status_code == 404 and unknown.json() == denied.json()
            )
            assert spec["title"] not in (await client.get("/household/graph")).text
            assert spec["title"] not in (await client.get("/me/commitments")).text
            assert (
                spec["title"]
                not in (
                    await client.post(
                        "/query",
                        json={"cypher": "MATCH (c:Commitment) RETURN c.title AS title LIMIT 50"},
                    )
                ).text
            )
            no_drive = await client.post(
                "/me/commitments", json={**spec, "repeat": "none", "title": "Non-driver plan"}
            )
            assert (
                no_drive.status_code == 201
                and no_drive.json()["commitments"][0]["requires"] is None
            )
            imported = next(
                row["id"] for row in await state.sources.list_own("ellie") if row["source"] == "ics"
            )
            assert (await client.delete(f"/me/commitments/{imported}")).status_code == 404
            await use_member(app, client, "sarah")
            invalids = [
                {"for_person_id": "william"},
                {"end": f"{day}T08:00:00"},
                {"end": f"{day + timedelta(days=1)}T10:00:00"},
                {"start": f"{day}T09:00:00+00:00"},
                {"title": "bad\nsecret"},
                {"place_id": ["school"]},
                {"for_person_id": {}},
                {
                    "start": f"{day + timedelta(days=10)}T09:00:00",
                    "end": f"{day + timedelta(days=10)}T10:00:00",
                },
            ]
            await state.household.write(
                "CREATE (:Location {id: 'ellie-personal', name: 'Personal', owner_id: 'ellie'})"
            )
            invalids.append({"place_id": "ellie-personal"})
            for invalid in invalids:
                assert (
                    await client.post("/me/commitments", json={**spec, **invalid})
                ).status_code == 422
            weekly = await client.post("/me/commitments", json={**spec, "repeat": "weekly"})
            assert weekly.status_code == 201 and len(weekly.json()["commitments"]) == 1
            count = await state.household.read(
                "MATCH (c:Commitment {owner_id: 'sarah', source: 'manual'}) RETURN count(c) AS n"
            )
            # Bulk-create real rows to reach the cap without 94 HTTP operations.
            await state.household.write(
                "UNWIND $ids AS id CREATE (:Commitment {id: id, owner_id: 'sarah', source: 'manual'})",
                {"ids": [f"cap-{n}" for n in range(100 - count[0]["n"])]},
            )
            assert (
                await client.post("/me/commitments", json={**spec, "repeat": "none"})
            ).status_code == 409
            state.runs["pending"] = RunRecord("pending")
            assert (await client.delete(f"/me/commitments/{ids[0]}")).status_code == 409
            state.runs["pending"].finished = True
            assert (await client.delete(f"/me/commitments/{ids[0]}")).status_code == 204
            assert (await client.delete(f"/me/commitments/{ids[0]}")).status_code == 404

    asyncio.run(scenario())


def test_manual_checklist_and_source_equivalent_cascade(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            day = app.state.wegotchu.onboarding.household_day()
            person = (await client.get("/household/checklist")).json()["people"][0]
            assert person["has_calendar"] is False
            response = await client.post(
                "/me/commitments",
                json={
                    "title": "Morning plan",
                    "start": f"{day}T09:00:00",
                    "end": f"{day}T10:00:00",
                },
            )
            assert response.status_code == 201
            assert (await client.get("/household/checklist")).json()["people"][0][
                "has_calendar"
            ] is True
            await client.delete(f"/me/commitments/{response.json()['commitments'][0]['id']}")
            assert (await client.get("/household/checklist")).json()["people"][0][
                "has_calendar"
            ] is False
            data = calendar_bytes(
                day, [("link-checklist@test", "Linked plan", "11:00", "12:00", "Home")]
            )

            async def fetch(url):
                return data

            app.state.wegotchu.sources.fetch = fetch
            assert (await client.put("/me/calendar-link", json={"url": URL})).status_code == 200
            assert (await client.get("/household/checklist")).json()["people"][0][
                "has_calendar"
            ] is True
        async with running(tmp_path / "cascade", imports_dir=tmp_path / "imports") as (app, client):
            from backend.app.planning.cascade import find_cascade

            state = app.state.wegotchu
            day = state.onboarding.household_day()
            created = []
            for spec in (
                {
                    "title": "Extra meeting",
                    "start": f"{day}T15:00:00",
                    "end": f"{day}T17:00:00",
                    "place_id": "office",
                },
                {
                    "title": "Extra school pickup",
                    "start": f"{day}T17:30:00",
                    "end": f"{day}T17:45:00",
                    "place_id": "school",
                    "for_person_id": "sophie",
                },
            ):
                response = await client.post("/me/commitments", json=spec)
                assert response.status_code == 201
                created.append(response.json()["commitments"][0]["id"])
            # Use the same production Cypher cascade for imported and manual rows.
            imported = await state.household.read(
                "MATCH (c:Commitment {owner_id: 'sarah'}) WHERE c.title = 'Weekly sync' RETURN c.id AS id"
            )
            assert imported
            from backend.app.planning.models import PlanChange

            end = datetime.combine(day, time(18, 30), ZoneInfo("America/Los_Angeles"))
            manual = await find_cascade(
                state.household,
                [PlanChange(kind="extend", commitment_id=created[0], new_end=end)],
                day,
            )
            original = await find_cascade(
                state.household,
                [PlanChange(kind="extend", commitment_id=imported[0]["id"], new_end=end)],
                day,
            )
            manual_break = next(
                row
                for row in manual
                if row.commitment_id == created[1] and row.reason == "time_conflict"
            )
            original_break = next(
                row
                for row in original
                if row.commitment_id.startswith("sophie-pickup@") and row.reason == "time_conflict"
            )
            assert (manual_break.hop, manual_break.reason) == (
                original_break.hop,
                original_break.reason,
            )
            run_id, _ = await run_to_done(client, "Sarah's extra meeting is running till 18:30")
            run = (await client.get(f"/runs/{run_id}")).json()
            assert any(
                row["commitment_id"] == created[1]
                and row["hop"] == original_break.hop
                and row["reason"] == original_break.reason
                for row in run["breaks"]
            )

    asyncio.run(scenario())


def medicine_bytes(day, *hours):
    calendar = Calendar()
    calendar.add("version", "2.0")
    event = Event()
    event.add("uid", "med@test")
    event.add("summary", "Medicine")
    zone = ZoneInfo("America/Los_Angeles")
    event.add("dtstart", datetime.combine(day, time(hours[0]), zone))
    event.add("dtend", datetime.combine(day, time(hours[0], 30), zone))
    event.add("rrule", {"freq": "daily", "byhour": list(hours), "count": len(hours)})
    calendar.add_component(event)
    return calendar.to_ical()


def test_two_a_day_keeps_each_id_across_syncs(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            morning, afternoon = f"med@test|{day}", f"med@test|{day}|1500"

            async def sync(*times):
                return await state.sources.ingest(
                    "sarah", medicine_bytes(day, *times), replace=True, keep_copy=False
                )

            async def stored():
                rows = await state.household.read(
                    "MATCH (c:Commitment {uid: 'med@test'}) "
                    "RETURN c.id AS id, c.version AS version ORDER BY c.id"
                )
                return {row["id"]: row["version"] for row in rows}

            # A store written before this change holds only the bare id.
            assert (await sync(9))["imported"] == 1
            assert await stored() == {morning: 1}
            # A private constraint is kept by uid, so the uid must survive every sync below.
            notes = state.private["sarah"]
            await notes.write(
                "CREATE (:Constraint {id: 'sarah:med@test', commitment_uid: 'med@test', "
                "flexibility: 'fixed', alternatives_json: $alternatives, private_text: $text})",
                {"alternatives": notes.seal("[]"), "text": notes.seal("with food")},
            )

            async def constraint_reaches():
                kept = await notes.read(
                    "MATCH (c:Constraint {id: 'sarah:med@test'}) "
                    "RETURN c.commitment_uid AS uid, c.private_text AS text"
                )
                assert [row["text"] for row in kept] == ["with food"]
                rows = await state.household.read(
                    "MATCH (c:Commitment {uid: $uid}) RETURN c.id AS id ORDER BY c.id",
                    {"uid": kept[0]["uid"]},
                )
                return [row["id"] for row in rows]

            again = await sync(9)
            assert (again["imported"], again["updated"], again["removed"]) == (0, 0, 0)

            assert (await sync(9, 15))["imported"] == 1
            assert await stored() == {morning: 1, afternoon: 1}
            again = await sync(9, 15)
            assert (again["imported"], again["updated"], again["removed"]) == (0, 0, 0)

            exported = Calendar.from_ical((await client.get("/export/sarah.ics")).content)
            uids = sorted(
                str(event["UID"])
                for event in exported.walk("VEVENT")
                if str(event["UID"]).startswith("med@test")
            )
            assert uids == [f"med@test-{day}", f"med@test-{day}-1500"]

            private = await client.patch(
                f"/me/commitments/{afternoon}", json={"visibility": "busy_only"}
            )
            assert private.status_code == 200
            kept = (await stored())[afternoon]
            dropped = await sync(15)
            assert (dropped["imported"], dropped["updated"], dropped["removed"]) == (0, 0, 1)
            assert await stored() == {afternoon: kept}
            assert await constraint_reaches() == [afternoon]
            sealed = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.visibility AS v, c.title AS title",
                {"id": afternoon},
            )
            assert sealed == [{"v": "busy_only", "title": "Busy"}]

            # An earlier time added later does not take the id the 15:00 plan holds.
            assert (await sync(7, 15))["imported"] == 1
            assert await stored() == {morning: 1, afternoon: kept}
            assert (await sync(5, 7, 15))["imported"] == 1
            assert await stored() == {morning: 1, f"{morning}|0500": 1, afternoon: kept}
            assert await constraint_reaches() == [morning, f"{morning}|0500", afternoon]

    asyncio.run(scenario())
