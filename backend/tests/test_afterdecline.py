"""S58: ADR-023 rule 2. After a decline people are told, the next valid plan is offered, and
otherwise the app asks again with the decline as a firm constraint, at most twice."""

import asyncio
from types import SimpleNamespace

import pytest
from backend.app.agents.coordinator import OverruledHandle
from backend.app.api import routes
from backend.app.api.deps import RunRecord
from backend.app.config import DECLINE_REASON_MAX_CHARS, MAX_DECLINE_RETRIES
from backend.app.llm.budget import DailyBudgetSpent
from backend.app.llm.client import get_llm
from backend.app.planning.overrule import OverruleError, record_decline_overrule
from backend.tests.test_api import running
from backend.tests.test_decisions import Who, approval_rows, decide, new_plan
from backend.tests.test_e2e import approve_all, run_to_done

PICKUP = "sophie-pickup@wegotchu|2026-12-15"
GAVE_UP = "We couldn't find a fix everyone agrees to. Talk it through."


# ---- helpers ------------------------------------------------------------------------------


async def decline(client, plan_id, person, reason=None):
    body = {"person_id": person, "decision": "decline"}
    if reason is not None:
        body["reason"] = reason
    return await client.post(f"/plans/{plan_id}/approve", json=body)


_WAITING = {}


async def drain(events, wait=0.3):
    """Everything that arrives within ``wait`` seconds. A waiting read is kept for the next call."""
    seen = []
    pending = _WAITING.pop(id(events), None)
    while True:
        pending = pending or asyncio.ensure_future(anext(events))
        done, _ = await asyncio.wait({pending}, timeout=wait)
        if not done:
            _WAITING[id(events)] = pending
            return seen
        seen.append(pending.result())
        pending = None


async def retry_children(household, run_id):
    rows = await household.read(
        "MATCH (n:Run)-[:RETRY_OF]->(:Run {id: $id}) RETURN n.id AS id ORDER BY id", {"id": run_id}
    )
    return [row["id"] for row in rows]


async def settle(app):
    """Wait until no run is in progress."""
    state = app.state.wegotchu
    for _ in range(600):
        if not state.tasks and not any(not record.finished for record in state.runs.values()):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("a run never finished")


async def free_emma_plan(household, run_id):
    """Make the fairness-rejected Emma plan a plain open plan (the 'next plan')."""
    rows = await household.read(
        "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan) WHERE p.rejected_for = 'fairness' "
        "RETURN p.id AS id",
        {"id": run_id},
    )
    plan_id = rows[0]["id"]
    await household.write(
        "MATCH (p:Plan {id: $id}) OPTIONAL MATCH (p)-[r:REJECTED_FOR]->() DELETE r "
        "SET p.rejected_for = null",
        {"id": plan_id},
    )
    return plan_id


# ---- reason -------------------------------------------------------------------------------


def test_reason_rules(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            await who("william")
            long = "x" * (DECLINE_REASON_MAX_CHARS + 1)
            assert (await decline(client, plan_id, "william", long)).status_code == 422
            with_control = await decline(client, plan_id, "william", "no\x07way")
            assert with_control.status_code == 422
            approve = await client.post(
                f"/plans/{plan_id}/approve",
                json={"person_id": "william", "decision": "approve", "reason": "fine"},
            )
            assert approve.status_code == 422
            assert approve.json()["detail"] == "a reason is only for a decline"
            # nothing was written by any refusal
            assert await approval_rows(household, plan_id) == []
            ok = await decline(client, plan_id, "william", "  I  have\n a   thing ")
            assert ok.status_code == 200
            rows = await household.read(
                "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) RETURN a.reason AS reason",
                {"id": plan_id},
            )
            assert rows == [{"reason": "I have a thing"}]
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            row = next(r for r in card["approvals"] if r["person_id"] == "william")
            assert row["reason"] == "I have a thing"
            await settle(app)

    asyncio.run(scenario())


def test_reason_that_repeats_a_private_note_is_dropped_and_the_decline_stands(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            await who("william")
            note = "Cannot drive two people at the same time."
            response = await decline(client, plan_id, "william", note)
            assert response.status_code == 200
            rows = await approval_rows(household, plan_id)
            assert [(r["person"], r["decision"]) for r in rows] == [("william", "decline")]
            stored = await household.read(
                "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) RETURN a.reason AS reason",
                {"id": plan_id},
            )
            assert stored == [{"reason": None}]
            await settle(app)
            messages = await household.read("MATCH (m:Message) RETURN m.public_text AS text")
            approvals = await household.read("MATCH (a:Approval) RETURN a.reason AS text")
            assert not any(note.lower() in str(r["text"]).lower() for r in messages + approvals)

    asyncio.run(scenario())


# ---- notify -------------------------------------------------------------------------------


def test_decline_notifies_affected_and_reporter_once(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            notifier = app.state.wegotchu.notifier
            await who("william")
            async with (
                notifier.subscribe("sarah") as sarah,
                notifier.subscribe("ellie") as ellie,
                notifier.subscribe("emma") as emma,
            ):
                assert (await decline(client, plan_id, "william")).status_code == 200
                got = {
                    "sarah": [e for e in await drain(sarah) if e["kind"] == "plan_declined"],
                    "ellie": [e for e in await drain(ellie) if e["kind"] == "plan_declined"],
                    "emma": [e for e in await drain(emma) if e["kind"] == "plan_declined"],
                }
                expected = {
                    "kind": "plan_declined",
                    "run_id": run_id,
                    "plan_id": plan_id,
                    "person_id": "william",
                }
                assert got["sarah"] == [expected]
                assert got["ellie"] == [expected]
                assert got["emma"] == []  # not affected, not the reporter
                # the same decline again is not news
                assert (await decline(client, plan_id, "william")).status_code == 200
                again = [e for e in await drain(sarah) if e["kind"] == "plan_declined"]
                assert again == []
            await settle(app)

    asyncio.run(scenario())


def test_decliner_who_is_the_reporter_is_told_once(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            _run_id, plan_id, _ = await new_plan(client)  # sarah reported it
            notifier = app.state.wegotchu.notifier
            async with notifier.subscribe("sarah") as sarah:
                assert (await decline(client, plan_id, "sarah")).status_code == 200
                told = [e for e in await drain(sarah) if e["kind"] == "plan_declined"]
                assert len(told) == 1 and told[0]["person_id"] == "sarah"
            await settle(app)

    asyncio.run(scenario())


# ---- inbox --------------------------------------------------------------------------------


def test_inbox_lists_the_decline_and_stops_asking_for_the_declined_plan(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            await who("ellie")
            before = (await client.get("/me/inbox")).json()["items"]
            assert [(i["kind"], i["plan_id"]) for i in before] == [("approval_requested", plan_id)]
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            await who("ellie")
            items = (await client.get("/me/inbox")).json()["items"]
            declined = [i for i in items if i["kind"] == "plan_declined"]
            old_keys = {"kind", "run_id", "plan_id", "person_id"}
            assert [{k: v for k, v in i.items() if k in old_keys} for i in declined] == [
                {
                    "kind": "plan_declined",
                    "run_id": run_id,
                    "plan_id": plan_id,
                    "person_id": "william",
                }
            ]
            assert not any(
                i["kind"] == "approval_requested" and i["plan_id"] == plan_id for i in items
            )
            # someone who is not affected and did not report it hears nothing
            await who("emma")
            emma = (await client.get("/me/inbox")).json()["items"]
            assert not any(i["kind"] == "plan_declined" for i in emma)

    asyncio.run(scenario())


# ---- next plan ----------------------------------------------------------------------------


def test_decline_with_another_valid_plan_offers_it_and_starts_no_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            other = await free_emma_plan(household, run_id)
            # sarah approved the other plan earlier; that must survive the decline
            assert (await decide(client, other, "sarah")).status_code == 200
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["state"] == "declined"
            assert card["next_plan_id"] == other
            assert card["retrying"] is False and card["gave_up"] is False
            assert await retry_children(household, run_id) == []
            assert await approval_rows(household, other) == [
                {"person": "sarah", "decision": "approve", "decided_by": None}
            ]
            timeline = (await client.get("/thread")).json()
            item = next(i for i in timeline["items"] if i.get("run_id") == run_id)
            assert item["summary"] == "William can't this time. Here is another option."
            assert other in item["plan_ids"]

    asyncio.run(scenario())


def test_next_plan_is_the_lowest_score_open_one_that_skips_the_decliners_commitments(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            other = await free_emma_plan(household, run_id)
            for new_id, source, score in (
                ("cheap-william", plan_id, 1.0),  # cheaper, but still gives William the pickup
                ("cheap-emma", other, 2.0),  # the cheapest plan that leaves William alone
            ):
                await household.write(
                    "MATCH (r:Run)-[:PROPOSED]->(src:Plan {id: $src}) "
                    "CREATE (r)-[:PROPOSED]->(q:Plan {id: $new, score: $score, valid: true, "
                    "score_breakdown_json: '{}'}) "
                    "WITH src, q MATCH (src)-[:HAS_CHANGE]->(c:Change) "
                    "CREATE (q)-[:HAS_CHANGE]->(:Change {id: $new + c.id, kind: c.kind, "
                    "commitment_id: c.commitment_id, from_value: c.from_value, "
                    "to_value: c.to_value, version: c.version})",
                    {"src": source, "new": new_id, "score": score},
                )
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["next_plan_id"] == "cheap-emma"

    asyncio.run(scenario())


def test_the_reporter_is_told_even_when_the_plan_does_not_involve_them(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            await who("emma")
            run_id, plan_id, affected = await new_plan(client)  # Emma reported it
            assert "emma" not in affected
            notifier = app.state.wegotchu.notifier
            await who("william")
            async with notifier.subscribe("emma") as emma:
                assert (await decline(client, plan_id, "william")).status_code == 200
                told = [e for e in await drain(emma) if e["kind"] == "plan_declined"]
                assert told == [
                    {
                        "kind": "plan_declined",
                        "run_id": run_id,
                        "plan_id": plan_id,
                        "person_id": "william",
                    }
                ]
            await who("emma")
            items = (await client.get("/me/inbox")).json()["items"]
            assert [i["plan_id"] for i in items if i["kind"] == "plan_declined"] == [plan_id]
            await settle(app)

    asyncio.run(scenario())


# ---- the re-run ---------------------------------------------------------------------------


async def messages_of(household, run_id, agent):
    return await household.read(
        "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message {from_agent: $agent}) "
        "RETURN m.kind AS kind, m.public_text AS text",
        {"id": run_id, "agent": agent},
    )


def llm_for(state):
    return lambda log_: get_llm(state.settings, log_)


def test_decline_without_another_plan_starts_one_rerun_that_respects_it(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            await who("william")
            assert (await decline(client, plan_id, "william", "dentist at five")).status_code == 200
            await settle(app)
            children = await retry_children(household, run_id)
            assert len(children) == 1
            child = children[0]
            said = await messages_of(household, child, "william")
            assert {"kind": "reject", "text": "William said no: dentist at five"} in said
            assert not any(m["kind"] in ("accept", "counter") for m in said)
            body = (await client.get(f"/runs/{child}")).json()
            assert body["plans"]
            for plan in body["plans"]:
                gives_pickup = any(
                    c.get("commitment_id") == PICKUP and c.get("to_person_id") == "william"
                    for c in plan["changes"]
                )
                if gives_pickup:
                    assert plan["rejected_for"] == "declined" or not plan["valid"]
            old = (await client.get(f"/plans/{plan_id}/card")).json()
            assert old["retrying"] is False and old["gave_up"] is False
            assert old["next_plan_id"] is None
            items = (await client.get("/thread")).json()["items"]
            first = next(i for i in items if i.get("run_id") == run_id)
            assert first["summary"] == "That one didn't work for everyone, so we tried again."
            marked = await household.read(
                "MATCH (:Run {id: $id})-[:OVERRULED]->(o:Overrule) "
                "RETURN o.person_id AS person, o.plan_id AS plan, o.reason AS reason",
                {"id": run_id},
            )
            assert marked == [{"person": "william", "plan": plan_id, "reason": "dentist at five"}]

    asyncio.run(scenario())


def test_chain_stops_after_two_retries_and_says_talk_it_through(tmp_path):
    """Also the case where the only admin is the decliner: the system's re-runs still happen."""

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            notifier = app.state.wegotchu.notifier
            run_id, plan_id, _ = await new_plan(client)
            chain = [run_id]
            current_plan = plan_id
            for _ in range(MAX_DECLINE_RETRIES):
                assert (await decline(client, current_plan, "sarah")).status_code == 200
                await settle(app)
                kids = await retry_children(household, chain[-1])
                assert len(kids) == 1
                chain.append(kids[0])
                current_plan = await free_emma_plan(household, kids[0])
            assert len(chain) == 1 + MAX_DECLINE_RETRIES
            async with notifier.subscribe("sarah") as sarah:
                assert (await decline(client, current_plan, "sarah")).status_code == 200
                await settle(app)
                updates = [e for e in await drain(sarah) if e["kind"] == "run_updated"]
                assert [(e["run_id"], e["plan_id"]) for e in updates] == [(chain[-1], current_plan)]
            assert await retry_children(household, chain[-1]) == []
            card = (await client.get(f"/plans/{current_plan}/card")).json()
            assert card["gave_up"] is True and card["retrying"] is False
            assert card["next_plan_id"] is None
            first = (await client.get(f"/plans/{plan_id}/card")).json()
            assert first["gave_up"] is False  # a later run took over
            thread = (await client.get("/thread")).json()
            item = next(i for i in thread["items"] if i.get("run_id") == chain[-1])
            assert item["summary"] == GAVE_UP
            rows = await household.read(
                "MATCH (p:Plan) WHERE coalesce(p.applied, false) = true "
                "OR p.cancelled_at IS NOT NULL RETURN count(p) AS n"
            )
            assert rows == [{"n": 0}]

    asyncio.run(scenario())


def test_the_retry_count_survives_a_restart(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, plan_id, _ = await new_plan(client)
            chain = [run_id]
            current_plan = plan_id
            for _ in range(MAX_DECLINE_RETRIES):
                assert (await decline(client, current_plan, "sarah")).status_code == 200
                await settle(app)
                chain.append((await retry_children(household, chain[-1]))[0])
                current_plan = await free_emma_plan(household, chain[-1])
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            assert (await decline(client, current_plan, "sarah")).status_code == 200
            await settle(app)
            assert await retry_children(household, chain[-1]) == []
            card = (await client.get(f"/plans/{current_plan}/card")).json()
            assert card["gave_up"] is True

    asyncio.run(scenario())


def test_a_decliner_without_an_agent_is_filtered_from_candidates(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            run_id, plan0, _ = await new_plan(client)
            emma_plan = await free_emma_plan(household, run_id)
            assert (await client.post(f"/plans/{plan0}/cancel")).status_code == 200

            async def offered(rid):
                rows = await household.read(
                    "MATCH (:Run {id: $id})-[c:CALLED {tool: 'find_candidates'}]->(m:Message) "
                    "RETURN m.public_text AS text",
                    {"id": rid},
                )
                return " ".join(r["text"] for r in rows)

            assert '"emma"' in await offered(run_id)
            state.private.pop("emma")  # Emma has no agent now
            # the admin (Sarah) records Emma's decline for her
            response = await decline(client, emma_plan, "emma")
            assert response.status_code == 200, response.text
            await settle(app)
            child = (await retry_children(household, run_id))[0]
            assert await offered(child)  # the tool ran, it just had nobody to offer
            assert '"emma"' not in await offered(child)

    asyncio.run(scenario())


def test_the_system_retry_does_not_spend_the_hourly_run_quota(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)

            def spent():
                return {k: len(v) for k, v in state.limiter._buckets.get("run", {}).items()}

            before = spent()
            assert before == {"sarah": 1}
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            assert len(await retry_children(state.household, run_id)) == 1
            assert spent() == before

    asyncio.run(scenario())


def test_a_spent_daily_budget_starts_no_retry_and_shows_the_end_state(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)

            def spent():
                raise DailyBudgetSpent("spent")

            async def persist():
                return None

            state.budget = SimpleNamespace(ensure_available=spent, persist=persist)
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            assert await retry_children(household, run_id) == []
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["gave_up"] is True and card["retrying"] is False
            thread = (await client.get("/thread")).json()
            item = next(i for i in thread["items"] if i.get("run_id") == run_id)
            assert item["summary"] == GAVE_UP

    asyncio.run(scenario())


def test_a_decline_during_another_run_waits_and_starts_one_retry_afterwards(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            other = RunRecord("another-running-run")
            state.runs[other.run_id] = other
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            assert await retry_children(household, run_id) == []
            started = [r for r in state.runs.values() if getattr(r, "retry_of", None)]
            assert started == [], "a second run must not start while one is in progress"
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["retrying"] is True and card["gave_up"] is False
            # the other run ends the way a real one does: through the end of _execute
            other.text, other.reporter_id, other.mode = "x", "sarah", "baseline"
            await routes._execute(state, other, "x", "baseline", llm_for(state), "sarah")
            await settle(app)
            assert len(await retry_children(household, run_id)) == 1

    asyncio.run(scenario())


@pytest.fixture
def earlier_plans_stay_open(monkeypatch):
    """A newer run closes the earlier open plan; this test needs both to stay open."""

    async def keep(*_args):
        return None

    monkeypatch.setattr(routes, "supersede_earlier", keep)


def test_a_decline_in_one_run_leaves_the_plans_of_another_run_alone(
    tmp_path, earlier_plans_stay_open
):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            first_run, first_plan, _ = await new_plan(client)
            second_run, second_plan, _ = await new_plan(client)
            assert first_run != second_run
            await who("william")
            assert (await decline(client, first_plan, "william")).status_code == 200
            await settle(app)
            assert len(await retry_children(household, first_run)) == 1
            assert await retry_children(household, second_run) == []
            other = (await client.get(f"/plans/{second_plan}/card")).json()
            assert other["state"] == "open" and other["next_plan_id"] is None
            props = await household.read(
                "MATCH (p:Plan {id: $id}) RETURN p.rejected_for AS rejected", {"id": second_plan}
            )
            assert props == [{"rejected": None}]

    asyncio.run(scenario())


# ---- units --------------------------------------------------------------------------------


class _Household:
    async def read(self, cypher, params=None, **kw):
        return [{"name": "William"}]


class _Inner:
    def __init__(self):
        self.asked = []

    async def handle(self, request):
        self.asked.append(request.commitment_id)
        return "inner"


@pytest.mark.parametrize(
    ("reason", "text"),
    [(None, "William said not this time."), ("dentist", "William said no: dentist")],
)
def test_overruled_handle_text_with_and_without_a_reason(reason, text):
    async def scenario():
        inner = _Inner()
        handle = OverruledHandle(inner, _Household(), "william", {"c1"}, reason)
        reply = await handle.handle(SimpleNamespace(commitment_id="c1"))
        assert (reply.decision, reply.public_text) == ("REJECT", text)
        assert inner.asked == []
        assert await handle.handle(SimpleNamespace(commitment_id="c2")) == "inner"

    asyncio.run(scenario())


def test_decline_overrule_refuses_an_applied_run_and_writes_nothing(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            with pytest.raises(OverruleError) as refused:
                await record_decline_overrule(household, run_id, "william", plan["plan_id"], "no")
            assert refused.value.status == 409
            assert await household.read("MATCH (o:Overrule) RETURN count(o) AS n") == [{"n": 0}]

    asyncio.run(scenario())
