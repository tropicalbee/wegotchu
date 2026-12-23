"""Family messages, persisted timeline and graph-backed approval cards."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import relate
from backend.app.ingest.seed import load_seed
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import DISRUPTION, approve_all, run_to_done


def test_family_message_storage_visibility_and_validation(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            async with app.state.wegotchu.notifier.subscribe("ellie") as notifications:
                response = await client.post("/chat", json={"text": "thanks!"})
                assert response.status_code == 200
                body = response.json()
                assert body["kind"] == "message"
                assert body["message"]["text"] == "thanks!"
                assert body["message"]["person_id"] == "sarah"
                assert body["message"]["name"] == "Sarah"
                assert await anext(notifications) == {
                    "kind": "message_posted",
                    "run_id": None,
                    "plan_id": None,
                }
            stored = await app.state.wegotchu.household.read(
                "MATCH (m:ChatMessage) RETURN m.id AS id, m.text AS text"
            )
            assert stored == [{"id": body["message"]["id"], "text": "thanks!"}]
            await use_member(app, client, "ellie")
            thread = (await client.get("/thread")).json()
            assert thread["items"] == [{"kind": "message", **body["message"]}]
            assert (await client.post("/chat", json={"text": "x" * 501})).status_code == 422
            assert (await client.get("/thread?limit=0")).status_code == 422
            assert (await client.get("/thread?before=not-a-date")).status_code == 422
            client.headers.pop("Authorization")
            for path in ("/thread", "/plans/unknown/card"):
                assert (await client.get(path)).status_code == 401
            assert (await client.post("/chat", json={"text": "thanks!"})).status_code == 401

    asyncio.run(scenario())


def test_thread_pagination_and_completed_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            now = datetime.now(UTC) - timedelta(days=1)
            messages = [
                {
                    "id": f"message-{i}",
                    "text": f"Family note {i}",
                    "ts": (now + timedelta(minutes=i)).isoformat(),
                }
                for i in range(35)
            ]
            await app.state.wegotchu.household.write(
                "UNWIND $rows AS row CREATE (:ChatMessage {id: row.id, person_id: 'sarah', "
                "text: row.text, ts: datetime(row.ts)})",
                {"rows": messages},
            )
            first = (await client.get("/thread")).json()
            assert len(first["items"]) == 30 and first["next_before"] == first["items"][0]["ts"]
            assert [item["id"] for item in first["items"]] == [f"message-{i}" for i in range(5, 35)]
            second = (await client.get("/thread", params={"before": first["next_before"]})).json()
            assert [item["id"] for item in second["items"]] == [f"message-{i}" for i in range(5)]
            assert second["next_before"] is None
            assert not {item["id"] for item in first["items"]} & {
                item["id"] for item in second["items"]
            }
            run_id, _ = await run_to_done(client)
            thread = (await client.get("/thread")).json()
            runs = [item for item in thread["items"] if item["kind"] == "run"]
            assert len(runs) == 1
            item = runs[0]
            assert item["run_id"] == run_id and item["reporter_id"] == "sarah"
            assert item["reporter_name"] == "Sarah" and item["text"] == DISRUPTION
            assert item["status"] == "done" and item["plan_ids"]
            assert item["summary"].startswith("We've got ")
            app.state.wegotchu.runs.pop(run_id)
            persisted = [
                item
                for item in (await client.get("/thread")).json()["items"]
                if item["kind"] == "run"
            ]
            assert persisted == runs

    asyncio.run(scenario())


def test_plan_cards_approval_apply_and_unaffected_viewer(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plans = (await client.get(f"/runs/{run_id}")).json()["plans"]
            plan = next(p for p in plans if p["valid"] and not p["rejected_for"])
            plan_id = plan["plan_id"]
            await use_member(app, client, "william")
            response = await client.get(f"/plans/{plan_id}/card")
            assert response.status_code == 200
            card = response.json()
            assert card["title"].startswith("You take ")
            assert card["can_approve"] is True and card["checked"] is True
            assert card["my_decision"] is None and card["ready_to_apply"] is False
            assert card["steps"] and card["fairness"] is not None
            assert [s["time"] for s in card["steps"]] == sorted(s["time"] for s in card["steps"])
            assert any(", was " in s["text"] for s in card["steps"])
            assert any(" min" in s["text"] for s in card["steps"])
            assert (
                await client.post(
                    f"/plans/{plan_id}/approve",
                    json={"person_id": "william", "decision": "approve"},
                )
            ).status_code == 200
            approved = (await client.get(f"/plans/{plan_id}/card")).json()
            assert approved["my_decision"] == "approve" and approved["can_approve"] is False
            await use_member(app, client, "emma")
            unaffected = (await client.get(f"/plans/{plan_id}/card")).json()
            assert unaffected["title"] == "Here's the fix"
            assert unaffected["steps"] == [] and unaffected["fairness"] is None
            assert unaffected["can_approve"] is False
            # The reporter gives the commitment away and Ellie moves hers: neither is asked to cover.
            await use_member(app, client, "sarah")
            assert (await client.get(f"/plans/{plan_id}/card")).json()["title"] == "Here's the fix"
            await use_member(app, client, "ellie")
            moved = (await client.get(f"/plans/{plan_id}/card")).json()["title"]
            assert moved.startswith("You move ")
            assert any(
                row["person_id"] == "william" and row["decision"] == "approve"
                for row in unaffected["approvals"]
            )
            await approve_all(app, client, run_id)
            ready = (await client.get(f"/plans/{plan_id}/card")).json()
            assert ready["ready_to_apply"] is True
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            applied = (await client.get(f"/plans/{plan_id}/card")).json()
            assert applied["applied"] is True and applied["ready_to_apply"] is False
            assert applied["can_approve"] is False
            assert applied["title"] == "Sophie school pickup is covered"
            run = next(
                item
                for item in (await client.get("/thread")).json()["items"]
                if item["kind"] == "run"
            )
            assert run["summary"] == "Calendars are updated."
            assert (await client.get("/plans/unknown/card")).status_code == 404

    asyncio.run(scenario())


def test_thread_and_card_privacy_and_run_event_shape(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            async with app.state.wegotchu.notifier.subscribe("emma") as events:
                run_id, _ = await run_to_done(client)
                observed = []
                while True:
                    event = await asyncio.wait_for(anext(events), 3)
                    observed.append(event)
                    if event["kind"] == "run_updated":
                        break
                assert all(set(event) == {"kind", "run_id", "plan_id"} for event in observed)
                assert observed[-1] == {"kind": "run_updated", "run_id": run_id, "plan_id": None}
            thread = (await client.get("/thread")).json()
            run = next(item for item in thread["items"] if item["kind"] == "run")
            cards = [(await client.get(f"/plans/{pid}/card")).json() for pid in run["plan_ids"]]
            serialized = json.dumps([thread, cards])
            seed = load_seed(Path(__file__).resolve().parents[2] / "seed")
            for private in seed.private.values():
                texts = [c.private_text for c in private.constraints]
                texts += [item.text for item in [*private.preferences, *private.limits]]
                assert all(text not in serialized for text in texts if text)
            for forbidden in ("private_text", "title_sealed", "wgs1:", "score", "cypher"):
                assert forbidden not in serialized

    asyncio.run(scenario())


def test_running_and_failed_runs_remain_in_thread(tmp_path, monkeypatch):
    from backend.app.api import routes

    async def scenario():
        async with running(tmp_path) as (app, client):
            entered, release = asyncio.Event(), asyncio.Event()

            async def fail_graph(*_args, **_kwargs):
                entered.set()
                await release.wait()
                raise ValueError("no match")

            monkeypatch.setattr(routes, "run_graph", fail_graph)
            response = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            run_id = response.json()["run_id"]
            await entered.wait()
            running_item = (await client.get("/thread")).json()["items"][0]
            assert running_item["status"] == "running" and running_item["summary"] is None
            release.set()
            await client.get(f"/runs/{run_id}/stream")
            app.state.wegotchu.runs.pop(run_id)
            item = (await client.get("/thread")).json()["items"][0]
            assert item["status"] == "error" and item["reporter_id"] == "sarah"
            assert item["summary"] == (
                "We couldn't finish this one. Name the plan and the new time, or try again in a minute."
            )
            assert item["plan_ids"] == []

    asyncio.run(scenario())


def test_existing_store_gets_thread_schema_idempotently(tmp_path, monkeypatch):
    from backend.app import openstate
    from backend.app.graph import household
    from backend.app.graph.schema import HOUSEHOLD_CONSTRAINTS

    async def scenario():
        old_schema = [
            statement for statement in HOUSEHOLD_CONSTRAINTS if "ChatMessage" not in statement
        ]
        with monkeypatch.context() as legacy:
            legacy.setattr(openstate, "HOUSEHOLD_CONSTRAINTS", old_schema)
            legacy.setattr(household, "HOUSEHOLD_CONSTRAINTS", old_schema)
            async with running(tmp_path):
                pass
        for attempt in range(2):
            async with running(tmp_path) as (app, _client):
                actor = app.state.wegotchu.household
                if attempt == 0:
                    await actor.write("CREATE (:ChatMessage {id: 'migration-probe'})")
                with pytest.raises(relate.IntegrityError):
                    await actor.write("CREATE (:ChatMessage {id: 'migration-probe'})")
                rows = await actor.read(
                    "MATCH (m:ChatMessage {id: 'migration-probe'}) RETURN count(m) AS n"
                )
                assert rows == [{"n": 1}]

    asyncio.run(scenario())


def _row(kind, title, owner, start, change, original=None):
    return {
        "title": title,
        "owner_id": owner,
        "start": start,
        "kind": kind,
        "original": original or {"owner_id": owner},
        "change": change,
    }


def test_change_lines_wording_for_reassign_move_drop_and_none():
    from zoneinfo import ZoneInfo

    from backend.app.thread import _change_lines

    zone = ZoneInfo("America/Los_Angeles")
    names = {"priya": "Priya", "kofi": "Kofi", "ravi": "Ravi"}
    at = datetime(2026, 12, 15, 23, 30, tzinfo=UTC)  # 15:30 in Los Angeles
    later = datetime(2026, 12, 16, 1, 45, tzinfo=UTC)  # 17:45 in Los Angeles
    pickup = _row("reassign", "Arun pickup", "kofi", at, {"to_person_id": "priya"})
    swim = _row("move", "Swim club", "priya", later, {"new_start": later.isoformat()})
    gym = _row("drop", "Gym", "priya", later, {})
    handed = _row("reassign", "Arun pickup", "priya", at, {"to_person_id": "ravi"})
    moved = _row("move", "Clinic", "ravi", later, {"new_start": later.isoformat()})
    reassigned = _row(
        "reassign",
        "Late pickup",
        "kofi",
        at,
        {"to_person_id": "priya", "new_start": later.isoformat()},
    )

    assert _change_lines([pickup], "priya", names, zone) == (
        "Take Arun pickup at 15:30",
        [],
    )
    assert _change_lines([reassigned], "priya", names, zone)[0] == "Take Late pickup at 17:45"
    assert _change_lines([swim], "priya", names, zone) == ("Move Swim club to 17:45", [])
    assert _change_lines([gym], "priya", names, zone) == ("Skip Gym", [])
    assert _change_lines([handed], "priya", names, zone) == ("Hand Arun pickup to Ravi", [])
    assert _change_lines([handed], "ravi", names, zone)[0] == "Take Arun pickup at 15:30"
    mine, others = _change_lines([pickup, swim], "priya", names, zone)
    assert mine == "Take Arun pickup at 15:30. Move Swim club to 17:45" and others == []
    # A viewer with no change gets none of their own, and every change in others.
    mine, others = _change_lines([pickup, moved, gym], "arun", names, zone)
    assert mine is None
    assert others == ["Priya takes Arun pickup", "Clinic moves to 17:45", "Gym is dropped"]
    # Each change is in exactly one of mine or others.
    mine, others = _change_lines([pickup, moved], "ravi", names, zone)
    assert mine == "Move Clinic to 17:45" and others == ["Priya takes Arun pickup"]
    assert _change_lines([], "priya", names, zone) == (None, [])


async def _fix_plan(client):
    """A finished graph run and its first valid plan, with the commitment titles the API shows."""
    run_id, _ = await run_to_done(client)
    plans = (await client.get(f"/runs/{run_id}")).json()["plans"]
    plan = next(p for p in plans if p["valid"] and not p["rejected_for"])
    graph = (await client.get("/household/graph")).json()
    titles = {n["data"]["title"] for n in graph["nodes"] if n["data"].get("type") == "Commitment"}
    return run_id, plan["plan_id"], titles


async def _reassigned(client, run_id, plan_id):
    """The reassigned commitment's own title and start time (household clock), from the API."""
    from zoneinfo import ZoneInfo

    plan = next(
        p for p in (await client.get(f"/runs/{run_id}")).json()["plans"] if p["plan_id"] == plan_id
    )
    change = next(c for c in plan["changes"] if c["kind"] == "reassign")
    graph = (await client.get("/household/graph")).json()
    node = next(n["data"] for n in graph["nodes"] if n["data"]["id"] == change["commitment_id"])
    start = change["new_start"] or node["start"]
    at = datetime.fromisoformat(start).astimezone(ZoneInfo("America/Los_Angeles"))
    return node["title"], f"{at:%H:%M}", change["to_person_id"]


def test_card_mine_and_others_through_the_route(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, plan_id, titles = await _fix_plan(client)
            title, clock, taker = await _reassigned(client, run_id, plan_id)
            cards = {}
            for person in ("william", "ellie", "sarah", "emma"):
                await use_member(app, client, person)
                cards[person] = (await client.get(f"/plans/{plan_id}/card")).json()
            assert taker == "william"
            took = f"Take {title} at {clock}"
            assert took in cards["william"]["mine"].split(". ")
            assert cards["ellie"]["mine"].startswith("Move ")
            assert any(title in cards["ellie"]["mine"] for title in titles)
            handed = cards["sarah"]["mine"]
            assert handed.startswith("Hand ") and any(title in handed for title in titles)
            assert cards["emma"]["mine"] is None
            # An unaffected viewer sees every change in others; an affected one sees theirs apart.
            assert len(cards["emma"]["others"]) == len(cards["william"]["others"]) + len(
                cards["william"]["mine"].split(". ")
            )
            assert took not in cards["william"]["others"]

    asyncio.run(scenario())


def test_card_title_uses_you_wording(tmp_path):
    from backend.app.thread import _card_title

    async def scenario():
        async with running(tmp_path) as (app, client):
            _run_id, plan_id, titles = await _fix_plan(client)
            await use_member(app, client, "william")
            taken = (await client.get(f"/plans/{plan_id}/card")).json()["title"]
            assert taken.startswith("You take ") and taken.removeprefix("You take ") in titles
            await use_member(app, client, "ellie")
            moved = (await client.get(f"/plans/{plan_id}/card")).json()["title"]
            assert moved.startswith("You move ") and moved.removeprefix("You move ") in titles
            for person in ("sarah", "emma"):
                await use_member(app, client, person)
                assert (await client.get(f"/plans/{plan_id}/card")).json()["title"] == (
                    "Here's the fix"
                )

    asyncio.run(scenario())
    drop = [{"kind": "drop", "title": "Gym", "owner_id": "p1", "original": {}, "change": {}}]
    assert _card_title(drop, "p1", {}, applied=False) == "You skip Gym"
    assert _card_title(drop, "p2", {}, applied=False) == "Here's the fix"
    assert _card_title(drop, "p1", {}, applied=True) == "Gym is covered"


def test_card_cancelled_by_name_and_can_cancel(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            _run_id, plan_id, _titles = await _fix_plan(client)
            ledger = (await client.get("/ledger")).json()["people"]
            name_of = {row["person_id"]: row["name"] for row in ledger}
            await use_member(app, client, "ellie")
            before = (await client.get(f"/plans/{plan_id}/card")).json()
            assert before["cancelled_by_name"] is None and before["can_cancel"] is True
            await use_member(app, client, "emma")
            outsider = (await client.get(f"/plans/{plan_id}/card")).json()
            assert outsider["can_cancel"] is False
            await use_member(app, client, "william")
            assert (await client.post(f"/plans/{plan_id}/cancel")).status_code == 200
            await use_member(app, client, "ellie")
            after = (await client.get(f"/plans/{plan_id}/card")).json()
            assert after["cancelled"] is True
            assert after["cancelled_by_name"] == name_of["william"]
            assert after["can_cancel"] is False

    asyncio.run(scenario())


def test_card_approvals_include_pending_people(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, plan_id, _titles = await _fix_plan(client)
            affected = next(
                p["affected_people"]
                for p in (await client.get(f"/runs/{run_id}")).json()["plans"]
                if p["plan_id"] == plan_id
            )
            await use_member(app, client, "ellie")
            first = (await client.get(f"/plans/{plan_id}/card")).json()["approvals"]
            assert sorted(row["person_id"] for row in first) == sorted(affected)
            assert all(row["decision"] is None for row in first)
            assert all(
                {"decided_by", "decided_by_name", "note", "reason"} <= set(row) for row in first
            )
            await use_member(app, client, "william")
            body = {"person_id": "william", "decision": "approve"}
            assert (await client.post(f"/plans/{plan_id}/approve", json=body)).status_code == 200
            rows = (await client.get(f"/plans/{plan_id}/card")).json()["approvals"]
            assert len(rows) == len(affected)
            assert rows[0]["person_id"] == "william" and rows[0]["decision"] == "approve"
            assert all(row["decision"] is None for row in rows[1:])

    asyncio.run(scenario())


def test_card_can_cancel_in_declined_and_applied_states(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            _run_id, plan_id, _titles = await _fix_plan(client)
            await use_member(app, client, "william")
            body = {"person_id": "william", "decision": "decline"}
            assert (await client.post(f"/plans/{plan_id}/approve", json=body)).status_code == 200
            state = app.state.wegotchu
            while state.tasks or any(not r.finished for r in state.runs.values()):
                await asyncio.sleep(0.05)
            declined = (await client.get(f"/plans/{plan_id}/card")).json()
            assert declined["state"] == "declined" and declined["can_cancel"] is True
            await use_member(app, client, "emma")
            assert (await client.get(f"/plans/{plan_id}/card")).json()["can_cancel"] is False

    asyncio.run(scenario())

    async def applied_case():
        (tmp_path / "applied").mkdir()
        async with running(tmp_path / "applied") as (app, client):
            run_id, plan_id, _titles = await _fix_plan(client)
            await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            for person in ("william", "ellie"):
                await use_member(app, client, person)
                card = (await client.get(f"/plans/{plan_id}/card")).json()
                assert card["state"] == "applied" and card["can_cancel"] is False

    asyncio.run(applied_case())


def test_summary_lists_read_as_one_sentence():
    from backend.app.thread import _and

    assert _and([]) == ""
    assert _and(["A"]) == "A"
    assert _and(["A", "B"]) == "A and B"
    assert _and(["A", "B", "C"]) == "A, B and C"


def test_run_items_say_whether_they_are_a_retry(tmp_path):
    from types import SimpleNamespace

    from backend.app.thread import timeline

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            first, _ = await run_to_done(client)
            second, _ = await run_to_done(client)

            async def flags(records):
                page = await timeline(household, records)
                return {i["run_id"]: i["retry"] for i in page["items"] if i["kind"] == "run"}

            assert await flags({}) == {first: False, second: False}
            await household.write(
                "MATCH (new:Run {id: $new}), (old:Run {id: $old}) MERGE (new)-[:RETRY_OF]->(old)",
                {"new": second, "old": first},
            )
            assert await flags({}) == {first: False, second: True}
            # A record that carries no parent still gets the edge's answer.
            assert await flags(app.state.wegotchu.runs) == {first: False, second: True}
            # A retry that is still running has no edge yet, only the parent on its record.
            running_retry = SimpleNamespace(
                run_id="live",
                text=DISRUPTION,
                reporter_id="sarah",
                started_at=datetime.now(UTC),
                status="running",
                finished=False,
                retry_of=second,
            )
            assert (await flags({"live": running_retry}))["live"] is True

    asyncio.run(scenario())


def test_a_running_overrule_is_already_marked_as_a_retry(tmp_path, monkeypatch):
    from backend.app.api import routes

    async def scenario():
        async with running(tmp_path) as (app, client):
            old_id, _ = await run_to_done(client)
            messages = (await client.get(f"/runs/{old_id}")).json()["messages"]
            counter = next(
                m for m in messages if m["from_agent"] == "ellie" and m["kind"] == "counter"
            )
            entered, release = asyncio.Event(), asyncio.Event()

            async def held(*_args, **_kwargs):
                entered.set()
                await release.wait()
                raise ValueError("held")

            monkeypatch.setattr(routes, "run_graph", held)
            await use_member(app, client, "ellie")
            response = await client.post(
                f"/runs/{old_id}/overrule", json={"message_id": counter["id"]}
            )
            assert response.status_code == 202
            new_id = response.json()["run_id"]
            await entered.wait()
            items = (await client.get("/thread")).json()["items"]
            flags = {i["run_id"]: i["retry"] for i in items if i["kind"] == "run"}
            assert flags == {old_id: False, new_id: True}
            # has_reserved reads retry_of; an overrule must not claim that slot.
            assert getattr(app.state.wegotchu.runs[new_id], "retry_of", None) is None
            release.set()
            await client.get(f"/runs/{new_id}/stream")

    asyncio.run(scenario())
