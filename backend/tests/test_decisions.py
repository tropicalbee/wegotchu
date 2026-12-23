"""S57: ADR-023 decisions. Veto, close time and reminder, deciding for an unjoined adult,
one applied plan supersedes the rest, one known state per plan, declines in the ledger."""

import asyncio
import itertools
import json
import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from backend.app.api import routes
from backend.app.planning import apply as apply_module
from backend.app.planning import reminders
from backend.app.planning.apply import (
    close_at_from_rows,
    plan_close_at,
    plan_state,
    plan_status,
    who_may_decide_for,
)
from backend.app.planning.models import PlanChange
from backend.app.planning.reminders import plan_reminder_loop, send_due_reminders
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done

PT = ZoneInfo("America/Los_Angeles")
STATES = ("applied", "superseded", "cancelled", "closed", "rejected", "declined", "open")
GYM = "emma-gym@wegotchu|2026-12-15"


# ---- helpers ------------------------------------------------------------------------------


class Who:
    """Switch the test client between household members, minting each token once."""

    def __init__(self, app, client):
        self.app, self.client = app, client
        self.headers = {"sarah": dict(client.headers)}
        self.tokens = {}

    async def __call__(self, person):
        if person not in self.headers:
            await use_member(self.app, self.client, person)
            self.headers[person] = dict(self.client.headers)
        self.client.headers.update(self.headers[person])
        return self.client

    def token(self, person):
        value = next(v for k, v in self.headers[person].items() if k.lower() == "authorization")
        return value.removeprefix("Bearer ")


def set_clock(app, instant):
    onboarding = app.state.wegotchu.onboarding
    onboarding._timezone = "America/Los_Angeles"
    onboarding.now = lambda: instant


async def decide(client, plan_id, person, decision="approve"):
    return await client.post(
        f"/plans/{plan_id}/approve", json={"person_id": person, "decision": decision}
    )


async def new_plan(client):
    run_id, _ = await run_to_done(client)
    run = (await client.get(f"/runs/{run_id}")).json()
    plan = run["plans"][0]
    return run_id, plan["plan_id"], plan["affected_people"]


async def approval_rows(household, plan_id):
    return await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) "
        "RETURN a.person_id AS person, a.decision AS decision, a.decided_by AS decided_by "
        "ORDER BY person",
        {"id": plan_id},
    )


async def plan_props(household, plan_id):
    rows = await household.read(
        "MATCH (p:Plan {id: $id}) RETURN coalesce(p.applied, false) AS applied, "
        "p.superseded_by AS superseded_by, p.reminded_at AS reminded_at",
        {"id": plan_id},
    )
    return rows[0]


async def close_of(household, plan_id):
    """The earliest recorded original start, read straight from the stored changes."""
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.from_value AS original",
        {"id": plan_id},
    )
    starts = [datetime.fromisoformat(json.loads(r["original"])["start"]) for r in rows]
    return min(starts)


async def inbox(client):
    body = (await client.get("/me/inbox")).json()
    return [(item["kind"], item.get("plan_id")) for item in body["items"]], body["items"]


async def clone_plan(household, source_id, new_id, *, extra_drop=None):
    """A second plan on the same run with the same changes (and optionally one more drop)."""
    await household.write(
        "MATCH (r:Run)-[:PROPOSED]->(p:Plan {id: $src}) "
        "CREATE (r)-[:PROPOSED]->(q:Plan {id: $new, score: 20.0, score_breakdown_json: '{}', valid: true}) "
        "WITH p, q MATCH (p)-[:HAS_CHANGE]->(c:Change) "
        "CREATE (q)-[:HAS_CHANGE]->(:Change {id: $new + '-' + c.id, kind: c.kind, "
        "commitment_id: c.commitment_id, from_value: c.from_value, to_value: c.to_value, "
        "version: c.version})",
        {"src": source_id, "new": new_id},
    )
    if extra_drop:
        rows = await household.read(
            "MATCH (c:Commitment {id: $id}) RETURN c.version AS version, c.owner_id AS owner_id, "
            "c.start AS start, c.end AS end",
            {"id": extra_drop},
        )
        row = rows[0]
        original = {
            "version": row["version"],
            "owner_id": row["owner_id"],
            "start": row["start"].isoformat(),
            "end": row["end"].isoformat(),
        }
        await household.write(
            "MATCH (q:Plan {id: $new}) CREATE (q)-[:HAS_CHANGE]->(:Change {id: $cid, kind: 'drop', "
            "commitment_id: $commitment, from_value: $original, to_value: $to_value, version: $version})",
            {
                "new": new_id,
                "cid": new_id + "-drop",
                "commitment": extra_drop,
                "original": json.dumps(original),
                "to_value": PlanChange(kind="drop", commitment_id=extra_drop).model_dump_json(),
                "version": row["version"],
            },
        )


async def run_started_at(household, plan_id):
    rows = await household.read(
        "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $id}) RETURN r.started_at AS at", {"id": plan_id}
    )
    return rows[0]["at"]


async def decides_for_edges(household, target):
    return await household.read(
        "MATCH (a:Person)-[:DECIDES_FOR]->(:Person {id: $id}) RETURN a.id AS id ORDER BY id",
        {"id": target},
    )


# ---- rule 1: veto -------------------------------------------------------------------------


def test_a_decline_is_a_veto_and_there_is_no_vote_count(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, affected = await new_plan(client)
            assert set(affected) == {"ellie", "sarah", "william"}
            for person, decision in (
                ("sarah", "approve"),
                ("ellie", "approve"),
                ("william", "decline"),
            ):
                await who(person)
                assert (await decide(client, plan_id, person, decision)).status_code == 200
            before = await approval_rows(household, plan_id)
            response = await client.post(f"/plans/{plan_id}/apply")
            assert (
                response.status_code == 409
                and response.json()["detail"] == "Someone still has to say yes."
            )
            assert (await plan_props(household, plan_id))["applied"] is False
            assert await approval_rows(household, plan_id) == before
            assert (await decide(client, plan_id, "william", "approve")).status_code == 200
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            assert (await plan_props(household, plan_id))["applied"] is True

    asyncio.run(scenario())


def test_three_of_four_approvals_is_still_not_enough(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            await clone_plan(household, plan_id, "four-way", extra_drop=GYM)
            card = (await client.get("/plans/four-way/card")).json()
            assert card["can_approve"] is True
            for person in ("sarah", "william", "ellie"):
                await who(person)
                assert (await decide(client, "four-way", person)).status_code == 200
            response = await client.post("/plans/four-way/apply")
            assert response.status_code == 409
            assert response.json()["detail"] == "Someone still has to say yes."
            assert (await plan_props(household, "four-way"))["applied"] is False

    asyncio.run(scenario())


# ---- rule 3: close time -------------------------------------------------------------------


def test_close_at_from_rows_and_plan_close_at_agree(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            _run_id, plan_id, _ = await new_plan(client)
            row = next(
                r for r in await routes._notification_plans(household) if r["plan_id"] == plan_id
            )
            originals = [json.loads(c["original"] or "{}") for c in row["changes"] if c["id"]]
            from_rows = close_at_from_rows(originals, row["started_at"], PT)
            from_graph = await plan_close_at(household, plan_id)
            assert from_rows == from_graph == await close_of(household, plan_id)
            assert from_graph == datetime(2026, 12, 15, 16, 45, tzinfo=PT)

    asyncio.run(scenario())


def test_close_at_from_rows_rules():
    started = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    early = {"start": "2026-12-15T16:45:00-08:00"}
    late = {"start": "2026-12-15T17:30:00-08:00"}
    # the earliest start wins, compared as instants (the +00:00 one is 16:00 in Pacific)
    assert close_at_from_rows(
        [late, {"start": "2026-12-16T00:00:00+00:00"}, early], started, PT
    ) == (datetime(2026, 12, 16, 0, 0, tzinfo=UTC))
    assert close_at_from_rows([{}, late], started, PT) == datetime(2026, 12, 15, 17, 30, tzinfo=PT)
    # no recorded start: the start of the day after the trigger's day, in the household zone
    assert close_at_from_rows([{}], started, PT, trigger_day=date(2026, 12, 15)) == datetime(
        2026, 12, 16, 0, 0, tzinfo=PT
    )
    # neither: the run start plus the fallback window
    assert close_at_from_rows([], started, PT) == started + timedelta(
        hours=apply_module.PLAN_FALLBACK_OPEN_HOURS
    )
    assert apply_module.PLAN_FALLBACK_OPEN_HOURS == 72


def test_plan_state_priority_order():
    order = ("applied", "superseded", "cancelled", "closed", "rejected", "declined")
    for values in itertools.product((False, True), repeat=len(order)):
        flags = dict(zip(order, values, strict=True))
        expected = next((name for name in order if flags[name]), "open")
        assert plan_state(**flags) == expected, flags


def test_household_now_is_pinned_without_a_timezone_and_real_with_one(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            onboarding = app.state.wegotchu.onboarding
            assert onboarding._timezone is None
            pinned = onboarding.household_now()
            assert pinned == datetime(2026, 12, 15, 6, 0, tzinfo=PT)
            assert pinned.utcoffset() is not None
            assert onboarding.household_day() == date(2026, 12, 15)
            instant = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)
            set_clock(app, instant)
            assert onboarding.household_now() == instant
            assert onboarding.household_now().utcoffset() == timedelta(hours=-8)
            assert onboarding.household_day() == date(2026, 12, 19)

    asyncio.run(scenario())


def test_seed_plan_is_never_closed_without_a_saved_timezone(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            _run_id, plan_id, _ = await new_plan(client)
            now = app.state.wegotchu.onboarding.household_now()
            state, close_at = await plan_status(household, plan_id, now)
            assert state == "open" and now < close_at
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["closed"] is False and card["state"] == "open"

    asyncio.run(scenario())


@pytest.fixture
def earlier_plans_stay_open(monkeypatch):
    """A newer run closes the earlier open plan; this test needs both to stay open."""

    async def keep(*_args):
        return None

    monkeypatch.setattr(routes, "supersede_earlier", keep)


def test_a_plan_closes_at_its_first_change_not_at_the_end_of_the_day(
    tmp_path, earlier_plans_stay_open
):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            _run_two, plan_two, _ = await new_plan(client)
            close = await close_of(household, plan_id)
            # first change starts later today: still open, approve and apply work
            set_clock(app, close - timedelta(hours=1))
            plan = await approve_all(app, client, run_id)
            assert plan["plan_id"] == plan_id
            await who("sarah")
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            assert (await plan_props(household, plan_id))["applied"] is True
            # the same day, but the first change started two hours ago: the day rule left it open
            set_clock(app, close + timedelta(hours=2))
            assert close.date() == (close + timedelta(hours=2)).date()
            assert app.state.wegotchu.onboarding.household_day() == close.date()
            await who("sarah")
            before = await approval_rows(household, plan_two)
            response = await decide(client, plan_two, "sarah")
            assert response.status_code == 409
            assert response.json()["detail"] == "It’s too late to answer this one."
            assert await approval_rows(household, plan_two) == before

    asyncio.run(scenario())


def test_at_the_close_instant_everything_is_refused_and_the_inbox_empties(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            close = await close_of(household, plan_id)
            await who("william")
            set_clock(app, close - timedelta(minutes=1))
            assert (await decide(client, plan_id, "william")).status_code == 200
            # Sarah has not answered, so the request is in her inbox until the close instant
            await who("sarah")
            kinds, _ = await inbox(client)
            assert ("approval_requested", plan_id) in kinds
            set_clock(app, close)
            before = await approval_rows(household, plan_id)
            for decision in ("approve", "decline"):
                response = await decide(client, plan_id, "sarah", decision)
                assert response.status_code == 409
                assert response.json()["detail"] == "It’s too late to answer this one."
            response = await client.post(f"/plans/{plan_id}/apply")
            assert response.status_code == 409
            assert response.json()["detail"] == "It’s too late to answer this one."
            assert await approval_rows(household, plan_id) == before
            assert (await plan_props(household, plan_id))["applied"] is False
            kinds, _ = await inbox(client)
            assert plan_id not in [plan for _kind, plan in kinds]
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["closed"] is True and card["expired"] is True and card["state"] == "closed"
            assert card["can_approve"] is False and card["ready_to_apply"] is False
            assert card["status_text"] == "No answer came in time. This plan is closed."

    asyncio.run(scenario())


def test_plan_with_no_recorded_start_and_no_trigger_closes_after_the_fallback(
    tmp_path, monkeypatch
):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            household = app.state.wegotchu.household
            await household.write(
                "MATCH (c:Commitment {id: $id}) "
                "CREATE (r:Run {id: 'bare-run', mode: 'graph', started_at: datetime($now)}) "
                "CREATE (p:Plan {id: 'bare-plan', score: 1.0, score_breakdown_json: '{}', valid: true}) "
                "CREATE (r)-[:PROPOSED]->(p) "
                "CREATE (p)-[:HAS_CHANGE]->(:Change {id: 'bare-change', kind: 'drop', "
                "commitment_id: $id, from_value: '{}', to_value: $to_value, version: 1})",
                {
                    "id": GYM,
                    "now": "2026-12-15T10:00:00+00:00",
                    "to_value": PlanChange(kind="drop", commitment_id=GYM).model_dump_json(),
                },
            )
            monkeypatch.setattr(apply_module, "PLAN_FALLBACK_OPEN_HOURS", 1)
            started = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
            assert await plan_close_at(household, "bare-plan") == started + timedelta(hours=1)
            state, _ = await plan_status(household, "bare-plan", started + timedelta(minutes=59))
            assert state == "open"
            state, _ = await plan_status(household, "bare-plan", started + timedelta(hours=1))
            assert state == "closed"

    asyncio.run(scenario())


# ---- invariant: one known state ------------------------------------------------------------


def test_every_plan_is_in_exactly_one_state_and_the_card_agrees(tmp_path, earlier_plans_stay_open):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            # open
            _r, open_id, _ = await new_plan(client)
            # declined
            _r, declined_id, _ = await new_plan(client)
            await who("william")
            assert (await decide(client, declined_id, "william", "decline")).status_code == 200
            # S58: the decline starts a re-run; let it finish before the next run is asked for
            state = app.state.wegotchu
            while state.tasks or any(not r.finished for r in state.runs.values()):
                await asyncio.sleep(0.05)
            # cancelled
            await who("sarah")
            _r, cancelled_id, _ = await new_plan(client)
            assert (await client.post(f"/plans/{cancelled_id}/cancel")).status_code == 200
            # rejected through an overrule of Ellie's counter
            old_run, rejected_id, _ = await new_plan(client)
            run = (await client.get(f"/runs/{old_run}")).json()
            message = next(
                m for m in run["messages"] if m["from_agent"] == "ellie" and m["kind"] == "counter"
            )
            await who("ellie")
            overrule = await client.post(
                f"/runs/{old_run}/overrule", json={"message_id": message["id"]}
            )
            assert overrule.status_code == 202
            await client.get(f"/runs/{overrule.json()['run_id']}/stream")
            # applied, and the clone left behind is superseded
            await who("sarah")
            applied_run, applied_id, _ = await new_plan(client)
            await clone_plan(household, applied_id, "sibling")
            await approve_all(app, client, applied_run)
            await who("sarah")
            assert (await client.post(f"/plans/{applied_id}/apply")).status_code == 200

            expected_now = {
                open_id: "open",
                declined_id: "declined",
                cancelled_id: "cancelled",
                rejected_id: "rejected",
                applied_id: "applied",
                "sibling": "superseded",
            }
            now = app.state.wegotchu.onboarding.household_now()
            for plan_id, expected in expected_now.items():
                state, _ = await plan_status(household, plan_id, now)
                assert state == expected, plan_id
                card = (await client.get(f"/plans/{plan_id}/card")).json()
                assert card["state"] == expected
                flags = {
                    "applied": card["applied"],
                    "superseded": card["superseded"],
                    "cancelled": card["cancelled"],
                    "closed": card["closed"],
                }
                assert sum(flags.values()) == (1 if expected in flags else 0), (plan_id, flags)
                if expected in flags:
                    assert flags[expected] is True
            # past the close time only the terminal states keep their name; the rest close
            late = await close_of(household, open_id) + timedelta(hours=1)
            set_clock(app, late)
            expected_late = {
                **expected_now,
                open_id: "closed",
                declined_id: "closed",
                rejected_id: "closed",
            }
            for plan_id, expected in expected_late.items():
                state, _ = await plan_status(household, plan_id, late)
                assert state == expected, plan_id
                assert (await client.get(f"/plans/{plan_id}/card")).json()["state"] == expected
            assert set(expected_late.values()) <= set(STATES)

    asyncio.run(scenario())


def test_clock_sweep_never_leaves_a_plan_open_after_it_closes(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            _r, plan_id, _ = await new_plan(client)
            close = await close_of(household, plan_id)
            instant = close - timedelta(hours=3)
            seen = set()
            while instant <= close + timedelta(hours=1):
                set_clock(app, instant)
                state, closes_at = await plan_status(household, plan_id, instant)
                card = (await client.get(f"/plans/{plan_id}/card")).json()
                assert state in STATES and card["state"] == state
                assert datetime.fromisoformat(card["closes_at"]) == closes_at == close
                if instant >= close:
                    assert state == "closed" and card["closed"] is True
                else:
                    assert state not in ("closed",) and card["closed"] is False
                seen.add(state)
                instant += timedelta(minutes=15)
            assert seen == {"open", "closed"}

    asyncio.run(scenario())


# ---- rule 3: reminder ---------------------------------------------------------------------


def test_reminder_goes_once_to_people_who_have_not_decided(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household, notifier = state.household, state.notifier
            who = Who(app, client)
            _r, plan_id, _ = await new_plan(client)
            close = await close_of(household, plan_id)
            await who("sarah")
            assert (await decide(client, plan_id, "sarah")).status_code == 200
            async with (
                notifier.subscribe("sarah") as sarah,
                notifier.subscribe("william") as william,
                notifier.subscribe("ellie") as ellie,
            ):
                assert (
                    await send_due_reminders(household, notifier, close - timedelta(minutes=61))
                    == 0
                )
                assert (await plan_props(household, plan_id))["reminded_at"] is None
                assert (
                    await send_due_reminders(household, notifier, close - timedelta(minutes=60))
                    == 1
                )
                marked = (await plan_props(household, plan_id))["reminded_at"]
                assert marked is not None
                for person in (william, ellie):
                    event = await asyncio.wait_for(anext(person), 1)
                    assert event["kind"] == "approval_reminder" and event["plan_id"] == plan_id
                    assert set(event) == {"kind", "run_id", "plan_id"}
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(anext(sarah), 0.1)
                assert (
                    await send_due_reminders(household, notifier, close - timedelta(minutes=30))
                    == 0
                )
                assert (await plan_props(household, plan_id))["reminded_at"] == marked

    asyncio.run(scenario())


def test_no_reminder_after_close_and_one_for_a_plan_born_in_its_last_hour(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household, notifier = state.household, state.notifier
            _r, late_plan, _ = await new_plan(client)
            close = await close_of(household, late_plan)
            assert await send_due_reminders(household, notifier, close) == 0
            assert await send_due_reminders(household, notifier, close + timedelta(minutes=5)) == 0
            assert (await plan_props(household, late_plan))["reminded_at"] is None
            # born inside the last hour: the first pass reminds it, the second does not
            assert await send_due_reminders(household, notifier, close - timedelta(minutes=30)) == 1
            assert await send_due_reminders(household, notifier, close - timedelta(minutes=29)) == 0

    asyncio.run(scenario())


def test_reminder_loop_runs_each_pass_and_survives_a_failing_pass(monkeypatch, caplog):
    calls = []

    async def sender(household, notifier, now):
        calls.append(now)
        if len(calls) == 1:
            raise RuntimeError("store busy")
        return 0

    monkeypatch.setattr(reminders, "send_due_reminders", sender)
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            raise asyncio.CancelledError

    clock = datetime(2026, 12, 15, 12, 0, tzinfo=PT)
    state = SimpleNamespace(
        household=object(),
        notifier=object(),
        onboarding=SimpleNamespace(household_now=lambda: clock),
    )

    async def scenario():
        with caplog.at_level(logging.ERROR), pytest.raises(asyncio.CancelledError):
            await plan_reminder_loop(state, sleep=sleep, interval_s=7)

    asyncio.run(scenario())
    assert len(calls) == 3 and all(call == clock for call in calls)
    assert slept == [7, 7, 7]
    assert any(
        "store busy" in (r.exc_text or "") or "reminder" in r.message for r in caplog.records
    )


def test_reminder_loop_is_started_with_the_app(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            task = app.state.plan_reminders
            assert isinstance(task, asyncio.Task) and not task.done()

    asyncio.run(scenario())


# ---- rule 4: deciding for an adult who never joined ----------------------------------------


async def setup_ellie_plan(app, client):
    """A fresh plan with Ellie unjoined; Sarah is the signed-in admin."""
    run_id, plan_id, _ = await new_plan(client)
    household = app.state.wegotchu.household
    assert "ellie" not in await app.state.wegotchu.auth.signed_in_ids()
    return run_id, plan_id, household


def test_proxy_tier_then_admin_last_resort_then_cleared(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            await who("william")
            await who("emma")
            await household.write(
                "MATCH (a:Person {id: 'emma'}), (b:Person {id: 'ellie'}) CREATE (a)-[:CARES_FOR]->(b)"
            )
            await who("sarah")
            patch = await client.patch("/household/people/ellie", json={"proxy_id": "william"})
            assert patch.status_code == 200, patch.text
            assert await decides_for_edges(household, "ellie") == [{"id": "william"}]
            # the card tells each viewer what they may do
            for person, expected in (("william", ["ellie"]), ("emma", []), ("sarah", ["ellie"])):
                await who(person)
                card = (await client.get(f"/plans/{plan_id}/card")).json()
                assert [row["person_id"] for row in card["decide_for"]] == expected, person
            # the carer who is not the proxy is shut out; nothing written
            await who("emma")
            response = await decide(client, plan_id, "ellie")
            assert (
                response.status_code == 403 and response.json()["detail"] == "person scope denied"
            )
            assert await approval_rows(household, plan_id) == []
            # the proxy decides
            await who("william")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            rows = await approval_rows(household, plan_id)
            assert rows == [{"person": "ellie", "decision": "approve", "decided_by": "william"}]
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            row = next(r for r in card["approvals"] if r["person_id"] == "ellie")
            assert row["decided_by"] == "william" and row["decided_by_name"] == "William"
            assert row["note"] == "William decided for Ellie"
            # an admin may always decide as the last resort, and the note names the admin
            await who("sarah")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            row = next(r for r in card["approvals"] if r["person_id"] == "ellie")
            assert row["note"] == "Sarah decided for Ellie"
            # the plan applies once the others approve for themselves
            assert (await decide(client, plan_id, "sarah")).status_code == 200
            await who("william")
            assert (await decide(client, plan_id, "william")).status_code == 200
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            # clearing the proxy removes the edge and opens the carer tier
            await who("sarah")
            cleared = await client.patch("/household/people/ellie", json={"proxy_id": ""})
            assert cleared.status_code == 200
            assert await decides_for_edges(household, "ellie") == []
            allowed = await who_may_decide_for(
                household, await app.state.wegotchu.auth.signed_in_ids(), "ellie"
            )
            assert {"william", "emma", "sarah"} <= allowed

    asyncio.run(scenario())


def test_carer_tier_and_the_admin_tier(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            await who("emma")
            await who("william")
            await who("sarah")
            # carer tier: William cares for Ellie and is joined; Emma is neither carer nor admin
            await who("emma")
            response = await decide(client, plan_id, "ellie")
            assert response.status_code == 403
            assert await approval_rows(household, plan_id) == []
            await who("william")
            assert (await decide(client, plan_id, "ellie", "decline")).status_code == 200
            # a second carer may also decide, and an admin who is not a carer still may
            await household.write(
                "MATCH (a:Person {id: 'emma'}), (b:Person {id: 'ellie'}) CREATE (a)-[:CARES_FOR]->(b)"
            )
            await who("emma")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            rows = await approval_rows(household, plan_id)
            assert rows == [{"person": "ellie", "decision": "approve", "decided_by": "emma"}]
            await who("sarah")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            # admin tier: with the only carers unreachable, the admin decides and a member may not
            await household.write("MATCH (:Person)-[c:CARES_FOR]->(:Person {id: 'ellie'}) DELETE c")
            await who("emma")
            assert (await decide(client, plan_id, "ellie")).status_code == 403
            await who("sarah")
            assert (await decide(client, plan_id, "ellie")).status_code == 200

    asyncio.run(scenario())


def test_a_proxy_who_lost_their_token_or_became_a_guest_is_skipped(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            await who("william")
            await who("emma")
            await household.write(
                "MATCH (a:Person {id: 'emma'}), (b:Person {id: 'ellie'}) CREATE (a)-[:CARES_FOR]->(b)"
            )
            await who("sarah")
            assert (
                await client.patch("/household/people/ellie", json={"proxy_id": "william"})
            ).status_code == 200
            await app.state.wegotchu.auth.revoke(who.token("william"))
            signed_in = await app.state.wegotchu.auth.signed_in_ids()
            assert "william" not in signed_in
            allowed = await who_may_decide_for(household, signed_in, "ellie")
            assert "emma" in allowed and "william" not in allowed
            await who("emma")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            # a guest carer is not reachable: the proxy edit refuses guests and the route shuts them out
            await household.write("MATCH (p:Person {id: 'emma'}) SET p.guest = true")
            await who("sarah")
            refused = await client.patch("/household/people/ellie", json={"proxy_id": "emma"})
            assert refused.status_code == 422
            await who("emma")
            assert (await decide(client, plan_id, "ellie", "decline")).status_code == 403
            assert (await approval_rows(household, plan_id))[0]["decision"] == "approve"

    asyncio.run(scenario())


def test_proxy_edit_rules(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            household = app.state.wegotchu.household
            await who("william")
            await who("emma")
            await who("sarah")
            ok = await client.patch("/household/people/ellie", json={"proxy_id": "william"})
            assert ok.status_code == 200
            await household.write("MATCH (p:Person {id: 'emma'}) SET p.guest = true")
            bad = (
                "ellie",  # the target themself, also unjoined
                "sophie",  # a dependent
                "emma",  # a guest
                "nobody",  # unknown
            )
            for proxy in bad:
                response = await client.patch("/household/people/ellie", json={"proxy_id": proxy})
                assert response.status_code == 422, proxy
                assert (
                    response.json()["detail"]
                    == "proxy must be a joined adult other than this person"
                )
                assert await decides_for_edges(household, "ellie") == [{"id": "william"}], proxy
            # a person without a token is not joined either
            await household.write("MATCH (p:Person {id: 'emma'}) SET p.guest = false")
            unjoined = await client.patch("/household/people/william", json={"proxy_id": "ellie"})
            assert unjoined.status_code == 422
            assert await decides_for_edges(household, "william") == []
            # a non-admin may not send it, even on their own record; nothing is written
            await who("emma")
            response = await client.patch("/household/people/emma", json={"proxy_id": "william"})
            assert response.status_code == 403
            assert await decides_for_edges(household, "emma") == []
            # replacing leaves exactly one edge; other fields of the same patch still work
            await who("sarah")
            both = await client.patch(
                "/household/people/ellie", json={"proxy_id": "sarah", "role": "grandmother"}
            )
            assert both.status_code == 200 and both.json()["role"] == "grandmother"
            assert await decides_for_edges(household, "ellie") == [{"id": "sarah"}]
            plain = await client.patch("/household/people/ellie", json={"role": "gran"})
            assert plain.status_code == 200 and plain.json()["role"] == "gran"
            assert await decides_for_edges(household, "ellie") == [{"id": "sarah"}]

    asyncio.run(scenario())


def test_who_may_decide_for_is_empty_for_a_joined_target_and_when_nobody_is_reachable(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            household = app.state.wegotchu.household
            await who("william")
            signed_in = await app.state.wegotchu.auth.signed_in_ids()
            assert signed_in == {"sarah", "william"}
            assert await who_may_decide_for(household, signed_in, "william") == set()
            assert await who_may_decide_for(household, signed_in, "sarah") == set()
            assert await who_may_decide_for(household, signed_in, "ellie") == {"sarah", "william"}
            assert await who_may_decide_for(household, {"emma"}, "ellie") == set()
            assert await who_may_decide_for(household, set(), "ellie") == set()
            # the target is never their own decider
            assert await who_may_decide_for(household, {"ellie", "emma"}, "ellie") == set()

    asyncio.run(scenario())


def test_deciding_for_someone_is_refused_when_they_can_decide_or_are_not_affected(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            await who("william")
            await who("sarah")
            # William has a token and an agent: nobody decides for him, an admin included
            response = await decide(client, plan_id, "william")
            assert (
                response.status_code == 403 and response.json()["detail"] == "person scope denied"
            )
            # a dependent has no vote, for an admin as well
            response = await decide(client, plan_id, "sophie")
            assert response.status_code == 422
            assert response.json()["detail"] == "person is not affected by this plan"
            # a person the plan does not touch (Emma has not joined yet)
            response = await decide(client, plan_id, "emma")
            assert response.status_code == 422
            assert await approval_rows(household, plan_id) == []
            # a non-admin non-carer member for the unjoined Ellie
            await who("william")
            await household.write("MATCH (:Person)-[c:CARES_FOR]->(:Person {id: 'ellie'}) DELETE c")
            await who("emma")
            assert (await decide(client, plan_id, "ellie")).status_code == 403
            assert await approval_rows(household, plan_id) == []

    asyncio.run(scenario())


def test_a_guest_cannot_decide_for_someone_else(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            await who("william")
            await household.write("MATCH (p:Person {id: 'william'}) SET p.guest = true")
            response = await decide(client, plan_id, "ellie")
            assert response.status_code == 403
            assert await approval_rows(household, plan_id) == []
            # a guest still decides for themselves
            assert (await decide(client, plan_id, "william")).status_code == 200

    asyncio.run(scenario())


def test_ellie_joins_later_and_her_own_decision_replaces_the_proxy_record(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, household = await setup_ellie_plan(app, client)
            assert (await decide(client, plan_id, "ellie", "decline")).status_code == 200
            ledger = (await client.get("/ledger")).json()["people"]
            assert {p["person_id"]: p["declined"] for p in ledger}["ellie"] == 1
            rows = await approval_rows(household, plan_id)
            assert rows == [{"person": "ellie", "decision": "decline", "decided_by": "sarah"}]
            await who("ellie")
            assert (await decide(client, plan_id, "ellie")).status_code == 200
            rows = await approval_rows(household, plan_id)
            assert rows == [{"person": "ellie", "decision": "approve", "decided_by": None}]

    asyncio.run(scenario())


# ---- rule 5: one applied plan supersedes the rest -------------------------------------------


def test_applying_a_plan_supersedes_the_rest_of_its_run_only(tmp_path, earlier_plans_stay_open):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            await clone_plan(household, plan_id, "sibling-a")
            await clone_plan(household, plan_id, "sibling-b")
            other_run, other_plan, _ = await new_plan(client)
            await who("sarah")
            # before the apply the siblings are approvable
            for sibling in ("sibling-a", "sibling-b"):
                card = (await client.get(f"/plans/{sibling}/card")).json()
                assert card["can_approve"] is True and card["superseded"] is False
            await approve_all(app, client, run_id)
            await who("sarah")
            kinds, _ = await inbox(client)
            assert ("approval_requested", "sibling-a") in kinds
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            query = await client.post(
                "/query",
                json={
                    "cypher": "MATCH (p:Plan) WHERE p.superseded_by IS NOT NULL "
                    "RETURN p.id AS id, p.superseded_by AS by ORDER BY id LIMIT 10"
                },
            )
            assert query.status_code == 200, query.text
            rows = query.json()["rows"]
            run_plans = (await client.get(f"/runs/{run_id}")).json()["plans"]
            others = {p["plan_id"] for p in run_plans} - {plan_id}
            assert {"sibling-a", "sibling-b"} < others
            assert {r["id"]: r["by"] for r in rows} == {pid: plan_id for pid in others}
            for sibling in ("sibling-a", "sibling-b"):
                before = await approval_rows(household, sibling)
                for response in (
                    await decide(client, sibling, "sarah"),
                    await decide(client, sibling, "sarah", "decline"),
                    await client.post(f"/plans/{sibling}/apply"),
                ):
                    assert response.status_code == 409
                    assert response.json()["detail"] == "Another plan replaced this one."
                assert await approval_rows(household, sibling) == before
                card = (await client.get(f"/plans/{sibling}/card")).json()
                assert card["superseded"] is True and card["superseded_by"] == plan_id
                assert card["state"] == "superseded"
                assert (await client.post(f"/plans/{sibling}/cancel")).status_code == 200
                assert (await plan_props(household, sibling))["superseded_by"] == plan_id
            kinds, _ = await inbox(client)
            assert "sibling-a" not in [plan for _kind, plan in kinds]
            # a plan of another run is untouched
            props = await plan_props(household, other_plan)
            assert props["superseded_by"] is None and props["applied"] is False
            assert other_run != run_id

    asyncio.run(scenario())


def test_a_failed_apply_supersedes_nothing(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, plan_id, _ = await new_plan(client)
            await clone_plan(household, plan_id, "sibling-a")
            await approve_all(app, client, run_id)
            await household.write(
                "MATCH (c:Commitment {id: 'sophie-pickup@wegotchu|2026-12-15'}) "
                "SET c.version = c.version + 1"
            )
            response = await client.post(f"/plans/{plan_id}/apply")
            assert response.status_code == 409
            assert (
                response.json()["detail"]
                == "Something in the calendars changed since this plan was made. Ask wegotchu again."
            )
            assert (await plan_props(household, "sibling-a"))["superseded_by"] is None
            assert (await plan_props(household, plan_id))["applied"] is False

    asyncio.run(scenario())


# ---- rule 6: changing a vote --------------------------------------------------------------


def test_a_vote_can_change_until_the_plan_is_applied_closed_or_superseded(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            await clone_plan(household, plan_id, "sibling")
            await who("william")
            for decision in ("approve", "decline", "approve"):
                assert (await decide(client, plan_id, "william", decision)).status_code == 200
            assert await approval_rows(household, plan_id) == [
                {"person": "william", "decision": "approve", "decided_by": None}
            ]
            # closed
            close = await close_of(household, plan_id)
            set_clock(app, close)
            response = await decide(client, plan_id, "william", "decline")
            assert response.status_code == 409
            assert (await approval_rows(household, plan_id))[0]["decision"] == "approve"
            set_clock(app, close - timedelta(hours=1))
            # applied
            await approve_all(app, client, run_id)
            await who("sarah")
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            before = await approval_rows(household, plan_id)
            await who("william")
            response = await decide(client, plan_id, "william", "decline")
            assert response.status_code == 409
            assert await approval_rows(household, plan_id) == before
            # superseded
            before = await approval_rows(household, "sibling")
            response = await decide(client, "sibling", "william", "decline")
            assert response.status_code == 409
            assert await approval_rows(household, "sibling") == before

    asyncio.run(scenario())


# ---- rule 7: ledger -----------------------------------------------------------------------


def ledger_by_person(body):
    return {p["person_id"]: p for p in body["people"]}


def test_ledger_counts_declines_without_changing_the_fairness_numbers(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            await who("sarah")
            before = ledger_by_person((await client.get("/ledger")).json())
            assert all(p["declined"] == 0 for p in before.values())
            await who("william")
            assert (await decide(client, plan_id, "william", "decline")).status_code == 200
            after = ledger_by_person((await client.get("/ledger")).json())
            assert {k: p["declined"] for k, p in after.items()}["william"] == 1
            assert sum(p["declined"] for p in after.values()) == 1
            for person, entry in after.items():
                for key in ("load", "covered", "total", "overloaded"):
                    assert entry[key] == before[person][key], (person, key)
            # a decline 29 days before the household clock is outside the window
            now = app.state.wegotchu.onboarding.household_now()
            old = (now - timedelta(days=29)).astimezone(UTC).isoformat()
            await household.write(
                "MATCH (p:Plan {id: $id}) CREATE (p)-[:APPROVED_BY]->"
                "(:Approval {person_id: 'emma', decision: 'decline', ts: datetime($ts)})",
                {"id": plan_id, "ts": old},
            )
            counted = ledger_by_person((await client.get("/ledger")).json())
            assert counted["emma"]["declined"] == 0
            recent = (now - timedelta(days=27)).astimezone(UTC).isoformat()
            await household.write(
                "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'emma'}) "
                "SET a.ts = datetime($ts)",
                {"id": plan_id, "ts": recent},
            )
            assert ledger_by_person((await client.get("/ledger")).json())["emma"]["declined"] == 1
            # changing the vote to approve takes william back to zero
            assert (await decide(client, plan_id, "william", "approve")).status_code == 200
            assert (
                ledger_by_person((await client.get("/ledger")).json())["william"]["declined"] == 0
            )

    asyncio.run(scenario())


# ---- rule 8: dependents -------------------------------------------------------------------


def test_dependents_have_no_vote_and_the_plan_is_ready_when_the_adults_approve(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, plan_id, affected = await new_plan(client)
            assert "sophie" not in affected
            response = await decide(client, plan_id, "sophie")
            assert response.status_code == 422
            assert await approval_rows(household, plan_id) == []
            await approve_all(app, client, run_id)
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["ready_to_apply"] is True

    asyncio.run(scenario())


# ---- worst cases --------------------------------------------------------------------------


def test_worst_case_a_nobody_can_answer(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            who = Who(app, client)
            _run_id, plan_id, affected = await new_plan(client)
            close = await close_of(household, plan_id)
            await who("emma")
            await who("sarah")

            async def only_emma():
                return {"emma"}

            state.auth.signed_in_ids = only_emma
            await who("emma")
            set_clock(app, close - timedelta(hours=2))
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["state"] == "open" and card["can_approve"] is False
            assert card["decide_for"] == [] and card["ready_to_apply"] is False
            assert card["status_text"] == (
                "No one in this household can answer for this plan. It closes at 16:45."
            )
            assert datetime.fromisoformat(card["closes_at"]) == close
            for person in affected:
                response = await decide(client, plan_id, person)
                assert (
                    response.status_code == 403
                    and response.json()["detail"] == "person scope denied"
                )
            assert await approval_rows(household, plan_id) == []
            # the reminder pass still marks the plan once; nobody is subscribed to hear it
            assert (
                await send_due_reminders(household, state.notifier, close - timedelta(minutes=30))
                == 1
            )
            assert (
                await send_due_reminders(household, state.notifier, close - timedelta(minutes=29))
                == 0
            )
            # past the close time it is closed, off the inbox and refuses everything
            set_clock(app, close + timedelta(minutes=1))
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["state"] == "closed" and card["closed"] is True
            kinds, _ = await inbox(client)
            assert plan_id not in [plan for _kind, plan in kinds]
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code in (403, 409)
            await who("sarah")
            assert (await decide(client, plan_id, "sarah")).status_code == 409
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 409

    asyncio.run(scenario())


def test_worst_case_b_the_only_admin_declined(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, affected = await new_plan(client)
            await who("william")
            # William is an admin as well as Sarah, so Sarah's approval is her own to give
            for person in affected:
                await who(person)
                decision = "decline" if person == "sarah" else "approve"
                assert (await decide(client, plan_id, person, decision)).status_code == 200
            await who("sarah")
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["state"] == "declined"
            response = await client.post(f"/plans/{plan_id}/apply")
            assert (
                response.status_code == 409
                and response.json()["detail"] == "Someone still has to say yes."
            )
            # no admin can decide for a person who has a live token, so the veto stands
            await who("william")
            response = await decide(client, plan_id, "sarah", "approve")
            assert response.status_code == 403
            assert {r["person"]: r["decision"] for r in await approval_rows(household, plan_id)}[
                "sarah"
            ] == "decline"
            # positive: the admin re-approves and applies
            await who("sarah")
            assert (await decide(client, plan_id, "sarah", "approve")).status_code == 200
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
            assert run_id

    asyncio.run(scenario())


def test_worst_case_b_without_a_change_of_heart_the_plan_closes(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            await who("sarah")
            assert (await decide(client, plan_id, "sarah", "decline")).status_code == 200
            close = await close_of(household, plan_id)
            set_clock(app, close)
            state, _ = await plan_status(household, plan_id, close)
            assert state == "closed"
            assert (await decide(client, plan_id, "sarah", "approve")).status_code == 409

    asyncio.run(scenario())


def test_worst_case_c_a_plan_born_closed(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            who = Who(app, client)
            await who("william")
            await who("sarah")
            set_clock(app, datetime(2026, 12, 15, 23, 0, tzinfo=PT))
            published = []
            real_publish = state.notifier.publish

            def spy(people, event):
                published.append(event)
                real_publish(people, event)

            state.notifier.publish = spy
            run_id, plan_id, _ = await new_plan(client)
            assert [e for e in published if e["kind"] == "approval_requested"] == []
            now = state.onboarding.household_now()
            assert (await plan_status(household, plan_id, now))[0] == "closed"
            kinds, _ = await inbox(client)
            assert plan_id not in [plan for _kind, plan in kinds]
            for response in (
                await decide(client, plan_id, "sarah"),
                await client.post(f"/plans/{plan_id}/apply"),
            ):
                assert response.status_code == 409
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["closed"] is True
            assert await send_due_reminders(household, state.notifier, now) == 0
            assert run_id

    asyncio.run(scenario())


def test_an_open_plan_does_publish_its_approval_request(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            published = []
            real_publish = state.notifier.publish

            def spy(people, event):
                published.append(event)
                real_publish(people, event)

            state.notifier.publish = spy
            _run_id, plan_id, _ = await new_plan(client)
            assert [e["plan_id"] for e in published if e["kind"] == "approval_requested"] == [
                plan_id
            ]

    asyncio.run(scenario())


def test_worst_case_d_two_open_plans_from_different_runs(tmp_path, earlier_plans_stay_open):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            household = state.household
            who = Who(app, client)
            _run_a, plan_a, _ = await new_plan(client)
            run_b, plan_b, _ = await new_plan(client)
            close = await close_of(household, plan_a)
            kinds, items = await inbox(client)
            assert ("approval_requested", plan_a) in kinds and (
                "approval_requested",
                plan_b,
            ) in kinds
            assert all(item["closes_at"] for item in items if item["kind"] == "approval_requested")
            # each plan gets its own reminder
            assert (
                await send_due_reminders(household, state.notifier, close - timedelta(minutes=30))
                == 2
            )
            assert (await plan_props(household, plan_a))["reminded_at"] is not None
            assert (await plan_props(household, plan_b))["reminded_at"] is not None
            # sarah declines B and approves A: independent decisions, separate rows
            assert (await decide(client, plan_b, "sarah", "decline")).status_code == 200
            assert (await decide(client, plan_a, "sarah", "approve")).status_code == 200
            assert (await decide(client, plan_a, "sarah", "approve")).status_code == 200
            rows_a = await approval_rows(household, plan_a)
            rows_b = await approval_rows(household, plan_b)
            assert rows_a == [{"person": "sarah", "decision": "approve", "decided_by": None}]
            assert rows_b == [{"person": "sarah", "decision": "decline", "decided_by": None}]
            # apply A: B stays open and unsuperseded, but its apply fails on the version check
            for person in ("william", "ellie"):
                await who(person)
                assert (await decide(client, plan_a, person)).status_code == 200
                assert (await decide(client, plan_b, person)).status_code == 200
            await who("sarah")
            assert (await client.post(f"/plans/{plan_a}/apply")).status_code == 200
            props = await plan_props(household, plan_b)
            assert props["superseded_by"] is None and props["applied"] is False
            stale = await decide(client, plan_b, "sarah", "approve")
            assert stale.status_code == 409
            response = await client.post(f"/plans/{plan_b}/apply")
            assert (
                response.status_code == 409
                and response.json()["detail"]
                == "Something in the calendars changed since this plan was made. Ask wegotchu again."
            )
            # B closes at its own time
            set_clock(app, close)
            assert (await plan_status(household, plan_b, close))[0] == "closed"
            assert run_b

    asyncio.run(scenario())


# ---- the inbox and the declined plan --------------------------------------------------------


def test_a_declined_plan_is_no_longer_requested_from_the_others(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run_id, plan_id, _ = await new_plan(client)
            kinds, _ = await inbox(client)
            assert ("approval_requested", plan_id) in kinds
            await who("william")
            assert (await decide(client, plan_id, "william", "decline")).status_code == 200
            await who("sarah")
            kinds, _ = await inbox(client)
            # S58: the declined plan is no longer asked for; it is listed as declined instead
            assert ("approval_requested", plan_id) not in kinds
            assert ("plan_declined", plan_id) in kinds
            await who("william")
            assert (await decide(client, plan_id, "william", "approve")).status_code == 200
            await who("sarah")
            kinds, _ = await inbox(client)
            assert ("approval_requested", plan_id) in kinds

    asyncio.run(scenario())
