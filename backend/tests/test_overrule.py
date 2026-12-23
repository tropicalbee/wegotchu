import asyncio
import json

import pytest
from backend.app.api.deps import RunRecord
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done


def own_counter(run):
    return next(m for m in run["messages"] if m["from_agent"] == "ellie" and m["kind"] == "counter")


def test_overrule_declines_old_plans_and_links_retry(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            admin_headers = dict(client.headers)
            old_id, _ = await run_to_done(client)
            old_run = (await client.get(f"/runs/{old_id}")).json()
            message = own_counter(old_run)
            await use_member(app, client, "ellie")
            async with app.state.wegotchu.notifier.subscribe("ellie") as events:
                response = await client.post(
                    f"/runs/{old_id}/overrule", json={"message_id": message["id"]}
                )
                assert response.status_code == 202
                new_id = response.json()["run_id"]
                event = await asyncio.wait_for(anext(events), 2)
                assert event == {"kind": "run_started", "run_id": new_id, "plan_id": None}
                stream = await client.get(f"/runs/{new_id}/stream")
                assert '"status":"ok"' in stream.text or '"status": "ok"' in stream.text
            client.headers.update(admin_headers)
            for plan in old_run["plans"]:
                assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 409
            household = app.state.wegotchu.household
            declined = await household.read(
                "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan) "
                "MATCH (p)-[r:REJECTED_FOR {reason: 'declined'}]->(:Person {id: 'ellie'}) "
                "RETURN p.id AS id, p.rejected_for AS reason",
                {"id": old_id},
            )
            assert {p["id"] for p in declined} == {p["plan_id"] for p in old_run["plans"]}
            assert all(p["reason"] == "declined" for p in declined)
            path = await household.read(
                "MATCH (new:Run {id: $new})-[:RETRY_OF]->(old:Run {id: $old})-[:OVERRULED]->(o:Overrule) "
                "RETURN o.person_id AS person, o.message_id AS message",
                {"new": new_id, "old": old_id},
            )
            assert path == [{"person": "ellie", "message": message["id"]}]
            reporter = await household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption) RETURN d.reported_by AS person",
                {"id": new_id},
            )
            assert reporter == [{"person": "sarah"}]

    asyncio.run(scenario())


def test_overrule_rejects_without_private_read_or_clinic_move(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            old_id, _ = await run_to_done(client)
            message = own_counter((await client.get(f"/runs/{old_id}")).json())
            store = app.state.wegotchu.private["ellie"]
            original_read = store.read
            reads = []

            async def counted(*args, **kwargs):
                reads.append(args)
                return await original_read(*args, **kwargs)

            store.read = counted
            await use_member(app, client, "ellie")
            response = await client.post(
                f"/runs/{old_id}/overrule", json={"message_id": message["id"]}
            )
            assert response.status_code == 202
            new_id = response.json()["run_id"]
            await client.get(f"/runs/{new_id}/stream")
            new_run = (await client.get(f"/runs/{new_id}")).json()
            (tmp_path / "retry-run.json").write_text(json.dumps(new_run), encoding="utf-8")
            replies = [
                m
                for m in new_run["messages"]
                if m["from_agent"] == "ellie" and m["commitment_id"] == message["commitment_id"]
            ]
            assert replies and all(m["kind"] == "reject" for m in replies)
            assert all(m["public_text"] == "Ellie said not this time." for m in replies)
            assert reads == []
            assert not any(
                c["kind"] == "move" and c["commitment_id"] == message["commitment_id"]
                for p in new_run["plans"]
                if p["valid"]
                for c in p["changes"]
            )
            # Sophie would be left with nobody, so Emma's unfair plan is the one offer, marked
            # as a last resort (ADR-035); nothing fair is offered.
            (offered,) = [p for p in new_run["plans"] if p["valid"] and not p["rejected_for"]]
            assert offered["last_resort"] is True
            assert offered["score_breakdown"]["fairness_label"]
            why = await client.get(f"/runs/{new_id}/why/ellie")
            assert why.status_code == 200

    asyncio.run(scenario())


def test_overrule_scope_kind_and_running_guards(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            message = own_counter((await client.get(f"/runs/{run_id}")).json())
            await use_member(app, client, "william")
            assert (
                await client.post(f"/runs/{run_id}/overrule", json={"message_id": message["id"]})
            ).status_code == 403
            await use_member(app, client, "ellie")
            assert (
                await client.post("/runs/unknown/overrule", json={"message_id": message["id"]})
            ).status_code == 404
            assert (
                await client.post(f"/runs/{run_id}/overrule", json={"message_id": "unknown"})
            ).status_code == 404
            # Ownership is checked before kind: a normal coordinator request is 403.
            # A self-agent request exercises the separate 422 kind guard.
            await app.state.wegotchu.household.write(
                "MATCH (r:Run {id: $run}), (c:Commitment {id: $commitment}) "
                "CREATE (r)-[:HAS_MESSAGE]->(m:Message {id: 'self-request', from_agent: 'ellie', kind: 'request'}) "
                "CREATE (m)-[:ABOUT]->(c)",
                {"run": run_id, "commitment": message["commitment_id"]},
            )
            assert (
                await client.post(f"/runs/{run_id}/overrule", json={"message_id": "self-request"})
            ).status_code == 422
            record = app.state.wegotchu.runs[run_id]
            record.finished = False
            try:
                assert (
                    await client.post(
                        f"/runs/{run_id}/overrule", json={"message_id": message["id"]}
                    )
                ).status_code == 409
            finally:
                record.finished = True
            other = RunRecord("another-running-run")
            app.state.wegotchu.runs[other.run_id] = other
            try:
                assert (
                    await client.post(
                        f"/runs/{run_id}/overrule", json={"message_id": message["id"]}
                    )
                ).status_code == 409
            finally:
                other.finished = True
            before = await app.state.wegotchu.household.read(
                "MATCH (o:Overrule) RETURN count(o) AS n"
            )
            assert before == [{"n": 0}]
            client.headers.pop("Authorization")
            assert (
                await client.post(f"/runs/{run_id}/overrule", json={"message_id": message["id"]})
            ).status_code == 401

    asyncio.run(scenario())


def test_overrule_refuses_applied_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            message = own_counter((await client.get(f"/runs/{run_id}")).json())
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            await use_member(app, client, "ellie")
            assert (
                await client.post(f"/runs/{run_id}/overrule", json={"message_id": message["id"]})
            ).status_code == 409
            from backend.app.planning.overrule import OverruleError, load_target, record_overrule

            target = await load_target(app.state.wegotchu.household, run_id, message["id"], "ellie")
            with pytest.raises(OverruleError) as refused:
                await record_overrule(app.state.wegotchu.household, target)
            assert refused.value.status == 409
            rows = await app.state.wegotchu.household.read(
                "MATCH (o:Overrule) RETURN count(o) AS n"
            )
            assert rows == [{"n": 0}]

    asyncio.run(scenario())


def test_apply_and_overrule_serialize_plan_decisions(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            message = own_counter((await client.get(f"/runs/{run_id}")).json())
            plan = await approve_all(app, client, run_id)
            await use_member(app, client, "ellie")
            household = app.state.wegotchu.household
            original = household.transaction
            entered, release = asyncio.Event(), asyncio.Event()

            async def gated(statements, **kwargs):
                if any("SET p.applied = true" in query for query, _ in statements):
                    entered.set()
                    await release.wait()
                return await original(statements, **kwargs)

            household.transaction = gated
            applying = asyncio.create_task(client.post(f"/plans/{plan['plan_id']}/apply"))
            overruling = None
            try:
                await asyncio.wait_for(entered.wait(), 5)
                overruling = asyncio.create_task(
                    client.post(f"/runs/{run_id}/overrule", json={"message_id": message["id"]})
                )

                # Wait until the real route reserves its retry, before its transaction.
                async def reserved():
                    while len(app.state.wegotchu.runs) == 1:
                        await asyncio.sleep(0)

                await asyncio.wait_for(reserved(), 5)
                # Give the competing transaction an opportunity to execute.
                await asyncio.sleep(0.05)
                release.set()
                applied, overruled = await asyncio.wait_for(
                    asyncio.gather(applying, overruling), 10
                )
                assert applied.status_code == 200
                assert overruled.status_code == 409
                rows = await household.read("MATCH (o:Overrule) RETURN count(o) AS n")
                assert rows == [{"n": 0}]
            finally:
                release.set()
                household.transaction = original
                await asyncio.gather(
                    *[t for t in (applying, overruling) if t is not None], return_exceptions=True
                )

    asyncio.run(scenario())
