"""S55: one member or one slow call must not starve everyone else (SEC-09, 14, 22, 26)."""

import asyncio
import gc
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import openai
import pytest
from backend.app.api import routes
from backend.app.api.deps import RunRecord
from backend.app.auth.tokens import AuthStore, Unauthenticated
from backend.app.config import LLM_REQUEST_TIMEOUT_S
from backend.app.explore import ExplorerBusy, ExplorerGate
from backend.app.graph.actor import LANE_BACKGROUND, StoreActor, StoreBusy
from backend.app.llm import client as client_module
from backend.app.llm.client import CallLog, OpenAICompatLLM
from backend.app.notify import Notifier, TooManyStreams
from backend.app.ratelimit import RateLimited, RateLimiter
from backend.tests.test_api import parse_sse, running, use_member
from backend.tests.test_e2e import DISRUPTION, run_to_done
from backend.tests.test_llm_providers import Answer, completion
from backend.tests.test_overrule import own_counter

MARKER = "MATCH (n:Person) RETURN count(n) AS marker LIMIT 1"


async def until(check, seconds=3.0):
    """Poll a condition for a bounded time; True when it held."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        await asyncio.sleep(0.01)
    return check()


def hold_handler(entered: threading.Event, release: threading.Event, log=None, name="hold"):
    """A cursor handler that parks the store thread until ``release`` is set."""

    def handler(cursor):
        entered.set()
        release.wait(10)
        if log is not None:
            log.append(name)
        return name

    return handler


# ---- SEC-26: rate limiter work bound -------------------------------------------------------


def test_limiter_work_is_bounded_with_ten_thousand_keys():
    clock = [0.0]
    limiter = RateLimiter(clock=lambda: clock[0], max_keys=10_000)
    for n in range(10_000):
        clock[0] += 0.001
        limiter.hit("big", f"k{n}", limit=5, window_s=10**6)
    started = time.perf_counter()
    for n in range(2_000):
        clock[0] += 0.001
        limiter.hit("big", f"k{n}", limit=5, window_s=10**6)
    elapsed = time.perf_counter() - started
    print(f"2000 hits over 10000 keys: {elapsed:.3f}s")
    assert elapsed < 1.5


def test_limiter_evicts_the_least_recently_hit_key():
    clock = [0.0]
    limiter = RateLimiter(clock=lambda: clock[0], max_keys=3)
    for stamp, key in enumerate(("a", "b", "c", "a", "d"), start=1):
        clock[0] = stamp
        limiter.hit("bucket", key, limit=2, window_s=100)
    # b was the least recently hit, so d pushed it out. a and c keep their allowance use.
    with pytest.raises(RateLimited):
        limiter.hit("bucket", "a", limit=2, window_s=100)
    limiter.hit("bucket", "c", limit=2, window_s=100)
    with pytest.raises(RateLimited):
        limiter.hit("bucket", "c", limit=2, window_s=100)
    # b comes back with a full allowance of two (it would be blocked on the second if kept).
    limiter.hit("bucket", "b", limit=2, window_s=100)
    limiter.hit("bucket", "b", limit=2, window_s=100)


def test_limiter_survives_a_shorter_window_on_the_same_bucket():
    clock = [0.0]
    limiter = RateLimiter(clock=lambda: clock[0], max_keys=2)
    limiter.hit("mixed", "a", limit=2, window_s=10)
    clock[0] = 20
    limiter.hit("mixed", "a", limit=2, window_s=5)  # no IndexError; a fresh allowance
    limiter.hit("mixed", "a", limit=2, window_s=5)
    with pytest.raises(RateLimited):
        limiter.hit("mixed", "a", limit=2, window_s=5)


def test_limiter_drops_idle_keys_from_the_front():
    clock = [0.0]
    limiter = RateLimiter(clock=lambda: clock[0], max_keys=10)
    limiter.hit("w", "idle", limit=1, window_s=10)
    clock[0] = 5
    limiter.hit("w", "busy", limit=1, window_s=10)
    clock[0] = 11
    limiter.hit("w", "other", limit=1, window_s=10)
    assert list(limiter._buckets["w"]) == ["busy", "other"]
    limiter.hit("w", "idle", limit=1, window_s=10)  # a fresh allowance, not blocked
    clock[0] = 100
    limiter.hit("w", "late", limit=1, window_s=10)
    assert list(limiter._buckets["w"]) == ["late"]


# ---- SEC-22: stream cap --------------------------------------------------------------------


def test_notifier_caps_streams_per_member():
    async def scenario():
        notifier = Notifier(max_per_member=2)
        async with notifier.subscribe("a") as first, notifier.subscribe("a") as second:
            assert notifier.open_streams("a") == 2
            with pytest.raises(TooManyStreams):
                async with notifier.subscribe("a"):
                    pass
            assert notifier.open_streams("a") == 2
            async with notifier.subscribe("b"):
                assert notifier.open_streams("b") == 1
            notifier.publish(["a"], {"kind": "x"})
            assert await asyncio.wait_for(anext(first), 1) == {"kind": "x"}
            assert await asyncio.wait_for(anext(second), 1) == {"kind": "x"}
        assert notifier.open_streams("a") == 0
        async with notifier.subscribe("a"):
            async with notifier.subscribe("a"):
                pass
            assert notifier.open_streams("a") == 1
            async with notifier.subscribe("a"):
                assert notifier.open_streams("a") == 2
        with pytest.raises(RuntimeError, match="boom"):
            async with notifier.subscribe("a"):
                raise RuntimeError("boom")
        assert notifier.open_streams("a") == 0

    asyncio.run(scenario())


async def open_stream(app, token):
    """Raw ASGI GET /me/events; returns (status, headers, sent, task)."""
    sent = asyncio.Queue()
    first = True

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        await sent.put(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/me/events",
        "raw_path": b"/me/events",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    task = asyncio.create_task(app(scope, receive, send))
    start = await asyncio.wait_for(sent.get(), 3)
    return start["status"], dict(start["headers"]), sent, task


async def token_for(app, person):
    code = await app.state.wegotchu.auth.create_invite(person)
    _, token = await app.state.wegotchu.auth.join(code)
    return token


def test_member_events_returns_429_past_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.app.notify.MAX_EVENT_STREAMS_PER_MEMBER", 2)

    async def scenario():
        async with running(tmp_path) as (app, _client):
            notifier = app.state.wegotchu.notifier
            ellie = await token_for(app, "ellie")
            emma = await token_for(app, "emma")
            opened = []
            try:
                for _ in range(2):
                    status, _, _, task = await open_stream(app, ellie)
                    assert status == 200
                    opened.append(task)
                assert await until(lambda: notifier.open_streams("ellie") == 2)
                status, headers, _, task = await open_stream(app, ellie)
                assert status == 429 and b"retry-after" in headers
                await asyncio.wait_for(task, 3)
                assert notifier.open_streams("ellie") == 2  # the refused call subscribed nothing
                status, _, _, other = await open_stream(app, emma)
                assert status == 200
                opened.append(other)
                opened[0].cancel()
                await asyncio.gather(opened[0], return_exceptions=True)
                assert await until(lambda: notifier.open_streams("ellie") == 1)
                status, _, _, again = await open_stream(app, ellie)
                assert status == 200
                opened.append(again)
            finally:
                for task in opened:
                    task.cancel()
                await asyncio.gather(*opened, return_exceptions=True)
                assert await until(lambda: not notifier._subscribers)

    asyncio.run(scenario())


# ---- SEC-09: store lanes -------------------------------------------------------------------


def test_background_reads_run_after_normal_commands(tmp_path):
    async def scenario():
        actor = StoreActor(tmp_path / "store")
        entered, release = threading.Event(), threading.Event()
        seen = []

        def recorder(name):
            def handler(cursor):
                seen.append((name, cursor.fetchall()[0].data()["n"]))
                return name

            return handler

        count = "MATCH (w:W) RETURN count(w) AS n"
        try:
            blocker = asyncio.create_task(
                actor.read_with("RETURN 1 AS n", hold_handler(entered, release))
            )
            assert await until(entered.is_set)
            background = asyncio.create_task(
                actor.read_with(count, recorder("background"), lane=LANE_BACKGROUND)
            )
            normal = asyncio.create_task(actor.read_with(count, recorder("normal")))
            write = asyncio.create_task(actor.write("CREATE (:W)"))
            assert await until(lambda: actor._queue.qsize() == 3)
            release.set()
            await asyncio.wait_for(asyncio.gather(blocker, background, normal, write), 5)
            # normal ran before the write (saw 0), background after both (saw 1).
            assert seen == [("normal", 0), ("background", 1)]
        finally:
            release.set()
            await actor.close()

    asyncio.run(scenario())


def test_commands_in_one_lane_keep_submission_order(tmp_path):
    async def scenario():
        actor = StoreActor(tmp_path / "store")
        entered, release = threading.Event(), threading.Event()
        order = []

        def mark(name):
            def handler(cursor):
                order.append(name)

            return handler

        try:
            blocker = asyncio.create_task(
                actor.read_with("RETURN 1 AS n", hold_handler(entered, release))
            )
            assert await until(entered.is_set)
            tasks = []
            for lane in (LANE_BACKGROUND, 0):
                for index in range(3):
                    tasks.append(
                        asyncio.create_task(
                            actor.read_with("RETURN 1 AS n", mark(f"{lane}-{index}"), lane=lane)
                        )
                    )
                    assert await until(lambda: actor._queue.qsize() == len(tasks))
            release.set()
            await asyncio.wait_for(asyncio.gather(blocker, *tasks), 5)
            assert order == ["0-0", "0-1", "0-2", "1-0", "1-1", "1-2"]
        finally:
            release.set()
            await actor.close()

    asyncio.run(scenario())


def test_queue_wait_drops_a_stale_read_without_running_it(tmp_path):
    async def scenario():
        actor = StoreActor(tmp_path / "store")
        entered, release = threading.Event(), threading.Event()
        ran = []

        def mark(name):
            def handler(cursor):
                ran.append(name)
                return name

            return handler

        try:
            blocker = asyncio.create_task(
                actor.read_with("RETURN 1 AS n", hold_handler(entered, release))
            )
            assert await until(entered.is_set)
            stale = asyncio.create_task(
                actor.read_with(
                    "RETURN 1 AS n", mark("stale"), lane=LANE_BACKGROUND, queue_wait_ms=50
                )
            )
            patient = asyncio.create_task(
                actor.read_with("RETURN 1 AS n", mark("patient"), lane=LANE_BACKGROUND)
            )
            normal = asyncio.create_task(actor.read_with("RETURN 1 AS n", mark("normal")))
            assert await until(lambda: actor._queue.qsize() == 3)
            await asyncio.sleep(0.3)
            release.set()
            await asyncio.wait_for(blocker, 5)
            with pytest.raises(StoreBusy):
                await asyncio.wait_for(stale, 5)
            assert await asyncio.wait_for(patient, 5) == "patient"
            assert await asyncio.wait_for(normal, 5) == "normal"
            assert ran == ["normal", "patient"]
            # Within its wait the same read runs.
            assert (
                await actor.read_with(
                    "RETURN 1 AS n", mark("fresh"), lane=LANE_BACKGROUND, queue_wait_ms=5000
                )
                == "fresh"
            )
        finally:
            release.set()
            await actor.close()

    asyncio.run(scenario())


def test_close_runs_queued_background_reads_first(tmp_path):
    async def scenario():
        actor = StoreActor(tmp_path / "store")
        entered, release = threading.Event(), threading.Event()
        try:
            blocker = asyncio.create_task(
                actor.read_with("RETURN 1 AS n", hold_handler(entered, release))
            )
            assert await until(entered.is_set)
            background = asyncio.create_task(
                actor.read_with(
                    "RETURN 7 AS n", lambda c: c.fetchall()[0]["n"], lane=LANE_BACKGROUND
                )
            )
            assert await until(lambda: actor._queue.qsize() == 1)
            closing = asyncio.create_task(actor.close())
            assert await until(lambda: actor._queue.qsize() == 2)
            release.set()
            await asyncio.wait_for(asyncio.gather(blocker, background, closing), 5)
            assert background.result() == 7
        finally:
            release.set()

    asyncio.run(scenario())


# ---- SEC-09: explorer gate -----------------------------------------------------------------


def test_explorer_gate_caps_per_member_and_total():
    async def scenario():
        gate = ExplorerGate(per_member=1, total=2)
        async with gate.slot("a"):
            with pytest.raises(ExplorerBusy):
                async with gate.slot("a"):
                    pass
            async with gate.slot("b"):
                with pytest.raises(ExplorerBusy):
                    async with gate.slot("c"):
                        pass
                with pytest.raises(ExplorerBusy):
                    async with gate.slot(None):
                        pass
        async with gate.slot(None), gate.slot(None):
            with pytest.raises(ExplorerBusy):
                async with gate.slot(None):
                    pass
        # Every exit frees the slot: normal (above), exception and cancel.
        with pytest.raises(RuntimeError, match="boom"):
            async with gate.slot("a"):
                raise RuntimeError("boom")
        async with gate.slot("a"):
            pass
        held = asyncio.Event()

        async def hold():
            async with gate.slot("a"):
                held.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(hold())
        await held.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        async with gate.slot("a"), gate.slot("b"):
            pass

    asyncio.run(scenario())


# ---- SEC-09: explorer over HTTP ------------------------------------------------------------


def headers_for(token):
    return {"Authorization": f"Bearer {token}"}


async def hold_marker_reads(app):
    """Make the marker query wait on an event before it reaches the real store."""
    household = app.state.wegotchu.household
    real = household.read_with
    gate = asyncio.Event()
    entered = []

    async def wrapped(cypher, *args, **kwargs):
        if "AS marker" in cypher:
            entered.append(cypher)
            await gate.wait()
        return await real(cypher, *args, **kwargs)

    household.read_with = wrapped
    return gate, entered


async def node_count(app):
    rows = await app.state.wegotchu.household.read("MATCH (n) RETURN count(n) AS n LIMIT 1")
    return rows[0]["n"]


def test_explorer_refuses_overlapping_queries_and_stays_out_of_other_traffic(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            sarah = headers_for(client.headers["Authorization"].split()[1])
            william = headers_for(await token_for(app, "william"))
            emma = headers_for(await token_for(app, "emma"))
            ellie = headers_for(await token_for(app, "ellie"))
            gate, entered = await hold_marker_reads(app)
            before = await node_count(app)

            def post(headers):
                return asyncio.create_task(
                    client.post("/query", json={"cypher": MARKER}, headers=headers)
                )

            first = post(sarah)
            assert await until(lambda: len(entered) == 1)
            nine = [post(sarah) for _ in range(9)]
            refused = await asyncio.wait_for(asyncio.gather(*nine), 5)
            assert [r.status_code for r in refused] == [429] * 9
            assert all("retry-after" in r.headers for r in refused)
            assert len(entered) == 1 and not first.done()
            # Another member has their own slot; a third member hits the household total.
            second = post(william)
            assert await until(lambda: len(entered) == 2)
            third = await asyncio.wait_for(post(emma), 5)
            assert third.status_code == 429
            assert await node_count(app) == before
            # Ordinary traffic does not wait for the held explorer reads.
            me = await asyncio.wait_for(client.get("/me", headers=ellie), 5)
            assert me.status_code == 200
            assert not first.done() and not second.done()
            gate.set()
            done = await asyncio.wait_for(asyncio.gather(first, second), 5)
            assert [r.status_code for r in done] == [200, 200]
            assert done[0].json()["rows"][0]["marker"] > 0
            assert (
                await client.post("/query", json={"cypher": MARKER}, headers=sarah)
            ).status_code == 200

    asyncio.run(scenario())


def test_a_stale_explorer_read_gets_503(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "QUERY_QUEUE_WAIT_MS", 1)

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            real = household.read_with
            held = []

            async def busy_store(cypher, *args, **kwargs):
                # Park the store thread just before the explorer read is queued, so the
                # request (already authenticated) finds the store busy for 200 ms.
                if "AS marker" in cypher and not held:
                    entered, release = threading.Event(), threading.Event()
                    held.append(
                        asyncio.create_task(real("RETURN 1 AS n", hold_handler(entered, release)))
                    )
                    assert await until(entered.is_set)
                    asyncio.get_running_loop().call_later(0.2, release.set)
                return await real(cypher, *args, **kwargs)

            household.read_with = busy_store
            before = await node_count(app)
            busy = await asyncio.wait_for(client.post("/query", json={"cypher": MARKER}), 5)
            assert busy.status_code == 503 and "retry-after" in busy.headers
            await held[0]
            assert await node_count(app) == before
            ok = await client.post("/query", json={"cypher": MARKER})
            assert ok.status_code == 200

    asyncio.run(scenario())


def test_query_and_viz_ticket_share_one_budget_and_tickets_need_a_limit(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            bounded = "MATCH (n:Person) RETURN n LIMIT 5"
            for _ in range(10):
                assert (await client.post("/query", json={"cypher": MARKER})).status_code == 200
            ticket = None
            for _ in range(9):
                ticket = await client.post("/query/viz-ticket", json={"cypher": bounded})
                assert ticket.status_code == 200
            unbounded = await client.post(
                "/query/viz-ticket", json={"cypher": "MATCH (n) RETURN n"}
            )
            assert unbounded.status_code == 422 and "LIMIT" in unbounded.json()["detail"]
            # That was call 20: the next call of either kind is refused.
            assert (await client.post("/query", json={"cypher": MARKER})).status_code == 429
            assert (
                await client.post("/query/viz-ticket", json={"cypher": bounded})
            ).status_code == 429
            page = await client.get("/query/viz/" + ticket.json()["url"].rsplit("/", 1)[1])
            assert page.status_code == 200

    asyncio.run(scenario())


def test_a_write_ticket_is_still_refused_at_redeem(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            before = await node_count(app)
            ticket = await client.post(
                "/query/viz-ticket", json={"cypher": "CREATE (n:Oops) RETURN n LIMIT 1"}
            )
            assert ticket.status_code == 200
            page = await client.get("/query/viz/" + ticket.json()["url"].rsplit("/", 1)[1])
            assert page.status_code == 400
            assert await node_count(app) == before

    asyncio.run(scenario())


# ---- SEC-09: authenticate takes no lock ----------------------------------------------------


class StandInHousehold:
    """Only ``read`` is used by AuthStore; the first armed call can be held."""

    def __init__(self):
        self.entered = 0
        self.hold = None
        self.armed = False

    async def read(self, cypher, params=None, **kwargs):
        self.entered += 1
        if self.armed and self.hold is not None:
            hold, self.hold = self.hold, None
            await hold.wait()
        return [{"admin": False, "has_agent": True, "guest": False, "guest_since": None}]


def test_authenticate_does_not_queue_behind_another_authenticate(tmp_path):
    async def scenario():
        clock = [datetime.now(UTC)]
        auth_actor = StoreActor(tmp_path / "auth")
        household = StandInHousehold()
        store = AuthStore(auth_actor, household, now=lambda: clock[0])
        release = asyncio.Event()
        try:
            tokens = {}
            for person in ("sarah", "william"):
                _, tokens[person] = await store.join(await store.create_invite(person))
            household.hold = release
            household.armed = True
            base = household.entered
            slow = asyncio.create_task(store.authenticate(tokens["sarah"]))
            assert await until(lambda: household.entered == base + 1)
            fast = asyncio.create_task(store.authenticate(tokens["william"]))
            # William's lookup reaches the household while Sarah's is still held.
            assert await until(lambda: household.entered == base + 2)
            assert not slow.done()
            assert (await asyncio.wait_for(fast, 3)).person_id == "william"
            assert not slow.done()
            release.set()
            assert (await asyncio.wait_for(slow, 3)).person_id == "sarah"
        finally:
            release.set()
            await auth_actor.close()

    asyncio.run(scenario())


def test_authenticate_refuses_bad_tokens_without_writing_and_still_stamps_old_ones(tmp_path):
    async def scenario():
        clock = [datetime.now(UTC)]
        auth_actor = StoreActor(tmp_path / "auth")
        store = AuthStore(auth_actor, StandInHousehold(), now=lambda: clock[0])
        tokens_query = (
            "MATCH (t:Token) RETURN t.id AS id, t.revoked_at AS revoked, "
            "t.last_used_at AS used ORDER BY t.id"
        )
        try:
            _, live = await store.join(await store.create_invite("sarah"))
            _, gone = await store.join(await store.create_invite("william"))
            await store.revoke(gone)
            before = await auth_actor.read(tokens_query)
            with pytest.raises(Unauthenticated):
                await store.authenticate(gone)
            with pytest.raises(Unauthenticated):
                await store.authenticate("wgt_unknown")
            assert await auth_actor.read(tokens_query) == before
            clock[0] += timedelta(hours=2)
            await store.authenticate(live)
            rows = await auth_actor.read(
                "MATCH (t:Token) WHERE t.revoked_at IS NULL RETURN t.last_used_at AS used"
            )
            assert [r["used"] for r in rows] == [clock[0]]
        finally:
            await auth_actor.close()

    asyncio.run(scenario())


# ---- SEC-14: LLM timeout -------------------------------------------------------------------


def stalling_transport():
    """A transport that, like a real one, gives up after the request's own read timeout."""

    async def handler(request):
        timeout = request.extensions["timeout"]["read"]
        try:
            await asyncio.wait_for(asyncio.Event().wait(), timeout)
        except TimeoutError:
            raise httpx.ReadTimeout("no answer", request=request) from None

    return httpx.MockTransport(handler)


def test_llm_call_times_out_instead_of_waiting_for_the_sdk_default(monkeypatch):
    monkeypatch.setattr(client_module, "LLM_RETRIES", 0)

    async def scenario():
        log = CallLog(5)
        http = httpx.AsyncClient(transport=stalling_transport())
        llm = OpenAICompatLLM("groq", "m", "k", log, http_client=http, request_timeout_s=0.2)
        started = time.perf_counter()
        with pytest.raises(openai.APITimeoutError):
            await asyncio.wait_for(
                llm.complete_json(purpose="p", system="s", user="u", schema=Answer, agent="a"), 2
            )
        assert time.perf_counter() - started < 2
        assert len(log.records) == 1
        assert 150 <= log.records[0].latency_ms < 1500

    asyncio.run(scenario())


def test_llm_call_answers_normally_and_carries_the_default_timeout():
    async def handler(request):
        return httpx.Response(200, json=completion('{"value": 3}'))

    async def scenario():
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        llm = OpenAICompatLLM("groq", "m", "k", CallLog(5), http_client=http)
        assert llm._client.timeout == LLM_REQUEST_TIMEOUT_S
        got = await llm.complete_json(purpose="p", system="s", user="u", schema=Answer, agent="a")
        assert got.value == 3

    asyncio.run(scenario())


# ---- SEC-14: run deadline, finally, rate ---------------------------------------------------


def stall_graph(monkeypatch):
    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(routes, "run_graph", stalled)


async def run_status(app, run_id):
    rows = await app.state.wegotchu.household.read(
        "MATCH (r:Run {id: $id}) RETURN r.status AS status", {"id": run_id}
    )
    return [r["status"] for r in rows]


def test_a_stalled_run_hits_the_deadline_and_frees_the_household(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "RUN_DEADLINE_S", 0.5)
    stall_graph(monkeypatch)
    baseline_cancelled = []

    async def stalled_baseline(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            baseline_cancelled.append(True)

    monkeypatch.setattr(routes, "_run_baseline", stalled_baseline)

    async def first():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            started = await client.post("/runs", json={"text": DISRUPTION, "mode": "both"})
            assert started.status_code == 202
            run_id = started.json()["run_id"]
            assert await until(lambda: state.runs[run_id].finished, 3)
            assert not routes._running(state)
            assert baseline_cancelled == [True]
            # The run no longer counts as running; its task then looks for a waiting re-run.
            assert await until(lambda: all(task.done() for task in state.tasks), 3)
            assert (await client.get(f"/runs/{run_id}")).json()["status"] == "error"
            assert await run_status(app, run_id) == ["error"]
            events = parse_sse((await client.get(f"/runs/{run_id}/stream")).text)
            assert ("error", {"message": "the run took too long and was stopped"}) in events
            assert events[-1][0] == "done" and events[-1][1]["status"] == "error"
            second = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert second.status_code == 202
            await until(lambda: state.runs[second.json()["run_id"]].finished, 3)
            return run_id

    run_id = asyncio.run(first())

    async def after_restart():
        async with running(tmp_path) as (app, _client):
            assert await run_status(app, run_id) == ["error"]

    asyncio.run(after_restart())


def test_a_run_inside_the_deadline_still_finishes_done(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            _, events = await run_to_done(client)
            assert events[-1][0] == "done" and events[-1][1]["status"] == "ok"

    asyncio.run(scenario())


def test_a_run_always_stops_counting_as_running_even_when_events_fail(
    tmp_path, monkeypatch, caplog
):
    async def fail(*args, **kwargs):
        raise RuntimeError("graph run broke")

    async def refuse(self, event, data, *, finish=False):
        raise RuntimeError(f"cannot publish {event}")

    monkeypatch.setattr(routes, "run_graph", fail)
    monkeypatch.setattr(RunRecord, "publish", refuse)

    async def scenario():
        unhandled = []
        asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: unhandled.append(ctx))
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            started = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert started.status_code == 202
            record = state.runs[started.json()["run_id"]]
            assert await until(lambda: record.finished, 3)
            assert not routes._running(state)
            again = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert again.status_code == 202
            await until(lambda: all(r.finished for r in state.runs.values()), 3)
            await asyncio.sleep(0.1)
            gc.collect()
        assert unhandled == []

    asyncio.run(scenario())
    assert "never retrieved" not in caplog.text


def test_runs_and_overrules_share_a_per_member_hourly_allowance(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "RUN_CALLS_PER_HOUR", 2)

    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            state.limiter.clock = lambda: 1000.0
            sarah = dict(client.headers)
            runs = "MATCH (r:Run) RETURN count(r) AS n LIMIT 1"
            # A refused 422 does not spend the allowance.
            assert (await client.post("/runs", json={"text": "???"})).status_code == 422
            old_id, _ = await run_to_done(client)
            await use_member(app, client, "ellie")
            message = own_counter((await client.get(f"/runs/{old_id}")).json())
            over = await client.post(f"/runs/{old_id}/overrule", json={"message_id": message["id"]})
            assert over.status_code == 202
            await client.get(f"/runs/{over.json()['run_id']}/stream")
            new_id, _ = await run_to_done(client)  # Ellie's second allowance
            before = (await state.household.read(runs))[0]["n"]
            blocked = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert blocked.status_code == 429 and "retry-after" in blocked.headers
            assert (await state.household.read(runs))[0]["n"] == before
            assert new_id != old_id
            # Sarah has spent one of her two; William has his own allowance.
            await use_member(app, client, "william")
            assert (await run_to_done(client))[0]
            client.headers.update(sarah)
            assert (await run_to_done(client))[0]
            blocked_sarah = await client.post("/runs", json={"text": DISRUPTION, "mode": "graph"})
            assert blocked_sarah.status_code == 429

    asyncio.run(scenario())
