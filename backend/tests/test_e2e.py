import asyncio

from backend.tests.test_api import parse_sse, running, use_member

DISRUPTION = "Sarah's weekly sync is running till 18:30"


async def run_to_done(client, text=DISRUPTION):
    started = await client.post("/runs", json={"text": text, "mode": "graph"})
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    stream = await client.get(f"/runs/{run_id}/stream")
    return run_id, parse_sse(stream.text)


async def approve_all(app, client, run_id):
    run = (await client.get(f"/runs/{run_id}")).json()
    plan = run["plans"][0]
    for person in plan["affected_people"]:
        # Approval is self-scoped; switch the real client token for each affected member.
        await use_member(app, client, person)
        response = await client.post(
            f"/plans/{plan['plan_id']}/approve", json={"person_id": person, "decision": "approve"}
        )
        assert response.status_code == 200, response.text
    return plan


def test_end_to_end_mock(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            run_id, events = await run_to_done(client)
            names = [name for name, _ in events]
            assert names[-1] == "done" and "error" not in names
            for expected in ("match", "hop", "message", "sandbox", "plans"):
                assert expected in names, names
            match = next(d for n, d in events if n == "match")
            assert match["title"] == "Weekly sync" and match["score"] > 0
            plans = next(d for n, d in events if n == "plans")["plans"]
            kinds = sorted(c["kind"] for c in plans[0]["changes"])
            assert kinds == ["move", "move", "reassign"]
            reassign = next(c for c in plans[0]["changes"] if c["kind"] == "reassign")
            assert reassign["to_person_id"] == "william"
            plan = await approve_all(_app, client, run_id)
            assert plan["plan_id"] == plans[0]["plan_id"]
            applied = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert applied.status_code == 200 and applied.json()["bookmark"].startswith("relate:")
            await use_member(_app, client, "william")
            ics = await client.get("/export/william.ics")
            assert ics.headers["content-type"].startswith("text/calendar")
            assert "DTSTART;TZID=America/Los_Angeles:20261215T163000" in ics.text
            why = await client.get(f"/runs/{run_id}/why/william")
            assert why.status_code == 200
            assert why.json()["path_text"] == "William did take Sophie school pickup."

    asyncio.run(scenario())


def test_late_subscriber_gets_stored_events(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            run_id, first = await run_to_done(client)
            again = parse_sse((await client.get(f"/runs/{run_id}/stream")).text)
            assert again == first and again[-1][0] == "done"

    asyncio.run(scenario())


def test_apply_conflicts(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _events = await run_to_done(client)
            run = (await client.get(f"/runs/{run_id}")).json()
            plan_id = run["plans"][0]["plan_id"]
            early = await client.post(f"/plans/{plan_id}/apply")
            assert early.status_code == 409
            # Emma has joined, so nobody else decides for her, an admin included (ADR-023)
            auth = app.state.wegotchu.auth
            await auth.join(await auth.create_invite("emma"))
            stranger = await client.post(
                f"/plans/{plan_id}/approve", json={"person_id": "emma", "decision": "approve"}
            )
            assert stranger.status_code == 403
            await approve_all(app, client, run_id)
            await app.state.wegotchu.household.write(
                "MATCH (c:Commitment {id: $id}) SET c.version = c.version + 1",
                {"id": "ellie-appointment@wegotchu|2026-12-15"},
            )
            late = await client.post(f"/plans/{plan_id}/apply")
            assert late.status_code == 409
            assert (
                late.json()["detail"]
                == "Something in the calendars changed since this plan was made. Ask wegotchu again."
            )

    asyncio.run(scenario())


def test_both_mode_reports_baseline_without_failing_graph_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            started = await client.post("/runs", json={"text": DISRUPTION})
            run_id = started.json()["run_id"]
            events = parse_sse((await client.get(f"/runs/{run_id}/stream")).text)
            names = [name for name, _ in events]
            assert names[-1] == "done" and "plans" in names and "error" not in names
            done = events[-1][1]
            assert done["status"] == "ok"
            assert done["baseline"]["status"] in {"ok", "skipped", "error"}

    asyncio.run(scenario())
