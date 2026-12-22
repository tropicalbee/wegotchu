"""Static checks on the packaging files. Nothing here runs docker, systemd or a scheduler."""

import asyncio
import configparser
import re
from pathlib import Path

import tasks
import yaml
from backend.app import links, main
from backend.app.config import Settings
from backend.tests.test_onboarding import empty_app
from backend.tests.test_sameorigin import clean_env, make_dist, use_dist  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "backend" / "Dockerfile"
COMPOSE = REPO / "docker-compose.yml"
UNIT = REPO / "deploy" / "wegotchu.service"


def instructions(text: str) -> list[tuple[str, str]]:
    """Dockerfile instructions with continuation lines joined, comments and blanks dropped."""
    joined = re.sub(r"\\\r?\n", " ", text)
    found = []
    for line in joined.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            keyword, _, rest = line.partition(" ")
            found.append((keyword.upper(), rest.strip()))
    return found


def stages() -> list[list[tuple[str, str]]]:
    result: list[list[tuple[str, str]]] = []
    for keyword, rest in instructions(DOCKERFILE.read_text()):
        if keyword == "FROM":
            result.append([])
        result[-1].append((keyword, rest))
    return result


def seconds(value: str) -> int:
    assert value.endswith("s"), value
    return int(value[:-1])


def test_dockerfile_builds_the_app_in_a_node_stage_and_copies_it_where_spa_looks():
    built = stages()
    assert len(built) == 2
    first, last = built
    from_line = first[0][1]
    image, _, alias = from_line.partition(" AS ")
    assert image.startswith("node:")
    assert int(image.removeprefix("node:").split("-")[0].split(".")[0]) >= 22
    assert alias.strip()
    run_text = " ".join(rest for keyword, rest in first if keyword == "RUN")
    assert "npm ci" in run_text and "npm run build" in run_text
    assert "VITE_API_URL" not in " ".join(rest for _keyword, rest in first)
    # The conftest patches spa.DEFAULT_DIST, so check the source for where the app is looked up.
    assert '"frontend" / "dist"' in (REPO / "backend" / "app" / "spa.py").read_text()
    expected = "/app/" + (main.ROOT / "frontend" / "dist").relative_to(main.ROOT).as_posix()
    assert expected == "/app/frontend/dist"
    copies = [
        rest.split() for keyword, rest in last if keyword == "COPY" and f"--from={alias}" in rest
    ]
    assert [c[-1] for c in copies] == [expected]
    keywords = [(keyword, rest) for keyword, rest in last]
    copy_at = next(i for i, (k, r) in enumerate(keywords) if k == "COPY" and "--from=" in r)
    chown_at = next(i for i, (k, r) in enumerate(keywords) if k == "RUN" and "chown" in r)
    assert copy_at < chown_at
    assert [rest for keyword, rest in last if keyword == "WORKDIR"] == ["/app"]


def test_dockerfile_healthcheck_uses_readyz_without_curl():
    text = DOCKERFILE.read_text()
    checks = [rest for keyword, rest in instructions(text) if keyword == "HEALTHCHECK"]
    assert len(checks) == 1
    check = checks[0]
    assert "/readyz" in check and "PORT" in check and "urllib" in check
    start = re.search(r"--start-period=(\d+)s", check)
    assert start and int(start.group(1)) >= 60
    assert "curl" not in text.lower() and "wget" not in text.lower()


def test_dockerfile_keeps_the_runtime_guards():
    last = stages()[-1]
    users = [rest for keyword, rest in last if keyword == "USER"]
    assert users and users[-1].split(":")[0].isdigit() and users[-1].split(":")[0] != "0"
    assert [rest for keyword, rest in last if keyword == "CMD"] == [
        '["python", "tasks.py", "serve"]'
    ]
    for keyword, rest in instructions(DOCKERFILE.read_text()):
        if keyword != "COPY":
            continue
        sources = [t for t in rest.split() if not t.startswith("--")][:-1]
        for source in sources:
            assert source not in (".", "./"), rest
            assert not source.startswith((".env", "relate-data", "imports")), rest
    env = " ".join(rest for keyword, rest in last if keyword == "ENV")
    assert re.search(r"DATA_DIR=/data\b", env) and re.search(r"KEYS_DIR=/data\b", env)


def test_dockerignore_keeps_secrets_and_stores_out_of_the_build():
    lines = (REPO / ".dockerignore").read_text().split()
    for entry in (
        ".env",
        "**/.env",
        "**/.env.*",
        "**/*.key",
        "relate-data*",
        "**/keys",
        "**/node_modules",
        "frontend/dist",
        ".scratch",
        "backend/.venv",
    ):
        assert entry in lines, entry


def test_render_blueprint_still_matches_the_image():
    services = {
        s["name"]: s for s in yaml.safe_load((REPO / "render.yaml").read_text())["services"]
    }
    backend = services["wegotchu-backend"]
    assert backend["dockerfilePath"] == "./backend/Dockerfile"
    assert backend["dockerContext"] == "."
    assert backend["healthCheckPath"] == "/healthz"
    assert (REPO / "backend" / "Dockerfile").is_file()
    frontend = next(s for s in services.values() if s["runtime"] == "static")
    assert frontend["rootDir"] == "frontend"
    assert "VITE_API_URL" in [item["key"] for item in frontend["envVars"]]


def compose_service() -> dict:
    document = yaml.safe_load(COMPOSE.read_text())
    assert list(document["services"]) == ["wegotchu"]
    return document["services"]["wegotchu"]


def test_compose_restarts_and_keeps_data_and_keys_out_of_the_image():
    document = yaml.safe_load(COMPOSE.read_text())
    service = compose_service()
    assert service["build"]["dockerfile"] == "backend/Dockerfile"
    assert service["restart"] == "unless-stopped"
    volume = next(v for v in service["volumes"] if v.endswith(":/data"))
    assert volume.split(":")[0] in document["volumes"]
    env = service["environment"]
    assert env["DATA_DIR"] == "/data"
    assert env["START_EMPTY"] == "true"
    assert env["BIND_HOST"] == "0.0.0.0"
    assert env["PORT"] == "8000"
    assert {"path": ".env", "required": False} in service["env_file"]
    assert any(str(p).split(":")[-1] == "8000" for p in service["ports"])
    for name, value in env.items():
        if name.endswith(("_API_KEY", "_SECRET")):
            assert not value, name
    text = COMPOSE.read_text()
    assert not any(prefix in text for prefix in ("gsk_", "AIza", "nvapi-"))


def unit_options() -> dict[str, str]:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read_string(UNIT.read_text())
    return {key: value for section in parser.sections() for key, value in parser[section].items()}


def test_stop_windows_leave_room_for_the_flush():
    floor = tasks.GRACEFUL_SHUTDOWN_S + 10
    assert seconds(compose_service()["stop_grace_period"]) >= floor
    assert int(unit_options()["TimeoutStopSec"]) >= floor
    kwargs = tasks.serve_kwargs(Settings(_env_file=None))
    assert kwargs["timeout_graceful_shutdown"] == tasks.GRACEFUL_SHUTDOWN_S


def test_service_files_restart_and_use_the_project_python():
    options = unit_options()
    assert options["Restart"] == "always"
    assert options["KillSignal"] == "SIGTERM"
    assert options["WantedBy"] == "multi-user.target"
    assert options["ExecStart"].endswith("tasks.py serve")
    assert options["ExecStart"].split()[0].endswith("/.venv/bin/python")
    # Without it the one-time setup link sits in the stdout buffer and journalctl shows nothing.
    assert options["Environment"] == "PYTHONUNBUFFERED=1"


def test_setup_doc_shows_the_commands_but_the_code_never_registers_a_service():
    doc = (REPO / "documentation" / "SETUP.md").read_text()
    for command in ("docker compose up", "systemctl enable", "Register-ScheduledTask"):
        assert command in doc, command
    assert "schtasks" not in doc
    sources = [REPO / "tasks.py", *(REPO / "backend" / "app").glob("**/*.py")]
    for path in sources:
        text = path.read_text(encoding="utf-8").lower()
        for word in ("register-scheduledtask", "schtasks", "systemctl", "launchctl", "sc.exe"):
            assert word not in text, (path.name, word)
        if path.name != "tasks.py":
            assert "docker" not in text, path.name


def test_network_line_is_skipped_when_the_app_address_is_pinned(tmp_path, monkeypatch, capsys):
    use_dist(monkeypatch, make_dist(tmp_path))
    monkeypatch.setattr(links, "lan_ip", lambda: "192.168.1.20")

    async def start(folder, **kwargs):
        async with empty_app(tmp_path / folder, bind_host="0.0.0.0", **kwargs):
            pass
        return capsys.readouterr().out

    out = asyncio.run(start("open"))
    assert "wegotchu on your network: http://192.168.1.20:8000/app" in out
    out = asyncio.run(start("pinned", public_app_url="http://localhost:8000"))
    assert "wegotchu on your network:" not in out
    assert "wegotchu setup link: http://localhost:8000/app/start#setup=wgs_" in out


def test_advertise_lan_follows_explicit_public_app_url(monkeypatch):
    assert links.advertise_lan(Settings(_env_file=None)) is True
    assert (
        links.advertise_lan(Settings(_env_file=None, public_app_url="http://localhost:8000"))
        is False
    )
    monkeypatch.setenv("PUBLIC_APP_URL", "http://localhost:8000")
    assert links.advertise_lan(Settings(_env_file=None)) is False
    monkeypatch.setenv("PUBLIC_APP_URL", "")
    assert links.advertise_lan(Settings(_env_file=None)) is True
