"""Blind-judge fixes (S23): apply refusals, private leaks, travel, query limits, state holes."""

import asyncio
import threading
import time
from datetime import datetime

import pytest
from backend.app.agents.person import NEUTRAL_TEXT, AgentRequest, PersonAgent
from backend.app.agents.tools import CoordinatorTools
from backend.app.api import routes
from backend.app.embed.embedder import HashEmbedder
from backend.app.graph.actor import GuardFailed, LimitRequired
from backend.app.ingest import sources
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM
from backend.app.planning.apply import (
    APPLIED_GUARD,
    PlanNotApplicable,
    apply_plan,
)
from backend.app.planning.models import Subgraph
from backend.app.planning.sandbox import validate_plan
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import DISRUPTION, approve_all, run_to_done
from backend.tests.test_person_agent import ScriptedLLM

# ---- helpers ---------------------------------------------------------------------------


async def start_run(client, mode="graph"):
    response = await client.post("/runs", json={"text": DISRUPTION, "mode": mode})
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


async def finished_run(client):
    run_id, _events = await run_to_done(client)
    return run_id, (await client.get(f"/runs/{run_id}")).json()


async def edge_count(household):
    rows = await household.read(
        "MATCH ()-[r]->() WHERE type(r) IN ['COVERED_FOR', 'APPROVED_BY'] "
        "RETURN type(r) AS t, count(r) AS n ORDER BY t"
    )
    return rows


# ---- 1. invalid and rejected plans are not applicable ----------------------------------


def test_rejected_and_invalid_plans_cannot_be_approved_or_applied(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            _run_id, run = await finished_run(client)
            household = app.state.wegotchu.household
            fairness = next(p for p in run["plans"] if p["rejected_for"] == "fairness")
            invalid = next(p for p in run["plans"] if p["valid"] is False)
            before = await edge_count(household)
            for plan, reason in (
                (fairness, "This plan can’t be used."),
                (invalid, "This plan can’t be used."),
            ):
                for person in plan["affected_people"]:
                    await use_member(app, client, person)
                    response = await client.post(
                        f"/plans/{plan['plan_id']}/approve",
                        json={"person_id": person, "decision": "approve"},
                    )
                    assert response.status_code == 409, response.text
                    assert response.json()["detail"] == reason
                applied = await client.post(f"/plans/{plan['plan_id']}/apply")
                assert applied.status_code == 409
                assert applied.json()["detail"] == reason
            assert await edge_count(household) == before
            # Declining stays allowed on a rejected plan.
            person = fairness["affected_people"][0]
            await use_member(app, client, person)
            decline = await client.post(
                f"/plans/{fairness['plan_id']}/approve",
                json={"person_id": person, "decision": "decline"},
            )
            assert decline.status_code == 200

    asyncio.run(scenario())


def test_plan_without_changes_is_not_applicable(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await demo.household.write(
                "MATCH (r:Run {id: $run}) "
                "CREATE (r)-[:PROPOSED]->(:Plan {id: 'empty-plan', valid: true, score: 0.0})",
                {"run": demo.run_id},
            )
            before = await demo.household.read("MATCH (c:Commitment) RETURN c.id, c.version")
            with pytest.raises(PlanNotApplicable, match="empty"):
                await apply_plan(demo.household, "empty-plan")
            assert before == await demo.household.read(
                "MATCH (c:Commitment) RETURN c.id, c.version"
            )

    asyncio.run(scenario())


# ---- 2. no private flexibility in the household store ----------------------------------


def test_household_store_holds_no_private_flexibility(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            assert demo.result.plans[0].rejected_for is None
            kinds = sorted(c.kind for c in demo.result.plans[0].changes)
            assert kinds == ["move", "move", "reassign"]
            rows = await demo.household.read(
                "MATCH (m:Message) WHERE m.public_text CONTAINS 'flexib' RETURN count(m) AS n"
            )
            assert rows == [{"n": 0}]
            texts = await demo.household.read("MATCH (m:Message) RETURN m.public_text AS t")
            calls = await demo.household.read("MATCH ()-[c:CALLED]->() RETURN c.args_json AS t")
            await demo.household.flush()
            blobs = [r["t"] or "" for r in texts + calls]
            blobs.append((demo.household_path / "graph.json").read_text("utf-8"))
            for blob in blobs:
                assert "droppable" not in blob and "movable" not in blob
            # The scorer still sees the labels: Ellie's move was priced as a movable change.
            assert demo.tools.flexibility

    asyncio.run(scenario())


# ---- 3. the leak guard covers every private text ---------------------------------------


def _agent(demo, person, result):
    return PersonAgent(person, demo.private[person], demo.household, ScriptedLLM(result))


def _request():
    return AgentRequest(
        run_id="r",
        round=1,
        commitment_id="sophie-pickup@wegotchu|2026-12-15",
        capability="driver",
        ask="Can you cover this pickup?",
    )


def test_leak_guard_covers_limits_preferences_and_alternative_times(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            leaks = [
                ("emma", "No: Max 1 extra pickup per week."),
                ("emma", "I prefer to keep my gym routine."),
                ("ellie", "I could only do 16:30 for that."),
            ]
            for person, text in leaks:
                agent = _agent(demo, person, {"decision": "REJECT", "public_text": text})
                guarded = await agent.handle(_request())
                # The decision stands; the private words never leave the agent.
                assert guarded.decision == "REJECT" and guarded.public_text != text
                assert guarded.public_text == NEUTRAL_TEXT["REJECT"]
            clean = _agent(demo, "emma", {"decision": "REJECT", "public_text": "Not today."})
            assert (await clean.handle(_request())).public_text == "Not today."
            offer = _agent(
                demo, "ellie", {"decision": "COUNTER", "public_text": "How about 16:30?"}
            )
            assert (await offer.handle(_request())).decision == "COUNTER"

    asyncio.run(scenario())


# ---- 4. unknown travel and both travel branches of both rules --------------------------


def _stamp(hour, minute):
    return datetime.fromisoformat(f"2026-12-15T{hour:02d}:{minute:02d}:00-08:00").isoformat()


def _travel_graph(*, first_end, second_start, travel, same_place=False, located=True):
    """Two commitments of one adult; c1 sorts before c2. c1 ends, c2 starts after a gap."""
    h1, m1 = first_end
    h2, m2 = second_start
    commitments = [
        {
            "id": "c1",
            "title": "First stop",
            "owner_id": "adult",
            "start": _stamp(h1 - 1, m1),
            "end": _stamp(h1, m1),
        },
        {
            "id": "c2",
            "title": "Second stop",
            "owner_id": "adult",
            "start": _stamp(h2, m2),
            "end": _stamp(h2 + 1, m2),
        },
    ]
    edges = [
        {"type": "ATTENDS", "from_id": "adult", "to_id": "c1", "props": {}},
        {"type": "ATTENDS", "from_id": "adult", "to_id": "c2", "props": {}},
    ]
    locations = []
    if located:
        locations = [{"id": "L1", "name": "One"}] + (
            [] if same_place else [{"id": "L2", "name": "Two"}]
        )
        edges += [
            {"type": "AT", "from_id": "c1", "to_id": "L1", "props": {}},
            {"type": "AT", "from_id": "c2", "to_id": "L1" if same_place else "L2", "props": {}},
        ]
    return Subgraph(
        day="2026-12-15",
        people=[{"id": "adult", "name": "Ari", "can_drive": True, "is_dependent": False}],
        commitments=commitments,
        locations=locations,
        travel=travel,
        edges=edges,
    )


def _double_booked(graph):
    return any(v.rule == "double_booking" for v in validate_plan(graph, [], {}).violations)


def test_double_booking_forward_travel_branch():
    forward = [{"from_id": "L1", "to_id": "L2", "minutes": 10}]
    assert _double_booked(_travel_graph(first_end=(10, 0), second_start=(10, 5), travel=forward))
    assert not _double_booked(
        _travel_graph(first_end=(10, 0), second_start=(10, 15), travel=forward)
    )


def test_double_booking_reverse_travel_branch():
    # c2 is the earlier commitment here, so travel runs L2 to L1.
    def graph(gap_minutes):
        base = _travel_graph(first_end=(12, 0), second_start=(10, 0), travel=[])
        base.commitments[1]["end"] = _stamp(11, 0)
        base.commitments[0]["start"] = _stamp(11, gap_minutes)
        base.commitments[0]["end"] = _stamp(12, 0)
        base.travel = [{"from_id": "L2", "to_id": "L1", "minutes": 10}]
        return base

    assert _double_booked(graph(5))
    assert not _double_booked(graph(15))


def test_double_booking_unknown_travel_uses_the_default():
    close = _travel_graph(first_end=(10, 0), second_start=(10, 10), travel=[])
    far = _travel_graph(first_end=(10, 0), second_start=(11, 0), travel=[])
    assert _double_booked(close)
    assert not _double_booked(far)


def test_double_booking_same_or_missing_location_needs_no_travel():
    same = _travel_graph(first_end=(10, 0), second_start=(10, 0), travel=[], same_place=True)
    unplaced = _travel_graph(first_end=(10, 0), second_start=(10, 0), travel=[], located=False)
    assert not _double_booked(same)
    assert not _double_booked(unplaced)


def _dependent_graph(*, other_before, gap, travel, located=True):
    """A child's pickup (needs the adult) plus another commitment of that adult."""
    pickup = {
        "id": "pickup",
        "title": "Pickup",
        "owner_id": "adult",
        "start": _stamp(12, 0),
        "end": _stamp(12, 30),
    }
    if other_before:
        end = 12 * 60 - gap
        other = {
            "id": "other",
            "title": "Errand",
            "owner_id": "adult",
            "start": _stamp(9, 0),
            "end": _stamp(end // 60, end % 60),
        }
    else:
        begin = 12 * 60 + 30 + gap
        other = {
            "id": "other",
            "title": "Errand",
            "owner_id": "adult",
            "start": _stamp(begin // 60, begin % 60),
            "end": _stamp(15, 0),
        }
    edges = [
        {"type": "ATTENDS", "from_id": "adult", "to_id": "pickup", "props": {}},
        {"type": "ATTENDS", "from_id": "adult", "to_id": "other", "props": {}},
        {"type": "FOR", "from_id": "pickup", "to_id": "child", "props": {}},
        {
            "type": "REQUIRES",
            "from_id": "pickup",
            "to_id": "adult",
            "props": {"capability": "driver"},
        },
    ]
    locations = []
    if located:
        locations = [{"id": "K", "name": "School"}, {"id": "O", "name": "Elsewhere"}]
        edges += [
            {"type": "AT", "from_id": "pickup", "to_id": "K", "props": {}},
            {"type": "AT", "from_id": "other", "to_id": "O", "props": {}},
        ]
    return Subgraph(
        day="2026-12-15",
        people=[
            {"id": "adult", "name": "Ari", "can_drive": True, "is_dependent": False},
            {"id": "child", "name": "Kim", "can_drive": False, "is_dependent": True},
        ],
        commitments=[pickup, other],
        locations=locations,
        travel=travel,
        edges=edges,
    )


def _unattended(graph):
    return any(v.rule == "unattended_dependent" for v in validate_plan(graph, [], {}).violations)


def test_unattended_dependent_travel_before_the_pickup():
    travel = [{"from_id": "O", "to_id": "K", "minutes": 20}]
    assert _unattended(_dependent_graph(other_before=True, gap=10, travel=travel))
    assert not _unattended(_dependent_graph(other_before=True, gap=30, travel=travel))


def test_unattended_dependent_travel_after_the_pickup():
    travel = [{"from_id": "K", "to_id": "O", "minutes": 20}]
    assert _unattended(_dependent_graph(other_before=False, gap=10, travel=travel))
    assert not _unattended(_dependent_graph(other_before=False, gap=30, travel=travel))


def test_unattended_dependent_unknown_travel_uses_the_default():
    assert _unattended(_dependent_graph(other_before=True, gap=10, travel=[]))
    assert not _unattended(_dependent_graph(other_before=True, gap=45, travel=[]))
    assert _unattended(_dependent_graph(other_before=False, gap=10, travel=[]))
    assert not _unattended(_dependent_graph(other_before=False, gap=45, travel=[]))


def test_unattended_dependent_without_locations_needs_no_travel():
    graph = _dependent_graph(other_before=True, gap=0, travel=[], located=False)
    assert not _unattended(graph)


# ---- 5. /query LIMIT rule, rate limit, timeout; read_graph LIMIT -----------------------


def test_query_requires_a_bounded_limit(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            base = "MATCH (p:Person) RETURN p.name AS name"

            async def status(text):
                return (await client.post("/query", json={"cypher": text})).status_code

            assert await status(base) == 422
            assert await status(base + " LIMIT 51") == 422
            assert await status(base + " LIMIT 0") == 422
            assert await status(base + " LIMIT 5") == 200
            assert await status(base + " limit 5 ;  ") == 200

    asyncio.run(scenario())


def test_query_is_rate_limited_per_member(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            cypher = {"cypher": "MATCH (p:Person) RETURN p.id AS id LIMIT 1"}
            codes = [(await client.post("/query", json=cypher)).status_code for _ in range(20)]
            assert codes == [200] * 20
            assert (await client.post("/query", json=cypher)).status_code == 429
            await use_member(app, client, "william")
            assert (await client.post("/query", json=cypher)).status_code == 200

    asyncio.run(scenario())


def test_actor_read_timeout_override_and_limit_rule(household_store):
    async def scenario():
        household = await household_store()
        try:
            started = time.monotonic()
            with pytest.raises(Exception):  # noqa: B017 - Relate's timeout error type
                await household.read("UNWIND range(1, 50000000) AS x RETURN x", timeout_ms=200)
            assert time.monotonic() - started < 3
            with pytest.raises(LimitRequired, match="LIMIT n, n <= 50"):
                await household.read("MATCH (p:Person) RETURN p", max_limit=50)
            rows = await household.read("MATCH (p:Person) RETURN p.id AS id LIMIT 3", max_limit=50)
            assert len(rows) == 3
        finally:
            await household.close()

    asyncio.run(scenario())


def test_read_graph_tool_requires_limit(household_store):
    async def scenario():
        household = await household_store()
        try:
            tools = CoordinatorTools(
                household,
                {},
                {},
                HashEmbedder(),
                MockLLM(CallLog(1)),
                datetime(2026, 12, 15).date(),
                "run",
            )
            bad = await tools.execute(
                "read_graph", {"cypher": "MATCH (p:Person) RETURN p.id AS id", "params": {}}
            )
            assert bad["ok"] is False and "end the query with LIMIT n, n <= 50" in bad["error"]
            good = await tools.execute(
                "read_graph",
                {"cypher": "MATCH (p:Person) RETURN p.id AS id LIMIT 50", "params": {}},
            )
            assert good["ok"] is True and len(good["result"]) == 5
        finally:
            await household.close()

    asyncio.run(scenario())


# ---- 6. calendar upload ----------------------------------------------------------------


def _many_ics():
    parts = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN"]
    for i in range(501):
        hour, minute = 9 + i // 60, i % 60
        parts += [
            "BEGIN:VEVENT",
            f"UID:many-{i}@test",
            "DTSTAMP:20261201T000000Z",
            f"DTSTART:20261215T{hour:02d}{minute:02d}00Z",
            f"DTEND:20261215T{hour:02d}{minute:02d}30Z",
            f"SUMMARY:E{i}",
            "END:VEVENT",
        ]
    parts.append("END:VCALENDAR")
    return ("\r\n".join(parts) + "\r\n").encode()


MANY_ICS = _many_ics()

BURST_ICS = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\n"
    b"UID:burst@test\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261215T090000Z\r\n"
    b"DTEND:20261215T090030Z\r\nRRULE:FREQ=MINUTELY;COUNT=1000\r\nSUMMARY:Burst\r\n"
    b"END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_upload_that_expands_too_far_is_rejected_off_the_loop(tmp_path, monkeypatch):
    seen = []
    # S35 moved parsing into the shared source pipeline; the upload route calls it from there.
    real = sources.expand_calendar

    def spy(*args, **kwargs):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(sources, "expand_calendar", spy)

    async def scenario():
        imports = tmp_path / "imports"
        async with running(tmp_path / "app", imports_dir=imports) as (app, client):
            household = app.state.wegotchu.household
            before = await household.read("MATCH (c:Commitment) RETURN count(c) AS n")
            for name, data, detail in (
                (
                    "burst.ics",
                    BURST_ICS,
                    "That calendar has too many repeating events for us to read.",
                ),
                ("many.ics", MANY_ICS, "too many repeating events"),
            ):
                response = await client.post(
                    "/household/import-ics",
                    data={"person_id": "sarah"},
                    files={"file": (name, data, "text/calendar")},
                )
                assert response.status_code == 422, response.text
                assert detail in response.json()["detail"]
                assert await household.read("MATCH (c:Commitment) RETURN count(c) AS n") == before
                assert not imports.exists() or not any(imports.iterdir())

    asyncio.run(scenario())
    assert seen == [False, False]


# ---- 7. approval and apply state -------------------------------------------------------


def test_approve_after_apply_and_double_apply_conflict(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _events = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            first, second = await asyncio.gather(
                client.post(f"/plans/{plan['plan_id']}/apply"),
                client.post(f"/plans/{plan['plan_id']}/apply"),
            )
            assert sorted([first.status_code, second.status_code]) == [200, 409]
            person = plan["affected_people"][0]
            await use_member(app, client, person)
            late = await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={"person_id": person, "decision": "approve"},
            )
            assert late.status_code == 409

    asyncio.run(scenario())


def test_applied_guard_matches_only_unapplied_plans(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            guard = [
                (
                    APPLIED_GUARD,
                    {
                        "id": demo.plan_id,
                        "now": datetime.fromisoformat("2026-12-11T00:00:00+00:00").isoformat(),
                    },
                )
            ]
            await demo.household.transaction(guard, guards={0: 1})
            with pytest.raises(GuardFailed):
                await demo.household.transaction(guard, guards={0: 1})

    asyncio.run(scenario())


class EditingLLM:
    """The mock LLM, except the household is edited once the first plan has been proposed."""

    def __init__(self, inner, household):
        self._inner = inner
        self._household = household
        self._edited = False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def complete_json(self, **kwargs):
        proposed = '"tool": "propose_plan"' in kwargs.get("user", "")
        if kwargs.get("purpose") == "coordinator_step" and proposed and not self._edited:
            self._edited = True
            await self._household.write("MATCH (c:Commitment) SET c.version = c.version + 1")
        return await self._inner.complete_json(**kwargs)


def test_edit_during_the_run_makes_apply_abort(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            real = routes.get_llm
            monkeypatch.setattr(
                routes, "get_llm", lambda settings, log: EditingLLM(real(settings, log), household)
            )
            run_id, _events = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            person = plan["affected_people"][0]
            await use_member(app, client, person)
            approved = await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={"person_id": person, "decision": "approve"},
            )
            assert approved.status_code == 409
            applied = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert applied.status_code == 409
            assert (
                applied.json()["detail"]
                == "Something in the calendars changed since this plan was made. Ask wegotchu again."
            )

    asyncio.run(scenario())


# ---- 8. reset and run concurrency ------------------------------------------------------


def test_non_admin_cannot_reset(tmp_path):
    async def scenario():
        async with running(tmp_path, allow_reset=True) as (app, client):
            await use_member(app, client, "ellie")
            assert (await client.post("/household/reset")).status_code == 403

    asyncio.run(scenario())


class GatedLLM:
    """Holds the first coordinator step until released."""

    def __init__(self, inner, gate):
        self._inner = inner
        self._gate = gate

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def complete_json(self, **kwargs):
        if kwargs.get("purpose") == "coordinator_step":
            await self._gate.wait()
        return await self._inner.complete_json(**kwargs)


def test_reset_and_second_run_are_refused_while_a_run_is_active(tmp_path, monkeypatch):
    async def scenario():
        gate = asyncio.Event()
        async with running(tmp_path, allow_reset=True) as (_app, client):
            real = routes.get_llm
            monkeypatch.setattr(
                routes, "get_llm", lambda settings, log: GatedLLM(real(settings, log), gate)
            )
            run_id = await start_run(client)
            second = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert second.status_code == 409
            assert (await client.post("/household/reset")).status_code == 409
            gate.set()
            stream = await client.get(f"/runs/{run_id}/stream")
            assert "event: done" in stream.text
            assert (await client.post("/household/reset")).status_code == 200

    asyncio.run(scenario())


# ---- 9. comments and UNION cannot hide the LIMIT ----------------------------------------

BYPASSES = [
    "UNWIND range(1, 3000000) AS x RETURN x // LIMIT 5",
    "UNWIND range(1, 3000000) AS x RETURN x /* LIMIT 5 */ LIMIT 5",
    "UNWIND range(1, 100) AS x RETURN x UNION UNWIND range(1, 3) AS x RETURN x LIMIT 2",
    "UNWIND range(1, 100) AS x RETURN x union all UNWIND range(1, 3) AS x RETURN x LIMIT 2",
]


def test_query_rejects_comment_and_union_bypasses(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            for text in BYPASSES:
                response = await client.post("/query", json={"cypher": text})
                assert response.status_code == 422, text
            # Text inside a string literal is not a comment or a UNION.
            ok = await client.post(
                "/query", json={"cypher": "RETURN 'a // b union c /* d */' AS s LIMIT 1"}
            )
            assert ok.status_code == 200 and ok.json()["rows"] == [{"s": "a // b union c /* d */"}]

    asyncio.run(scenario())


def test_read_graph_rejects_comment_and_union_bypasses(household_store):
    async def scenario():
        household = await household_store()
        try:
            tools = CoordinatorTools(
                household,
                {},
                {},
                HashEmbedder(),
                MockLLM(CallLog(1)),
                datetime(2026, 12, 15).date(),
                "run",
            )
            for text in BYPASSES:
                result = await tools.execute("read_graph", {"cypher": text, "params": {}})
                assert result["ok"] is False and "LIMIT n, n <= 50" in result["error"], text
        finally:
            await household.close()

    asyncio.run(scenario())
