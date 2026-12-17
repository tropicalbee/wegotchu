"""ADR-020/021: a private demo family per visitor, routed by the wgd_ credential."""

import asyncio
import contextlib
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from backend.app.config import Settings
from backend.app.main import create_app

NOW = datetime.now(UTC)


def make_settings(tmp_path, **kw):
    kw.setdefault("demo_sandbox", True)
    kw.setdefault("demo_sandbox_dir", tmp_path / "sandboxes")
    return Settings(
        data_dir=tmp_path / "data", llm_provider="mock", embeddings="mock", _env_file=None, **kw
    )


@asynccontextmanager
async def running(tmp_path, **kw):
    app = create_app(make_settings(tmp_path, **kw))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


async def visit(client, **headers):
    response = await client.post("/demo/sandbox", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def sandbox_id_of(public_token):
    return public_token.split("_")[1]


def inner_of(public_token):
    return public_token.split("_", 2)[2]


async def main_member(app, person_id="sarah"):
    state = app.state.wegotchu
    code = await state.auth.create_invite(person_id)
    _, token = await state.auth.join(code)
    return token


def test_two_sandboxes_are_isolated_and_main_is_untouched(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            a = await visit(client)
            b = await visit(client)
            assert a["token"] != b["token"] and a["person_id"] == "sarah"
            assert a["token"].startswith("wgd_")
            note = {"kind": "preference", "text": "only in sandbox A"}
            made = await client.post("/me/notes", json=note, headers=bearer(a["token"]))
            assert made.status_code == 201
            in_a = await client.get("/me/notes", headers=bearer(a["token"]))
            in_b = await client.get("/me/notes", headers=bearer(b["token"]))
            assert "only in sandbox A" in in_a.text
            assert "only in sandbox A" not in in_b.text
            main_token = await main_member(app)
            in_main = await client.get("/me/notes", headers=bearer(main_token))
            assert in_main.status_code == 200 and "only in sandbox A" not in in_main.text

    asyncio.run(scenario())


def test_credentials_never_cross_between_main_and_a_sandbox(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            visitor = await visit(client)
            main_token = await main_member(app)
            inner = inner_of(visitor["token"])
            assert inner.startswith("wgt_")
            # the inner wgt_ token of a sandbox is unknown to main
            assert (await client.get("/me/notes", headers=bearer(inner))).status_code == 401
            # a main token dressed as a sandbox credential is unknown to the sandbox
            forged = f"wgd_{sandbox_id_of(visitor['token'])}_{main_token}"
            assert (await client.get("/me/notes", headers=bearer(forged))).status_code == 401
            # a sandbox token works in its sandbox
            ok = await client.get("/me/notes", headers=bearer(visitor["token"]))
            assert ok.status_code == 200

    asyncio.run(scenario())


def test_unknown_sandbox_credential_never_falls_back_to_main(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            main_token = await main_member(app)
            forged = f"wgd_{'0' * 16}_{main_token}"
            response = await client.get("/me/notes", headers=bearer(forged))
            assert response.status_code == 401
            assert response.json()["detail"] == "this demo has ended"

    asyncio.run(scenario())


def test_cap_returns_503(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox_max=1, demo_sandbox_per_ip=5) as (_app, client):
            await visit(client)
            full = await client.post("/demo/sandbox")
            assert full.status_code == 503
            assert full.json()["detail"] == "demo is full, try again soon"
            status = await client.get("/demo/status")
            assert status.json() == {"enabled": True, "live": 1, "max": 1, "ai": "practice"}

    asyncio.run(scenario())


def test_cap_counts_sandboxes_still_being_built(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path, demo_sandbox_max=1, demo_sandbox_per_ip=5) as (app, _client):
            import backend.app.sandbox as module

            gate = asyncio.Event()
            real = module.open_household

            async def slow(*args, **kwargs):
                await gate.wait()
                return await real(*args, **kwargs)

            monkeypatch.setattr(module, "open_household", slow)
            first = asyncio.create_task(app.state.sandboxes.create("198.51.100.7", NOW))
            await asyncio.sleep(0.05)
            try:
                with pytest.raises(module.SandboxFull):
                    await asyncio.wait_for(app.state.sandboxes.create("198.51.100.8", NOW), 5)
            finally:
                gate.set()
                await first

    asyncio.run(scenario())


def test_per_ip_limit_returns_429_and_another_address_still_works(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox_per_ip=2, trust_proxy=True) as (_app, client):
            mine = {"X-Forwarded-For": "203.0.113.5"}
            for _ in range(2):
                await visit(client, **mine)
            limited = await client.post("/demo/sandbox", headers=mine)
            assert limited.status_code == 429
            assert limited.json()["detail"] == "too many demos from this address, try again later"
            other = await client.post("/demo/sandbox", headers={"X-Forwarded-For": "203.0.113.9"})
            assert other.status_code == 200

    asyncio.run(scenario())


def test_per_ip_window_slides_with_the_given_clock(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox_per_ip=1) as (app, _client):
            import backend.app.sandbox as module

            sandboxes = app.state.sandboxes
            await sandboxes.create("198.51.100.1", NOW)
            with pytest.raises(module.SandboxRateLimited):
                await sandboxes.create("198.51.100.1", NOW + timedelta(minutes=5))
            await sandboxes.create("198.51.100.1", NOW + timedelta(hours=1, seconds=1))

    asyncio.run(scenario())


def test_expiry_returns_401_and_removes_the_directory(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox_ttl_min=30) as (app, client):
            sandboxes = app.state.sandboxes
            sandbox_id, token, person_id = await sandboxes.create("198.51.100.2", NOW)
            assert person_id == "sarah"
            directory = tmp_path / "sandboxes" / sandbox_id
            assert directory.is_dir()
            assert sandboxes.resolve(token, NOW + timedelta(minutes=29)) is not None
            assert sandboxes.resolve(token, NOW + timedelta(minutes=30)) is None
            await sandboxes.sweep(NOW + timedelta(minutes=30))
            assert not directory.exists()
            assert sandboxes.live() == 0
            response = await client.get("/me/notes", headers=bearer(token))
            assert response.status_code == 401
            assert response.json()["detail"] == "this demo has ended"

    asyncio.run(scenario())


def make_leftover(root, name, marker):
    path = root / name
    path.mkdir(parents=True)
    (path / "keep.txt").write_text("x")
    if marker is not None:
        (path / ".wegotchu-sandbox").write_text(marker)
    return path


def test_sweep_removes_a_marked_leftover_but_not_live_sandboxes(tmp_path):
    async def scenario():
        root = tmp_path / "sandboxes"
        leftover = make_leftover(root, "deadbeefdeadbeef", "deadbeefdeadbeef")
        async with running(tmp_path) as (app, client):
            sandboxes = app.state.sandboxes
            visitor = await visit(client)
            await sandboxes.sweep(datetime.now(UTC))
            assert not leftover.exists()
            assert (root / sandbox_id_of(visitor["token"])).is_dir()
            ok = await client.get("/me/notes", headers=bearer(visitor["token"]))
            assert ok.status_code == 200

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("name", "marker"),
    [
        ("0123456789abcdef", None),
        ("fedcba9876543210", "0000000000000000"),
        ("household", "household"),
        ("DEADBEEFDEADBEEF", "DEADBEEFDEADBEEF"),
    ],
    ids=["no-marker", "marker-names-another", "name-not-hex16", "name-not-lowercase-hex"],
)
def test_sweep_keeps_directories_this_module_did_not_make(tmp_path, name, marker):
    async def scenario():
        root = tmp_path / "sandboxes"
        kept = make_leftover(root, name, marker)
        plain_file = root / "plain-file.txt"
        plain_file.write_text("x")
        async with running(tmp_path) as (app, _client):
            await app.state.sandboxes.sweep(datetime.now(UTC))
            assert (kept / "keep.txt").exists()
            assert plain_file.exists()

    asyncio.run(scenario())


def test_create_writes_the_ownership_marker_first(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            sandbox_id, _token, _person = await app.state.sandboxes.create("198.51.100.20", NOW)
            marker = tmp_path / "sandboxes" / sandbox_id / ".wegotchu-sandbox"
            assert marker.read_text() == sandbox_id

    asyncio.run(scenario())


def test_sweep_refuses_a_path_outside_the_root(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            sandboxes = app.state.sandboxes
            outside = tmp_path / "keepme"
            outside.mkdir()
            (outside / "file.txt").write_text("x")
            sandboxes.remove_directory(tmp_path / "sandboxes" / ".." / "keepme")
            assert (outside / "file.txt").exists()
            sandboxes.remove_directory(tmp_path / "sandboxes" / "a" / "b")
            assert (outside / "file.txt").exists()

    asyncio.run(scenario())


GATED = [
    ("post", "/household/invites", {"person_id": "william"}),
    ("post", "/me/device-link", None),
    ("post", "/me/recovery-code", None),
    ("get", "/google/connect", None),
    ("post", "/me/calendar-feed", None),
    ("put", "/me/calendar-link", {"url": "https://example.com/a.ics"}),
    ("post", "/me/calendar-link/sync", None),
    ("post", "/household/reset", None),
]


@pytest.mark.parametrize(("method", "path", "body"), GATED)
def test_account_and_sync_routes_are_closed_in_a_sandbox(tmp_path, method, path, body):
    async def scenario():
        async with running(tmp_path, allow_reset=True) as (_app, client):
            visitor = await visit(client)
            response = await client.request(
                method.upper(), path, json=body, headers=bearer(visitor["token"])
            )
            assert response.status_code == 403
            assert response.json()["detail"] == "not available in the demo"

    asyncio.run(scenario())


def test_device_link_still_works_on_main(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            token = await main_member(app)
            response = await client.post("/me/device-link", headers=bearer(token))
            assert response.status_code == 200

    asyncio.run(scenario())


def test_sandbox_disabled_hides_the_route_and_reports_it(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_sandbox=False) as (app, client):
            assert app.state.sandboxes is None
            assert (await client.post("/demo/sandbox")).status_code == 404
            status = await client.get("/demo/status")
            assert status.status_code == 200
            assert status.json()["enabled"] is False
            forged = f"wgd_{'1' * 16}_wgt_x"
            assert (await client.get("/me/notes", headers=bearer(forged))).status_code == 401

    asyncio.run(scenario())


def test_status_never_lists_ids(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            visitor = await visit(client)
            status = (await client.get("/demo/status")).json()
            assert set(status) == {"enabled", "live", "max", "ai"}
            assert sandbox_id_of(visitor["token"]) not in str(status)

    asyncio.run(scenario())


def test_viz_ticket_from_a_sandbox_redeems_only_there(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            visitor = await visit(client)
            query = {"cypher": "MATCH (p:Person) RETURN p LIMIT 5"}
            issued = await client.post(
                "/query/viz-ticket", json=query, headers=bearer(visitor["token"])
            )
            assert issued.status_code == 200
            ticket = issued.json()["url"].rsplit("/", 1)[1]
            assert ticket.startswith("wgd_")
            # the bare inner ticket does not exist in main
            assert (await client.get(f"/query/viz/{inner_of(ticket)}")).status_code == 404
            assert (await client.get(f"/query/viz/{ticket}")).status_code == 200
            # single use
            assert (await client.get(f"/query/viz/{ticket}")).status_code == 404
            # a main ticket does not redeem through a sandbox prefix
            main_token = await main_member(app)
            main_issued = await client.post(
                "/query/viz-ticket", json=query, headers=bearer(main_token)
            )
            main_ticket = main_issued.json()["url"].rsplit("/", 1)[1]
            assert not main_ticket.startswith("wgd_")
            crossed = await client.get(
                f"/query/viz/wgd_{sandbox_id_of(visitor['token'])}_{main_ticket}"
            )
            assert crossed.status_code == 404
            assert (await client.get(f"/query/viz/{main_ticket}")).status_code == 200

    asyncio.run(scenario())


def test_events_stream_with_a_sandbox_token_reaches_that_sandbox(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            visitor = await visit(client)
            state = app.state.sandboxes.resolve(visitor["token"], datetime.now(UTC))
            assert state is not None and state.sandbox == sandbox_id_of(visitor["token"])

            async def listen():
                async with client.stream(
                    "GET", "/me/events", headers=bearer(visitor["token"])
                ) as stream:
                    async for _ in stream.aiter_text():
                        pass

            task = asyncio.create_task(listen())
            try:
                for _ in range(200):
                    if state.notifier.open_streams("sarah"):
                        break
                    await asyncio.sleep(0.05)
                assert state.notifier.open_streams("sarah") == 1
                assert app.state.wegotchu.notifier.open_streams("sarah") == 0
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_failed_build_leaves_no_directory_and_frees_the_slot(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path, demo_sandbox_max=1, demo_sandbox_per_ip=5) as (app, _c):
            import backend.app.sandbox as module

            async def boom(*_a, **_k):
                raise RuntimeError("build failed")

            real = module.open_household
            monkeypatch.setattr(module, "open_household", boom)
            with pytest.raises(RuntimeError):
                await app.state.sandboxes.create("198.51.100.3", NOW)
            assert app.state.sandboxes.live() == 0
            assert list((tmp_path / "sandboxes").iterdir()) == []
            monkeypatch.setattr(module, "open_household", real)
            await app.state.sandboxes.create("198.51.100.4", NOW)
            assert app.state.sandboxes.live() == 1

    asyncio.run(scenario())
