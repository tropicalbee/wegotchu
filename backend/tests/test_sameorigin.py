import asyncio
import ipaddress
import socket
import sys
from types import SimpleNamespace

import httpx
import pytest
import tasks
from backend.app import links
from backend.app.config import Settings
from backend.app.main import create_app
from backend.tests.test_api import running, use_member
from backend.tests.test_explore import HOUSEHOLD_GRAPH, ticket_page
from backend.tests.test_onboarding import empty_app
from starlette.requests import Request

NOT_FOUND = {"detail": "Not Found"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "PUBLIC_BASE_URL",
        "FRONTEND_URL",
        "PUBLIC_APP_URL",
        "BIND_HOST",
        "PORT",
        "DATA_DIR",
        "IMPORTS_DIR",
        "START_EMPTY",
        "DEMO_GUESTS",
    ):
        monkeypatch.delenv(name, raising=False)
    # tasks.py builds Settings() itself; keep a developer's .env out of the assertions.
    monkeypatch.setitem(Settings.model_config, "env_file", None)


def make_dist(root, assets=True):
    dist = root / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>priya-home</html>")
    if assets:
        (dist / "assets").mkdir()
        (dist / "assets" / "app.js").write_text("dev-bundle")
    return dist


def use_dist(monkeypatch, dist):
    monkeypatch.setattr("backend.app.spa.DEFAULT_DIST", dist)


def plain_app(tmp_path):
    return create_app(
        Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            llm_provider="mock",
            embeddings="mock",
        )
    )


def client_for(app, base="http://test"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


def request_for(host="192.168.1.20:8000", spa=None):
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "scheme": "http",
        "server": (host.split(":")[0], 8000),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", host.encode())],
        "app": SimpleNamespace(state=SimpleNamespace(spa_dir=spa)),
    }
    return Request(scope)


def test_spa_serves_index_for_root_app_and_client_routes(tmp_path, monkeypatch):
    use_dist(monkeypatch, make_dist(tmp_path))

    async def scenario():
        async with client_for(plain_app(tmp_path)) as client:
            for path in ("/", "/app", "/app/join", "/app/fixes/mira-run"):
                response = await client.get(path)
                assert response.status_code == 200, path
                assert response.headers["content-type"].startswith("text/html"), path
                assert response.text == "<html>priya-home</html>", path
                assert response.headers["cache-control"] == "no-cache", path
            assert (await client.head("/app")).status_code == 200
            asset = await client.get("/assets/app.js")
            assert asset.status_code == 200 and asset.text == "dev-bundle"

    asyncio.run(scenario())


def test_spa_never_swallows_api_paths(tmp_path, monkeypatch):
    use_dist(monkeypatch, make_dist(tmp_path))

    async def scenario():
        async with running(tmp_path) as (_app, client):
            assert (await client.get("/healthz")).json() == {"ok": True}
            assert (
                (await client.get("/setup/status"))
                .headers["content-type"]
                .startswith("application/json")
            )
            for path in ("/me/dev-unknown", "/runs/mira/extra", "/assets/missing.js"):
                response = await client.get(path)
                assert response.status_code == 404, path
                assert response.headers["content-type"].startswith("application/json"), path
                assert response.json() == NOT_FOUND, path
            posted = await client.post("/app/join")
            assert posted.status_code == 405
            assert posted.headers["content-type"].startswith("application/json")
            docs = await client.get("/openapi.json")
            assert docs.status_code == 404 and docs.json() == NOT_FOUND
            client.headers.pop("Authorization")
            me = await client.get("/me")
            assert me.status_code == 401
            assert me.headers["content-type"].startswith("application/json")

    asyncio.run(scenario())


def test_no_api_route_sits_where_the_app_is_served(tmp_path):
    # With no dist built, every registered path is an API path: none may use the app's space.
    app = plain_app(tmp_path)
    assert app.state.spa_dir is None
    paths = []
    for route in app.routes:
        if hasattr(route, "original_router"):  # routers added with include_router
            prefix = route.include_context.prefix
            paths += [prefix + inner.path for inner in route.original_router.routes]
        else:
            paths.append(route.path)
    assert "/healthz" in paths and "/me" in paths  # the walk really reached the API routes
    clashes = [p for p in paths if p in ("/", "/app") or p.startswith(("/app/", "/assets"))]
    assert clashes == []


def test_without_dist_the_app_is_api_only(tmp_path, monkeypatch):
    use_dist(monkeypatch, tmp_path / "no-dist-here")
    app = plain_app(tmp_path)
    assert app.state.spa_dir is None

    async def scenario():
        async with client_for(app) as client:
            for path in ("/", "/app"):
                response = await client.get(path)
                assert response.status_code == 404
                assert response.json() == NOT_FOUND
            assert (await client.get("/healthz")).status_code == 200

    asyncio.run(scenario())

    dist = make_dist(tmp_path, assets=False)
    use_dist(monkeypatch, dist)
    bare = plain_app(tmp_path)

    async def bare_scenario():
        async with client_for(bare) as client:
            assert (await client.get("/app")).status_code == 200
            missing = await client.get("/assets/x.js")
            assert missing.status_code == 404 and missing.json() == NOT_FOUND

    asyncio.run(bare_scenario())


def test_static_mount_refuses_traversal(tmp_path, monkeypatch):
    use_dist(monkeypatch, make_dist(tmp_path))
    (tmp_path / "secret.txt").write_text("mira-secret")
    app = plain_app(tmp_path)

    async def raw_get(path):
        sent = []

        asked = []

        async def receive():
            # One request body, then silence (a real server sends no more until disconnect).
            if not asked:
                asked.append(True)
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"test")],
            "server": ("test", 80),
        }
        await app(scope, receive, send)
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return next(m["status"] for m in sent if m["type"] == "http.response.start"), body

    async def scenario():
        async with client_for(app) as client:
            for path in ("/assets/%2e%2e/secret.txt", "/assets/..%2fsecret.txt"):
                response = await client.get(path)
                assert "mira-secret" not in response.text, path
            # The fallback never reads the file system: the app's own index comes back.
            response = await client.get("/app/%2e%2e/secret.txt")
            assert response.text == "<html>priya-home</html>"
        # The server decodes the path before the app sees it, so test the decoded form too.
        for path in ("/assets/../secret.txt", "/assets/../../secret.txt"):
            status, body = await raw_get(path)
            assert b"mira-secret" not in body, path
            assert status != 200, path

    asyncio.run(scenario())


def test_feed_and_viz_urls_follow_the_request_unless_configured(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "sarah")
            lan = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://192.168.1.20:8000",
                headers={"Authorization": client.headers["Authorization"]},
            )
            async with lan:
                feed = (await lan.post("/me/calendar-feed")).json()
                assert feed["url"].startswith("http://192.168.1.20:8000/calendar/")
                assert feed["webcal_url"].startswith("webcal://192.168.1.20:8000/calendar/")
                ticket = (
                    await lan.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
                ).json()
                assert ticket["url"].startswith("http://192.168.1.20:8000/query/viz/")
        async with running(
            tmp_path / "explicit", public_base_url="https://family.example/base/"
        ) as (
            app,
            client,
        ):
            await use_member(app, client, "sarah")
            lan = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://192.168.1.20:8000",
                headers={"Authorization": client.headers["Authorization"]},
            )
            async with lan:
                feed = (await lan.post("/me/calendar-feed")).json()
                assert feed["url"].startswith("https://family.example/base/calendar/")

    asyncio.run(scenario())


def test_link_rules_through_real_requests(tmp_path, monkeypatch):
    request = request_for()
    assert links.api_base_url(Settings(_env_file=None), request) == "http://192.168.1.20:8000"
    explicit = Settings(_env_file=None, public_base_url="https://family.example/base/")
    assert links.api_base_url(explicit, request) == "https://family.example/base"
    # Setting the value a family would also get by default still counts as setting it.
    same_as_default = Settings(_env_file=None, public_base_url="http://localhost:8000")
    assert links.api_base_url(same_as_default, request) == "http://localhost:8000"
    assert links.api_base_url(Settings(_env_file=None, public_base_url=" "), request) == (
        "http://192.168.1.20:8000"
    )

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://from-env.example")
    assert links.api_base_url(Settings(_env_file=None), request) == "https://from-env.example"
    monkeypatch.delenv("PUBLIC_BASE_URL")
    env_file = tmp_path / ".env"
    env_file.write_text("PUBLIC_BASE_URL=https://from-file.example/\n")
    assert links.api_base_url(Settings(_env_file=env_file), request) == "https://from-file.example"

    plain = Settings(_env_file=None)
    served = request_for(spa=tmp_path)
    unserved = request_for(spa=None)
    assert links.app_base_url(plain, served) == "http://192.168.1.20:8000"
    assert links.app_base_url(plain, unserved) == "http://localhost:5173"
    pinned = Settings(_env_file=None, frontend_url="https://app.example.com/")
    assert links.app_base_url(pinned, served) == "https://app.example.com"
    assert links.app_base_url(pinned, unserved) == "https://app.example.com"
    same_as_default = Settings(_env_file=None, frontend_url="http://localhost:5173")
    assert links.app_base_url(same_as_default, served) == "http://localhost:5173"
    # Behind a proxy that rewrites Host, the configured public address is the app's address
    # when the app is served here; an explicit frontend_url still wins; unserved keeps Vite's.
    proxied = Settings(_env_file=None, public_base_url="https://home.example/")
    behind = request_for(host="127.0.0.1:8000", spa=tmp_path)
    assert links.app_base_url(proxied, behind) == "https://home.example"
    both = Settings(
        _env_file=None,
        public_base_url="https://home.example",
        frontend_url="https://app.example.com",
    )
    assert links.app_base_url(both, behind) == "https://app.example.com"
    assert links.app_base_url(proxied, request_for(host="127.0.0.1:8000")) == (
        "http://localhost:5173"
    )


def test_viz_page_drops_same_origin_sandbox_only_on_one_origin(tmp_path, monkeypatch):
    use_dist(monkeypatch, make_dist(tmp_path))

    async def scenario():
        async with running(tmp_path / "one") as (_app, client):
            csp = (await ticket_page(client, HOUSEHOLD_GRAPH)).headers["content-security-policy"]
            assert csp.startswith("sandbox allow-scripts;")
            assert "allow-same-origin" not in csp
            assert "frame-ancestors http://test" in csp
        # The app is served here, so the frame never gets the app's origin, whatever is set.
        pinned = (
            ("base", {"public_base_url": "https://home.example"}),
            ("front-same-host", {"frontend_url": "http://test"}),
            ("front-other-host", {"frontend_url": "https://app.example.com"}),
        )
        for name, kwargs in pinned:
            async with running(tmp_path / name, **kwargs) as (_app, client):
                page = await ticket_page(client, HOUSEHOLD_GRAPH)
                csp = page.headers["content-security-policy"]
                assert csp.startswith("sandbox allow-scripts;"), name
                assert "allow-same-origin" not in csp, name
        # Without a served app (a split deploy) the two origins differ and the old rule holds.
        use_dist(monkeypatch, tmp_path / "no-spa")
        async with running(tmp_path / "split", frontend_url="https://app.example.com") as (
            _app,
            client,
        ):
            csp = (await ticket_page(client, HOUSEHOLD_GRAPH)).headers["content-security-policy"]
            assert csp.startswith("sandbox allow-scripts allow-same-origin")
            assert "frame-ancestors https://app.example.com" in csp

    asyncio.run(scenario())


def test_viz_page_gets_a_storage_shim_only_when_the_frame_has_an_opaque_origin(
    tmp_path, monkeypatch
):
    shim = "<script>/*wg-storage-shim*/"
    use_dist(monkeypatch, make_dist(tmp_path))

    async def scenario():
        async with running(tmp_path / "one") as (_app, client):
            page = (await ticket_page(client, HOUSEHOLD_GRAPH)).text
            # The viz bundle reads window.localStorage unguarded; the shim must run before it.
            assert shim in page
            assert page.index("<script") == page.index(shim)
            body = page[page.index(shim) : page.index("</script>", page.index(shim))]
            for name in ("localStorage", "sessionStorage", "getItem", "setItem", "removeItem"):
                assert name in body
            assert "clear" in body and "key" in body and "length" in body
        use_dist(monkeypatch, tmp_path / "no-spa")
        async with running(tmp_path / "split", frontend_url="https://app.example.com") as (
            _app,
            client,
        ):
            assert shim not in (await ticket_page(client, HOUSEHOLD_GRAPH)).text

    asyncio.run(scenario())


def test_startup_app_url_rules(tmp_path, monkeypatch):
    plain = Settings(_env_file=None)
    explicit = Settings(_env_file=None, public_app_url="https://family.example/")
    use_dist(monkeypatch, tmp_path / "no-spa")
    assert links.startup_app_url(plain) == "http://localhost:5173"
    use_dist(monkeypatch, make_dist(tmp_path))
    assert links.startup_app_url(explicit) == "https://family.example"
    same_as_default = Settings(_env_file=None, public_app_url="http://localhost:5173")
    assert links.startup_app_url(same_as_default) == "http://localhost:5173"
    assert links.startup_app_url(plain, bind_host="127.0.0.1") == "http://localhost:8000"
    monkeypatch.setattr(links, "lan_ip", lambda: "192.168.1.20")
    assert links.startup_app_url(plain, bind_host="0.0.0.0") == "http://192.168.1.20:8000"
    assert links.startup_app_url(plain, bind_host="0.0.0.0", port=9000) == (
        "http://192.168.1.20:9000"
    )
    monkeypatch.setattr(links, "lan_ip", lambda: None)
    assert links.startup_app_url(plain, bind_host="0.0.0.0") == "http://localhost:8000"
    # An empty value never crashes and falls back to the default address.
    assert links.startup_app_url(Settings(_env_file=None, public_app_url="")) == (
        "http://localhost:8000"
    )


def test_is_loopback_and_lan_ip(monkeypatch):
    for host in ("127.0.0.1", "127.0.0.5", "::1", "localhost"):
        assert links.is_loopback(host), host
    for host in ("0.0.0.0", "::", "192.168.1.20", "not-a-host"):
        assert not links.is_loopback(host), host

    class Broken:
        def __init__(self, *_args):
            raise OSError("no network")

    monkeypatch.setattr(socket, "socket", Broken)
    assert links.lan_ip() is None

    class Loopback:
        def __init__(self, *_args):
            pass

        def connect(self, _address):
            pass

        def getsockname(self):
            return ("127.0.0.1", 5000)

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", Loopback)
    assert links.lan_ip() is None
    monkeypatch.undo()
    found = links.lan_ip()
    assert found is None or not ipaddress.ip_address(found).is_loopback


def test_lifespan_prints_the_setup_link_and_the_network_address(tmp_path, monkeypatch, capsys):
    use_dist(monkeypatch, make_dist(tmp_path))
    monkeypatch.setattr(links, "lan_ip", lambda: "192.168.1.20")

    async def start(folder, **kwargs):
        async with empty_app(tmp_path / folder, **kwargs):
            pass
        return capsys.readouterr().out

    out = asyncio.run(start("open", bind_host="0.0.0.0"))
    assert "wegotchu setup link: http://192.168.1.20:8000/app/start#setup=wgs_" in out
    assert "wegotchu on your network: http://192.168.1.20:8000/app\n" in out

    out = asyncio.run(start("loop", bind_host="127.0.0.1"))
    assert "wegotchu setup link: http://localhost:8000/app/start#setup=wgs_" in out
    assert "on your network" not in out

    out = asyncio.run(start("pinned", bind_host="0.0.0.0", public_app_url="https://family.example"))
    assert "wegotchu setup link: https://family.example/app/start#setup=wgs_" in out

    use_dist(monkeypatch, tmp_path / "no-spa")
    out = asyncio.run(start("nospa", bind_host="0.0.0.0"))
    assert "wegotchu setup link: http://localhost:5173/app/start#setup=wgs_" in out
    assert "on your network" not in out


def test_serve_opens_one_lifespan_and_keeps_the_data_dir_error(tmp_path, monkeypatch, capsys):
    import uvicorn

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("START_EMPTY", "true")
    calls = []

    def fake(app, **kwargs):
        # No lifespan may have run before uvicorn starts the app, or a store would exist.
        assert not (tmp_path / "data" / "household").exists()
        calls.append(kwargs)

    monkeypatch.setattr(uvicorn, "run", fake)
    tasks.serve()
    expected = Settings(_env_file=None)
    assert calls == [
        {
            "host": expected.bind_host,
            "port": expected.port,
            "proxy_headers": False,
            "timeout_graceful_shutdown": tasks.GRACEFUL_SHUTDOWN_S,
        }
    ]

    monkeypatch.setenv("DATA_DIR", "relate-data")
    monkeypatch.setattr(tasks, "ROOT", tmp_path)
    calls.clear()
    with pytest.raises(SystemExit) as stopped:
        tasks.serve()
    assert stopped.value.code == 1
    assert "START_EMPTY" in capsys.readouterr().err
    assert calls == []


def test_demo_and_dev_pass_host_and_matching_env(tmp_path, monkeypatch, capsys):
    use_dist(monkeypatch, make_dist(tmp_path))
    monkeypatch.setattr(links, "lan_ip", lambda: "192.168.1.20")
    runs = []
    monkeypatch.setattr(tasks.subprocess, "run", lambda cmd, **kw: runs.append((cmd, kw)))

    def invoke(*argv):
        runs.clear()
        monkeypatch.setattr(sys, "argv", ["tasks.py", *argv])
        tasks.main()
        return runs[-1]

    def host_of(cmd):
        return cmd[cmd.index("--host") + 1]

    demo_dir = f"DIR={tmp_path / 'demo'}"
    cmd, kw = invoke("demo", demo_dir)
    assert host_of(cmd) == "127.0.0.1"
    assert kw["env"]["BIND_HOST"] == "127.0.0.1"
    assert kw["env"]["START_EMPTY"] == "false"  # a .env with START_EMPTY=true must not crash demo
    capsys.readouterr()

    cmd, kw = invoke("demo", demo_dir, "HOST=0.0.0.0")
    assert host_of(cmd) == "0.0.0.0"
    assert kw["env"]["BIND_HOST"] == "0.0.0.0" and kw["env"]["PORT"] == "8000"
    printed = capsys.readouterr().out
    assert "http://192.168.1.20:8000/app/join#code=wgi_" in printed

    cmd, kw = invoke("dev")
    assert host_of(cmd) == "127.0.0.1"
    assert kw["env"]["PUBLIC_APP_URL"] == "http://localhost:5173"
    assert kw["env"]["FRONTEND_URL"] == "http://localhost:5173"
    cmd, _kw = invoke("dev", "HOST=0.0.0.0")
    assert host_of(cmd) == "0.0.0.0"


def test_demo_ignores_localhost_pins_copied_from_an_old_env_example(tmp_path, monkeypatch, capsys):
    use_dist(monkeypatch, make_dist(tmp_path))
    monkeypatch.setattr(links, "lan_ip", lambda: "192.168.1.20")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "PUBLIC_BASE_URL=http://localhost:8000\n"
        "FRONTEND_URL=http://localhost:5173\n"
        "PUBLIC_APP_URL=http://localhost:5173\n"
    )
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    runs = []
    monkeypatch.setattr(tasks.subprocess, "run", lambda cmd, **kw: runs.append((cmd, kw)))
    monkeypatch.setattr(
        sys, "argv", ["tasks.py", "demo", f"DIR={tmp_path / 'demo'}", "HOST=0.0.0.0"]
    )
    tasks.main()
    assert "http://192.168.1.20:8000/app/join#code=wgi_" in capsys.readouterr().out
    env = runs[-1][1]["env"]
    # A blank value counts as not set, and an env var beats the .env file.
    assert [env[k] for k in ("PUBLIC_BASE_URL", "FRONTEND_URL", "PUBLIC_APP_URL")] == ["", "", ""]
