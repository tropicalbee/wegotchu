"""S78: one unreadable stored change stays that plan's problem; logs name the error class only."""

import asyncio
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.app.api import routes
from backend.app.sandbox import Sandboxes
from backend.tests.test_api import make_settings, running, use_member
from backend.tests.test_e2e import approve_all, run_to_done

SECRET = "SECRET-engine-words"


async def add_bad_plan(household, run_id, source_plan_id, *, applied):
    source = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.commitment_id AS id LIMIT 1",
        {"id": source_plan_id},
    )
    await household.write(
        "MATCH (r:Run {id: $run}) CREATE (r)-[:PROPOSED]->(q:Plan {id: 'bad-plan', valid: true, "
        "applied: $applied, applied_at: datetime(), score: 99.0, score_breakdown_json: '{}'}) "
        "CREATE (q)-[:HAS_CHANGE]->(:Change {id: 'bad-change', kind: 'reassign', "
        "commitment_id: $commitment, from_value: '{}', to_value: $bad})",
        {
            "run": run_id,
            "commitment": source[0]["id"],
            "applied": applied,
            "bad": "{" + SECRET,
        },
    )
    await household.write(
        "MATCH (q:Plan {id: 'bad-plan'}) CREATE (q)-[:APPROVED_BY]->"
        "(:Approval {person_id: 'william', decision: 'approve', ts: datetime()})"
    )


def test_one_unreadable_plan_fails_alone(tmp_path, caplog):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            good = plan["plan_id"]
            assert (await client.post(f"/plans/{good}/apply")).status_code == 200
            await use_member(app, client, "william")
            before = (await client.get("/me/inbox")).json()["items"]
            assert any(item["plan_id"] == good for item in before)
            await add_bad_plan(app.state.wegotchu.household, run_id, good, applied=True)

            inbox = await client.get("/me/inbox")
            assert inbox.status_code == 200, inbox.text
            assert inbox.json()["items"] == before
            assert (await client.get(f"/plans/{good}/card")).status_code == 200
            assert (await client.get("/plans/bad-plan/card")).status_code == 409
            answer = await client.post(
                "/plans/bad-plan/approve", json={"person_id": "william", "decision": "approve"}
            )
            assert answer.status_code == 409, answer.text
            run = await client.get(f"/runs/{run_id}")
            assert run.status_code == 200, run.text
            ids = [p["plan_id"] for p in run.json()["plans"]]
            assert good in ids and "bad-plan" not in ids
            assert (await client.get("/thread")).status_code == 200

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert "bad-plan" in caplog.text and "JSONDecodeError" in caplog.text
    assert SECRET not in caplog.text


def test_declining_a_good_plan_survives_an_unreadable_sibling(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            good = (await client.get(f"/runs/{run_id}")).json()["plans"][0]["plan_id"]
            await add_bad_plan(app.state.wegotchu.household, run_id, good, applied=False)
            await use_member(app, client, "ellie")
            answer = await client.post(
                f"/plans/{good}/approve", json={"person_id": "ellie", "decision": "decline"}
            )
            assert answer.status_code == 200, answer.text
            card = await client.get(f"/plans/{good}/card")
            assert card.status_code == 200, card.text
            thread = await client.get("/thread")
            assert thread.status_code == 200, thread.text

    asyncio.run(scenario())


def test_a_failed_demo_close_logs_the_class_name_only(tmp_path, caplog, monkeypatch):
    async def fail(_state):
        raise RuntimeError(SECRET)

    monkeypatch.setattr("backend.app.sandbox.close_household", fail)
    boxes = Sandboxes(make_settings(tmp_path), None, None, None, tmp_path)
    now = datetime.now(UTC)

    async def scenario():
        boxes._live["a"] = SimpleNamespace(state=None, expires_at=now)
        await boxes.sweep(now)
        boxes._live["b"] = SimpleNamespace(state=None, expires_at=now)
        await boxes.close_all()

    asyncio.run(scenario())
    assert caplog.text.count("RuntimeError") == 2
    assert SECRET not in caplog.text


def test_a_failed_reset_logs_the_class_name_only(tmp_path, caplog, monkeypatch):
    async def fail(*_args, **_kwargs):
        raise RuntimeError(SECRET)

    async def scenario():
        async with running(tmp_path, allow_reset=True) as (_app, client):
            monkeypatch.setattr(routes, "rebuild", fail)
            response = await client.post("/household/reset")
            assert response.status_code == 500, response.text
            assert SECRET not in response.text

    asyncio.run(scenario())
    assert "RuntimeError" in caplog.text
    assert SECRET not in caplog.text
