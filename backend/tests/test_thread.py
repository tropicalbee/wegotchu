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
            assert card["title"] == "William, can you cover today?"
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
            assert moved.startswith("Ellie, can you move ") and moved.endswith("?")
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
            assert item["summary"] == "We couldn't find a fix that works for everyone yet."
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
