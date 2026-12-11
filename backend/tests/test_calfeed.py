import asyncio
import json
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done
from icalendar import Calendar


def test_feed_lifecycle_and_privacy(tmp_path):
    async def scenario():
        async with running(tmp_path, public_base_url="https://example.test/base/") as (app, client):
            await use_member(app, client, "ellie")
            bearer = client.headers["Authorization"].split()[1]
            created = await client.post("/me/calendar-feed")
            assert created.status_code == 201
            urls = created.json()
            path = urlsplit(urls["url"]).path.removeprefix("/base")
            assert urls["webcal_url"] == urls["url"].replace("https://", "webcal://")
            assert parse_qs(urlsplit(urls["google_url"]).query)["cid"] == [urls["webcal_url"]]
            token = path.rsplit("/", 1)[1][:-4]
            await app.state.wegotchu.auth_actor.flush()
            snapshot = (tmp_path / "data" / "auth" / "graph.json").read_text()
            assert token not in snapshot
            client.headers.pop("Authorization")
            response = await client.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/calendar")
            assert response.headers["cache-control"] == "private, max-age=300"
            calendar = Calendar.from_ical(response.content)
            assert str(calendar["X-WR-CALNAME"]) == "wegotchu - Ellie"
            assert calendar.decoded("REFRESH-INTERVAL").total_seconds() == 3600
            assert "REFRESH-INTERVAL;VALUE=DURATION:PT1H" in response.text
            assert "X-PUBLISHED-TTL:PT1H" in response.text
            titles = {str(e["SUMMARY"]) for e in calendar.walk("VEVENT")}
            rows = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment) RETURN c.owner_id AS owner, c.title AS title"
            )
            assert titles == {r["title"] for r in rows if r["owner"] == "ellie"}
            assert not titles.intersection(r["title"] for r in rows if r["owner"] == "sarah")
            await use_member(app, client, "ellie")
            download = await client.get("/export/ellie.ics")
            assert "X-WR-CALNAME" not in download.text
            assert "REFRESH-INTERVAL" not in download.text
            assert "X-PUBLISHED-TTL" not in download.text
            assert (await client.get(f"/calendar/{bearer}.ics")).status_code == 404
            await use_member(app, client, "ellie")
            rotated = (await client.post("/me/calendar-feed")).json()["url"]
            new_path = urlsplit(rotated).path.removeprefix("/base")
            assert (await client.get(path)).json() == {"detail": "not found"}
            assert (await client.get(new_path)).status_code == 200
            assert (await client.delete("/me/calendar-feed")).status_code == 204
            assert (await client.delete("/me/calendar-feed")).status_code == 204
            assert (await client.get(new_path)).status_code == 404
            client.headers.pop("Authorization")
            assert (await client.post("/me/calendar-feed")).status_code == 401
            assert (await client.delete("/me/calendar-feed")).status_code == 401

    asyncio.run(scenario())


def test_feed_inactive_person(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "ellie")
            path = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path
            await app.state.wegotchu.household.write(
                "MATCH (p:Person {id: 'ellie'}) SET p.has_agent = false"
            )
            assert (await client.get(path)).status_code == 404

    asyncio.run(scenario())


def test_feed_rate_limit_includes_invalid(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "ellie")
            path = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path
            for _ in range(59):
                assert (await client.get("/calendar/invalid.ics")).status_code == 404
            assert (await client.get(path)).status_code == 200
            assert (await client.get(path)).status_code == 429

    asyncio.run(scenario())


def test_feed_reflects_applied_plan(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "ellie")
            path = urlsplit((await client.post("/me/calendar-feed")).json()["url"]).path

            def events(response):
                return {
                    str(e["UID"]): e.decoded("DTSTART")
                    for e in Calendar.from_ical(response.content).walk("VEVENT")
                }

            before = events(await client.get(path))
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            appointment = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.uid AS uid",
                {"id": "ellie-appointment@wegotchu|2026-12-15"},
            )
            changes = await app.state.wegotchu.household.read(
                "MATCH (:Plan {id: $plan})-[:HAS_CHANGE]->(c:Change {commitment_id: $id}) "
                "RETURN c.to_value AS value",
                {"plan": plan["plan_id"], "id": "ellie-appointment@wegotchu|2026-12-15"},
            )
            uid = appointment[0]["uid"]
            expected_start = datetime.fromisoformat(json.loads(changes[0]["value"])["new_start"])
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            after = events(await client.get(path))
            assert before.keys() == after.keys()
            assert before[uid] != expected_start
            assert after[uid] == expected_start

    asyncio.run(scenario())


def test_feed_access_log_redacts_token():
    import logging

    from backend.app.main import create_app

    create_app()
    logger = logging.getLogger("uvicorn.access")
    for target in (
        "/calendar/wgc_private-feed-secret.ics",
        "/calendar/%77gc_private-feed-secret.ics",
    ):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", target, "1.1", 200),
            None,
        )
        assert logger.filter(record)
        assert "private-feed-secret" not in record.getMessage()
        assert "/calendar/[redacted].ics" in record.getMessage()


def test_access_log_preserves_encoded_non_feed_path():
    import logging

    from backend.app.main import create_app

    create_app()
    logger = logging.getLogger("uvicorn.access")
    target = '/healthz%0AINFO:%20forged%0D%09"POST%20/plans/x/apply"'
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", target, "1.1", 200),
        None,
    )
    assert logger.filter(record)
    assert record.args[2] == target
    assert "\n" not in record.getMessage()
    assert "\r" not in record.getMessage()
    assert "\t" not in record.getMessage()


def test_access_log_redacts_encoded_credentials_without_decoding_controls():
    import logging

    from backend.app.main import create_app

    create_app()
    logger = logging.getLogger("uvicorn.access")
    for target in (
        "/inspect/%77gt_bearer-secret%0Aforged%0D%09",
        "/inspect/wgi_invite-secret?next=%0Aforged",
        "/calendar/%77gc_feed-secret.ics?next=%0Aforged",
    ):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", target, "1.1", 200),
            None,
        )
        assert logger.filter(record)
        rendered = record.getMessage()
        assert "secret" not in rendered
        assert "redacted" in rendered
        assert all(control not in rendered for control in ("\n", "\r", "\t"))
