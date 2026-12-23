"""S54: tombstones keep provenance, unplaced commitments stay visible, plans expire or cancel,
and a restart marks unfinished runs interrupted."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from backend.app.api import routes
from backend.app.graph.tombstone import tombstone_statements
from backend.app.planning.candidates import find_candidates
from backend.app.planning.cascade import find_cascade
from backend.app.planning.models import PlanChange
from backend.tests.test_api import parse_sse, running, use_member
from backend.tests.test_calsources import URL
from backend.tests.test_cascade import DAY, cid, when
from backend.tests.test_e2e import approve_all, run_to_done
from backend.tests.test_onboarding import calendar_bytes

NOW = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)
GYM = cid("emma-gym")


def PLAN_DAY_CLOCK():
    return NOW


def NEXT_DAY_CLOCK():
    return NOW + timedelta(days=1)


async def seed_drop_plan(household, *, plan="drop-plan", run="drop-run", commitment=GYM):
    """Write a run whose plan drops one commitment, the way write_run does."""
    rows = await household.read(
        "MATCH (c:Commitment {id: $id}) "
        "RETURN c.version AS version, c.owner_id AS owner_id, c.start AS start, c.end AS end",
        {"id": commitment},
    )
    await household.write(
        "MATCH (c:Commitment {id: $gym}) "
        "CREATE (r:Run {id: $run, mode: 'graph', started_at: datetime($now), "
        "llm_provider: 'mock', llm_model: 'mock'}) "
        "CREATE (p:Plan {id: $plan, score: 1.0, score_breakdown_json: '{}', valid: true}) "
        "CREATE (r)-[:PROPOSED]->(p) "
        "CREATE (p)-[:HAS_CHANGE]->(:Change {id: $change, kind: 'drop', commitment_id: $gym, "
        "from_value: $original, to_value: $to_value, version: $version}) "
        "CREATE (r)-[:BROKE {hop: 1, reason: 'time_conflict'}]->(c)",
        {
            "gym": commitment,
            "run": run,
            "plan": plan,
            "change": plan + "-change",
            "now": NOW.isoformat(),
            "original": json.dumps(rows[0], default=str),
            "to_value": PlanChange(kind="drop", commitment_id=commitment).model_dump_json(),
            "version": rows[0]["version"],
        },
    )


async def write_run_node(household, run_id, *, mode="graph", status=None, text="Test run"):
    await household.write(
        "CREATE (r:Run {id: $id, mode: $mode, started_at: datetime($now)}) "
        "CREATE (d:Disruption {id: $d, text: $text, reported_by: 'sarah', "
        "created_at: datetime($now)}) CREATE (r)-[:TRIGGERED_BY]->(d)",
        {"id": run_id, "mode": mode, "d": "d-" + run_id, "text": text, "now": NOW.isoformat()},
    )
    if status:
        await household.write(
            "MATCH (r:Run {id: $id}) SET r.status = $status", {"id": run_id, "status": status}
        )


# ---- SEC-16 -------------------------------------------------------------------------------


def test_tombstone_statements_empty_and_keeps_inbound_provenance(household_store):
    assert tombstone_statements([], NOW) == []

    async def scenario():
        actor = await household_store()
        try:
            await actor.write(
                "MATCH (c:Commitment {id: $id}) "
                "CREATE (:Run {id: 'r1'})-[:BROKE {hop: 1, reason: 'time_conflict'}]->(c) "
                "CREATE (:Disruption {id: 'd1'})-[:AFFECTS {kind: 'cancel'}]->(c) "
                "CREATE (:Message {id: 'm1'})-[:ABOUT]->(c)",
                {"id": GYM},
            )
            live_before = await actor.read(
                "MATCH (c:Commitment {id: $id})-[r:ATTENDS|AT]-() RETURN count(r) AS n", {"id": GYM}
            )
            assert live_before[0]["n"] == 2
            await actor.transaction(tombstone_statements([GYM], NOW, "plan-7"))
            assert await actor.read("MATCH (c:Commitment {id: $id}) RETURN c.id", {"id": GYM}) == []
            rows = await actor.read(
                "MATCH (c:RemovedCommitment {id: $id}) RETURN labels(c) AS labels, "
                "c.removed_by_plan AS plan, c.removed_at AS at, c.emb AS emb, c.title AS title, "
                "c.version AS version",
                {"id": GYM},
            )
            assert len(rows) == 1
            assert rows[0]["labels"] == ["RemovedCommitment"] and rows[0]["emb"] is None
            assert rows[0]["plan"] == "plan-7" and rows[0]["at"] is not None
            assert rows[0]["title"] == "Gym" and rows[0]["version"] == 1
            inbound = await actor.read(
                "MATCH (x)-[r:BROKE|AFFECTS|ABOUT]->(:RemovedCommitment {id: $id}) "
                "RETURN type(r) AS kind ORDER BY kind",
                {"id": GYM},
            )
            assert [row["kind"] for row in inbound] == ["ABOUT", "AFFECTS", "BROKE"]
            live = await actor.read(
                "MATCH (:RemovedCommitment {id: $id})-[r:ATTENDS|AT|REQUIRES|FOR|DEPENDS_ON]-() "
                "RETURN count(r) AS n",
                {"id": GYM},
            )
            assert live == [{"n": 0}]
            assert await actor.read(
                "MATCH (:Person)-[r:ATTENDS]->(:RemovedCommitment) RETURN count(r) AS n"
            ) == [{"n": 0}]
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_applied_drop_keeps_the_run_record_and_frees_the_calendar(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            await seed_drop_plan(household)
            await use_member(app, client, "emma")
            path = "/plans/drop-plan"
            assert (
                await client.post(
                    path + "/approve", json={"person_id": "emma", "decision": "approve"}
                )
            ).status_code == 200
            before = await find_candidates(household, cid("sophie-pickup"), "driver")
            assert cid("emma-gym") in next(c for c in before if c.person_id == "emma").conflicts
            assert (await client.post(path + "/apply")).status_code == 200
            assert (
                await household.read("MATCH (c:Commitment {id: $id}) RETURN c.id", {"id": GYM})
                == []
            )
            tomb = await household.read(
                "MATCH (c:RemovedCommitment {id: $id}) "
                "RETURN c.removed_by_plan AS plan, c.removed_at AS at, c.title AS title",
                {"id": GYM},
            )
            assert len(tomb) == 1 and tomb[0]["plan"] == "drop-plan" and tomb[0]["at"] is not None
            run = (await client.get("/runs/drop-run")).json()
            assert [(b["commitment_id"], b["title"], b.get("removed")) for b in run["breaks"]] == [
                (GYM, "Gym", True)
            ]
            card = (await client.get(path + "/card")).json()
            assert card["summary"] == "Gym is dropped" and card["applied"] is True
            export = (await client.get("/export/emma.ics")).text
            assert "SUMMARY:Gym" not in export
            after = await find_candidates(household, cid("sophie-pickup"), "driver")
            assert next(c for c in after if c.person_id == "emma").can_fulfil is True
            why = await client.get("/runs/drop-run/why/emma")
            assert why.status_code == 200

    asyncio.run(scenario())


def test_busy_only_tombstone_never_shows_the_real_title(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            household = app.state.wegotchu.household
            day = app.state.wegotchu.onboarding.household_day()
            secret = "Confidential flute lesson"
            created = await client.post(
                "/me/commitments",
                json={
                    "title": secret,
                    "start": f"{day}T07:00:00",
                    "end": f"{day}T08:00:00",
                    "repeat": "none",
                    "visibility": "busy_only",
                },
            )
            assert created.status_code == 201, created.text
            commitment = created.json()["commitments"][0]["id"]
            assert (await client.delete(f"/me/commitments/{commitment}")).status_code in (200, 204)
            found = await client.post(
                "/query",
                json={"cypher": "MATCH (c:RemovedCommitment) RETURN c.title AS title LIMIT 50"},
            )
            assert found.status_code == 200
            assert [row["title"] for row in found.json()["rows"]] == ["Busy"]
            assert secret not in found.text
            sealed = await household.read(
                "MATCH (c:RemovedCommitment {id: $id}) RETURN c.title_sealed AS sealed",
                {"id": commitment},
            )
            assert sealed[0]["sealed"] and secret not in sealed[0]["sealed"]

    asyncio.run(scenario())


def test_replace_sync_tombstones_stale_events_and_a_return_makes_a_new_live_node(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            entries = [
                ("steady@test", "Steady event", "11:00", "12:00", "Home"),
                ("removed@test", "Removed event", "13:00", "14:00", "Home"),
            ]
            feed = [calendar_bytes(day, entries)]

            async def fetch(url):
                return feed[0]

            state.sources.fetch = fetch
            assert (await client.put("/me/calendar-link", json={"url": URL})).status_code == 200
            steady, removed = f"steady@test|{day}", f"removed@test|{day}"
            await state.household.write(
                "MATCH (c:Commitment {id: $id}) CREATE (:Run {id: 'sync-run'})"
                "-[:BROKE {hop: 1, reason: 'time_conflict'}]->(c)",
                {"id": removed},
            )
            versions = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.version AS version", {"id": steady}
            )
            feed[0] = calendar_bytes(day, entries[:1])
            response = await client.post("/me/calendar-link/sync")
            assert response.status_code == 200 and response.json()["removed"] == 1
            assert (
                await state.household.read(
                    "MATCH (c:Commitment {id: $id}) RETURN c.id", {"id": removed}
                )
                == []
            )
            tomb = await state.household.read(
                "MATCH (:Run {id: 'sync-run'})-[:BROKE]->(c:RemovedCommitment {id: $id}) "
                "RETURN c.removed_by_plan AS plan, c.removed_at AS at",
                {"id": removed},
            )
            assert len(tomb) == 1 and tomb[0]["plan"] is None and tomb[0]["at"] is not None
            assert (
                await state.household.read(
                    "MATCH (c:Commitment {id: $id}) RETURN c.version AS version", {"id": steady}
                )
                == versions
            )
            first_removed_at = tomb[0]["at"]
            feed[0] = calendar_bytes(day, entries)
            assert (await client.post("/me/calendar-link/sync")).status_code == 200
            live = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.version AS version", {"id": removed}
            )
            assert live == [{"version": 1}]
            again = await state.household.read(
                "MATCH (c:RemovedCommitment {id: $id}) RETURN c.removed_at AS at", {"id": removed}
            )
            assert again == [{"at": first_removed_at}]

    asyncio.run(scenario())


def test_deleting_a_manual_commitment_keeps_the_runs_break_row(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            household = app.state.wegotchu.household
            day = app.state.wegotchu.onboarding.household_day()
            created = await client.post(
                "/me/commitments",
                json={
                    "title": "Manual errand",
                    "start": f"{day}T07:00:00",
                    "end": f"{day}T08:00:00",
                    "repeat": "none",
                },
            )
            commitment = created.json()["commitments"][0]["id"]
            await write_run_node(household, "manual-run")
            await household.write(
                "MATCH (r:Run {id: 'manual-run'}), (c:Commitment {id: $id}) "
                "CREATE (r)-[:BROKE {hop: 1, reason: 'time_conflict'}]->(c)",
                {"id": commitment},
            )
            await use_member(app, client, "william")
            nodes_before = await household.read("MATCH (n) RETURN count(n) AS n")
            denied = await client.delete(f"/me/commitments/{commitment}")
            assert denied.status_code == 404
            assert await household.read("MATCH (n) RETURN count(n) AS n") == nodes_before
            assert (
                await household.read(
                    "MATCH (c:Commitment {id: $id}) RETURN c.id", {"id": commitment}
                )
                != []
            )
            await use_member(app, client, "sarah")
            assert (await client.delete(f"/me/commitments/{commitment}")).status_code in (200, 204)
            run = (await client.get("/runs/manual-run")).json()
            assert [(b["commitment_id"], b["title"], b["removed"]) for b in run["breaks"]] == [
                (commitment, "Manual errand", True)
            ]

    asyncio.run(scenario())


# ---- GAP-39 -------------------------------------------------------------------------------


def test_cascade_reports_an_unplaced_commitment_that_overlaps(household_store):
    async def scenario():
        actor = await household_store()
        try:
            await actor.write(
                "MATCH (p:Person {id: 'sarah'}) "
                "CREATE (c:Commitment {id: 'unplaced', title: 'Call the vet', "
                "start: datetime('2026-12-15T17:15:00-08:00'), "
                "end: datetime('2026-12-15T18:00:00-08:00'), owner_id: 'sarah', kind: 'task', "
                "visibility: 'shared', source: 'manual', version: 1}) "
                "CREATE (p)-[:ATTENDS]->(c)"
            )
            meeting = await actor.read(
                "MATCH (c:Commitment {uid: 'sarah-meeting@wegotchu'}) RETURN c.id AS id"
            )
            changes = [
                PlanChange(kind="extend", commitment_id=meeting[0]["id"], new_end=when(18, 30))
            ]
            breaks = await find_cascade(actor, changes, DAY)
            assert ("unplaced", 1) in [(b.commitment_id, b.hop) for b in breaks]
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_an_unplaced_manual_commitment_makes_a_candidate_busy(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            household = app.state.wegotchu.household
            day = app.state.wegotchu.onboarding.household_day()
            pickup = cid("sophie-pickup")
            before = await find_candidates(household, pickup, "driver")
            assert next(c for c in before if c.person_id == "sarah").can_fulfil is True
            created = await client.post(
                "/me/commitments",
                json={
                    "title": "Call the vet",
                    "start": f"{day}T17:15:00",
                    "end": f"{day}T18:15:00",
                    "repeat": "none",
                },
            )
            assert created.status_code == 201, created.text
            new_id = created.json()["commitments"][0]["id"]
            after = await find_candidates(household, pickup, "driver")
            sarah = next(c for c in after if c.person_id == "sarah")
            assert sarah.can_fulfil is False and new_id in sarah.conflicts

    asyncio.run(scenario())


def test_a_disruption_matches_a_commitment_with_no_place(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            day = app.state.wegotchu.onboarding.household_day()
            created = await client.post(
                "/me/commitments",
                json={
                    "title": "Orthodontist consult",
                    "start": f"{day}T17:00:00",
                    "end": f"{day}T18:00:00",
                    "repeat": "none",
                },
            )
            assert created.status_code == 201, created.text
            started = await client.post(
                "/runs", json={"text": "Orthodontist consult is running till 18:30"}
            )
            assert started.status_code == 202, started.text
            events = parse_sse((await client.get(f"/runs/{started.json()['run_id']}/stream")).text)
            match = next(data for name, data in events if name == "match")
            assert match["title"] == "Orthodontist consult"
            placed = await client.post(
                "/runs", json={"text": "Sarah's weekly sync is running till 18:30"}
            )
            assert placed.status_code == 202
            events = parse_sse((await client.get(f"/runs/{placed.json()['run_id']}/stream")).text)
            assert next(d for n, d in events if n == "match")["title"] == "Weekly sync"

    asyncio.run(scenario())


# ---- GAP-14 -------------------------------------------------------------------------------


async def plan_state(household, plan_id):
    return await household.read(
        "MATCH (p:Plan {id: $id}) OPTIONAL MATCH (p)-[:APPROVED_BY]->(a:Approval) "
        "RETURN coalesce(p.applied, false) AS applied, p.cancelled_at AS cancelled_at, "
        "p.cancelled_by AS cancelled_by, count(a) AS approvals",
        {"id": plan_id},
    )


def set_clock(app, clock):
    onboarding = app.state.wegotchu.onboarding
    onboarding._timezone = "America/Los_Angeles"
    onboarding.now = clock


def test_an_expired_plan_cannot_be_decided_or_applied_and_leaves_the_inbox(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            plan_id, people = plan["plan_id"], plan["affected_people"]
            person = people[0]
            set_clock(app, PLAN_DAY_CLOCK)
            await use_member(app, client, person)
            items = (await client.get("/me/inbox")).json()["items"]
            assert (plan_id, "approval_requested") in [(i.get("plan_id"), i["kind"]) for i in items]
            assert (await client.get(f"/plans/{plan_id}/card")).json()["expired"] is False
            set_clock(app, NEXT_DAY_CLOCK)
            before = await plan_state(household, plan_id)
            for decision in ("approve", "decline"):
                response = await client.post(
                    f"/plans/{plan_id}/approve", json={"person_id": person, "decision": decision}
                )
                assert (
                    response.status_code == 409
                    and response.json()["detail"] == "It’s too late to answer this one."
                )
            response = await client.post(f"/plans/{plan_id}/apply")
            assert (
                response.status_code == 409
                and response.json()["detail"] == "It’s too late to answer this one."
            )
            assert await plan_state(household, plan_id) == before
            items = (await client.get("/me/inbox")).json()["items"]
            assert plan_id not in [i.get("plan_id") for i in items]
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["expired"] is True and card["cancelled"] is False
            assert card["can_approve"] is False and card["ready_to_apply"] is False
            assert card["summary"]

    asyncio.run(scenario())


def test_a_plan_on_its_own_day_still_approves_and_applies_with_a_saved_timezone(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            set_clock(app, PLAN_DAY_CLOCK)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200

    asyncio.run(scenario())


def test_cancel_stops_a_plan_and_keeps_its_record(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            plan_id, people = plan["plan_id"], plan["affected_people"]
            await use_member(app, client, people[0])
            assert (
                await client.post(
                    f"/plans/{plan_id}/approve",
                    json={"person_id": people[0], "decision": "approve"},
                )
            ).status_code == 200
            await use_member(app, client, "emma")
            before = await plan_state(household, plan_id)
            assert (await client.post(f"/plans/{plan_id}/cancel")).status_code == 403
            assert await plan_state(household, plan_id) == before
            assert (await client.post("/plans/unknown/cancel")).status_code == 404
            await use_member(app, client, people[0])
            done = await client.post(f"/plans/{plan_id}/cancel")
            assert done.status_code == 200
            assert done.json() == {"plan_id": plan_id, "status": "cancelled"}
            state = await plan_state(household, plan_id)
            assert state[0]["cancelled_by"] == people[0] and state[0]["cancelled_at"] is not None
            assert state[0]["approvals"] == 1
            first = state[0]["cancelled_at"]
            assert (await client.post(f"/plans/{plan_id}/cancel")).status_code == 200
            assert (await plan_state(household, plan_id))[0]["cancelled_at"] == first
            for decision in ("approve", "decline"):
                response = await client.post(
                    f"/plans/{plan_id}/approve", json={"person_id": people[0], "decision": decision}
                )
                assert (
                    response.status_code == 409
                    and response.json()["detail"] == "This plan was cancelled."
                )
            response = await client.post(f"/plans/{plan_id}/apply")
            assert (
                response.status_code == 409
                and response.json()["detail"] == "This plan was cancelled."
            )
            assert (await plan_state(household, plan_id))[0]["approvals"] == 1
            assert [
                i["kind"]
                for i in (await client.get("/me/inbox")).json()["items"]
                if i.get("plan_id") == plan_id
            ] == ["plan_cancelled"]
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["cancelled"] is True and card["can_approve"] is False
            assert card["ready_to_apply"] is False and card["summary"]
            assert (await client.get(f"/runs/{run_id}")).status_code == 200

    asyncio.run(scenario())


def test_cancel_refuses_an_applied_plan_and_waits_for_the_decision_lock(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            plan_id = plan["plan_id"]
            await use_member(app, client, "william")
            await app.state.plan_decision_lock.acquire()
            task = asyncio.create_task(client.post(f"/plans/{plan_id}/cancel"))
            try:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(task), 0.2)
            finally:
                app.state.plan_decision_lock.release()
            assert (await task).status_code == 200
            assert (await plan_state(household, plan_id))[0]["cancelled_by"] == "william"

            run_id, _ = await run_to_done(client)
            second = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            await approve_all(app, client, run_id)
            await use_member(app, client, "william")
            assert (await client.post(f"/plans/{second['plan_id']}/apply")).status_code == 200
            response = await client.post(f"/plans/{second['plan_id']}/cancel")
            assert response.status_code == 409
            state = await plan_state(household, second["plan_id"])
            assert state[0]["applied"] is True and state[0]["cancelled_at"] is None

    asyncio.run(scenario())


# ---- GAP-22 -------------------------------------------------------------------------------


def test_a_restart_marks_unfinished_graph_runs_interrupted_and_nothing_else(tmp_path):
    async def first():
        async with running(tmp_path) as (app, _client):
            household = app.state.wegotchu.household
            await write_run_node(household, "live-run", status="running", text="Sarah is late")
            await write_run_node(household, "base-run", mode="baseline", status="running")
            await write_run_node(household, "old-run", text="Old run, no status")

    asyncio.run(first())

    async def statuses(household):
        rows = await household.read("MATCH (r:Run) RETURN r.id AS id, r.status AS status")
        return {row["id"]: row["status"] for row in rows}

    async def second():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            assert await statuses(household) == {
                "live-run": "interrupted",
                "base-run": "running",
                "old-run": None,
            }
            assert (await client.get("/runs/live-run")).json()["status"] == "interrupted"
            assert (await client.get("/runs/old-run")).json()["status"] == "done"
            thread = (await client.get("/thread")).json()["items"]
            item = next(i for i in thread if i.get("run_id") == "live-run")
            assert item["status"] == "interrupted" and item["plan_ids"] == []
            assert item["summary"] == "That run was interrupted by a restart. Ask again."
            stream = await client.get("/runs/live-run/stream")
            assert stream.status_code == 200
            assert parse_sse(stream.text) == [
                ("done", {"run_id": "live-run", "status": "interrupted"})
            ]
            assert (await client.get("/runs/unknown-run/stream")).status_code == 404

    asyncio.run(second())

    async def third():
        async with running(tmp_path) as (app, _client):
            assert await statuses(app.state.wegotchu.household) == {
                "live-run": "interrupted",
                "base-run": "running",
                "old-run": None,
            }

    asyncio.run(third())


def test_a_run_shows_running_in_the_graph_while_it_works_and_done_after(tmp_path, monkeypatch):
    gate = asyncio.Event()
    real = routes._finish_thread_run

    async def held(state, record, status):
        await gate.wait()
        await real(state, record, status)

    monkeypatch.setattr(routes, "_finish_thread_run", held)

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            started = await client.post(
                "/runs", json={"text": "Sarah's weekly sync is running till 18:30", "mode": "graph"}
            )
            run_id = started.json()["run_id"]
            query = "MATCH (r:Run {id: $id}) RETURN r.status AS status"
            for _ in range(200):
                rows = await household.read(query, {"id": run_id})
                if rows:
                    break
                await asyncio.sleep(0.05)
            assert rows == [{"status": "running"}]
            assert (await client.get(f"/runs/{run_id}")).json()["status"] == "running"
            gate.set()
            await client.get(f"/runs/{run_id}/stream")
            assert await household.read(query, {"id": run_id}) == [{"status": "done"}]

    asyncio.run(scenario())


def test_the_stored_status_is_read_when_no_live_record_exists(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            await write_run_node(household, "errored-run", status="error")
            assert (await client.get("/runs/errored-run")).json()["status"] == "error"

    asyncio.run(scenario())
