"""Cross-platform entry points for development tasks."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / "backend" / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def default_data_dir(settings) -> Path:
    from backend.app.datadir import resolve_storage

    return resolve_storage(settings, ROOT).data_dir


def run(*args: str) -> None:
    subprocess.run(args, cwd=ROOT, check=True)


async def reset(out: Path, *, empty: bool = False) -> None:
    from backend.app.config import Settings
    from backend.app.embed.embedder import get_embedder
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.household import build_household
    from backend.app.graph.private import PrivateRegistry
    from backend.app.graph.schema import HOUSEHOLD_CONSTRAINTS, apply_schema
    from backend.app.graph.vault import KeyRing
    from backend.app.ingest.seed import load_seed

    seed_dir = ROOT / "seed"
    seed = load_seed(seed_dir)
    keys = KeyRing(out / "keys")
    people = [] if empty else [p for p in seed.household.people if p.has_agent]
    targets = [out / "household", *[out / "private" / p.id for p in people]]
    for path in targets:
        if path.exists():
            raise FileExistsError(f"store already exists: {path}")
    for person in people:
        if keys.has_key(person.id):
            raise FileExistsError(
                f"key already exists: {out / 'keys' / (person.id + '.key')}"
            )
    household = StoreActor(out / "household")
    registry = PrivateRegistry(out, keys, {})
    try:
        await household.start()
        if empty:
            await apply_schema(household, HOUSEHOLD_CONSTRAINTS)
        else:
            await build_household(
                household, seed, seed_dir, get_embedder(Settings()), keys=keys
            )
            for person in people:
                await registry.open(person.id, build=seed.private[person.id])
        await household.flush()
        await registry.flush_all()
    finally:
        await registry.close_all()
        await household.close()
    if empty:
        await setup_code(out)


async def setup_code(directory: Path) -> None:
    from backend.app.auth.tokens import AuthStore
    from backend.app.config import Settings
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.schema import initialize_auth
    from backend.app.links import startup_app_url
    from backend.app.onboarding import setup_link

    actor = StoreActor(directory / "auth")
    try:
        await actor.start()
        await initialize_auth(actor)
        code = await AuthStore(actor, None).issue_setup_code()
        print("wegotchu setup link: " + setup_link(startup_app_url(Settings()), code))
    except Exception as exc:
        if "storage locked" in str(exc).lower():
            raise RuntimeError("stop the server first") from None
        raise
    finally:
        await actor.close()


async def recovery_code(directory: Path) -> None:
    """Print a fresh recovery code for the first admin; the old code stops working."""
    from backend.app.auth.tokens import AuthStore
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.schema import initialize_auth

    if not (directory / "household").is_dir():
        raise FileNotFoundError(
            f"household store does not exist: {directory / 'household'}"
        )
    auth_actor = StoreActor(directory / "auth")
    household = StoreActor(directory / "household", read_only=True)
    try:
        # The auth store opens first: a running server holds it, so this refuses cleanly.
        await auth_actor.start()
        await household.start()
        await initialize_auth(auth_actor)
        admins = await household.read(
            "MATCH (p:Person {admin: true, has_agent: true}) "
            "RETURN p.id AS id ORDER BY p.seq, p.id LIMIT 1"
        )
        if not admins:
            raise RuntimeError("no admin exists yet; open the setup link instead")
        code = await AuthStore(auth_actor, household).issue_recovery_code(
            admins[0]["id"]
        )
        print("wegotchu recovery code: " + code)
    except Exception as exc:
        if "storage locked" in str(exc).lower():
            raise RuntimeError("stop the server first") from None
        raise
    finally:
        await household.close()
        await auth_actor.close()


async def invite(person_id: str, directory: Path) -> None:
    from backend.app.auth.tokens import AuthStore
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.schema import initialize_auth

    if not (directory / "household").is_dir():
        raise FileNotFoundError(
            f"household store does not exist: {directory / 'household'}"
        )
    auth_actor = StoreActor(directory / "auth")
    household = StoreActor(directory / "household", read_only=True)
    try:
        await household.start()
        await auth_actor.start()
        await initialize_auth(auth_actor)
        code = await AuthStore(auth_actor, household).create_invite(person_id)
        print(code)
    finally:
        await auth_actor.close()
        await household.close()


async def demo_links(directory: Path, host: str = "127.0.0.1") -> list[str]:
    from backend.app.auth.tokens import AuthStore
    from backend.app.config import Settings
    from backend.app.embed.embedder import get_embedder
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.household import build_household
    from backend.app.graph.private import PrivateRegistry
    from backend.app.graph.schema import initialize_auth
    from backend.app.graph.vault import KeyRing
    from backend.app.ingest.ics import expand_calendar
    from backend.app.ingest.seed import load_seed
    from backend.app.links import startup_app_url

    directory.mkdir(parents=True, exist_ok=True)
    keys = KeyRing(directory / "keys")
    seed = load_seed(ROOT / "seed")
    household_path = directory / "household"
    registry = PrivateRegistry(directory, keys, {})
    if not household_path.exists():
        household = StoreActor(household_path)
        try:
            await household.start()
            await build_household(
                household,
                seed,
                ROOT / "seed",
                get_embedder(Settings(embeddings="mock")),
                keys=keys,
            )
            for person in seed.household.people:
                if person.has_agent:
                    await registry.open(person.id, build=seed.private[person.id])
            await household.flush()
            await registry.flush_all()
        finally:
            await registry.close_all()
            await household.close()
    # Restore only known fictional seed fields; unknown records remain untouched.
    missing_keys = [
        person.id
        for person in seed.household.people
        if person.has_agent
        and (directory / "private" / person.id).is_dir()
        and not keys.has_key(person.id)
    ]
    household = StoreActor(household_path)
    try:
        if missing_keys:
            await household.start()
            people = await household.read(
                "MATCH (p:Person) RETURN p.id AS id, p.name AS name"
            )
            expected = {(person.id, person.name) for person in seed.household.people}
            if {(person["id"], person["name"]) for person in people} != expected:
                raise ValueError(
                    "missing demo keys can only be restored for the fictional seed household"
                )
            for person_id in missing_keys:
                private_seed = seed.private[person_id]
                keys.ensure_key(person_id)
                store = await registry.open(person_id)
                statements = []
                for item in private_seed.constraints:
                    statements.append(
                        (
                            (
                                "MATCH (c:Constraint {id: $id, commitment_uid: $uid}) "
                                "SET c.alternatives_json=$alternatives, c.private_text=$text"
                            ),
                            {
                                "id": f"{person_id}:{item.commitment_uid}",
                                "uid": item.commitment_uid,
                                "alternatives": keys.seal(
                                    person_id,
                                    json.dumps(
                                        [
                                            v.model_dump(mode="json")
                                            for v in item.alternatives
                                        ]
                                    ),
                                ),
                                "text": keys.seal(person_id, item.private_text),
                            },
                        )
                    )
                for label, items in (
                    ("Preference", private_seed.preferences),
                    ("Limit", private_seed.limits),
                ):
                    statements.extend(
                        (
                            f"MATCH (n:{label} {{id: $id}}) SET n.text=$text",
                            {"id": item.id, "text": keys.seal(person_id, item.text)},
                        )
                        for item in items
                    )
                if statements:
                    await store.transaction(statements)
                records = expand_calendar(
                    (ROOT / "seed" / f"{person_id}.ics").read_bytes(),
                    person_id,
                    seed.household.date - timedelta(days=seed.household.date.weekday()),
                )
                for record in records:
                    if record.uid in seed.household.busy_only:
                        await household.write(
                            "MATCH (c:Commitment {id: $id, uid: $uid, owner_id: $owner, visibility: 'busy_only', title: 'Busy'}) "
                            "SET c.title_sealed=$sealed",
                            {
                                "id": record.id,
                                "uid": record.uid,
                                "owner": person_id,
                                "sealed": keys.seal(person_id, record.title),
                            },
                        )
            await household.flush()
            await registry.flush_all()
    finally:
        await registry.close_all()
        await household.close()
    auth_actor = StoreActor(directory / "auth")
    household = StoreActor(directory / "household", read_only=True)
    try:
        await household.start()
        await auth_actor.start()
        await initialize_auth(auth_actor)
        auth = AuthStore(auth_actor, household)
        links = []
        # Blank means not set: demo links follow the bind, not URLs pinned in an old .env.
        unpinned = Settings(public_base_url="", frontend_url="", public_app_url="")
        base = startup_app_url(unpinned, bind_host=host, port=8000)
        people = await household.read(
            "MATCH (p:Person {has_agent: true}) RETURN p.id AS id, p.name AS name ORDER BY p.seq"
        )
        for person in people:
            code = await auth.create_invite(person["id"])
            links.append(f"{person['name']}: {base}/app/join#code={code}")
    finally:
        await auth_actor.close()
        await household.close()
    for link in links:
        print(link)
    return links


async def prepare_serve(settings) -> None:
    """Initialize only fresh stores, using the same key and store lifecycle as the app.

    `serve` no longer calls this (it opened the lifespan twice); only test_deploy.py does.
    """
    from backend.app.main import create_app

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        pass


# Compose and the systemd unit allow 40 s, which leaves the rest for the flush.
GRACEFUL_SHUTDOWN_S = 20


def serve_kwargs(settings) -> dict:
    """Bind address, port and shutdown wait; proxy headers stay off so the app reads the client."""
    return {
        "host": settings.bind_host,
        "port": settings.port,
        "proxy_headers": False,
        "timeout_graceful_shutdown": GRACEFUL_SHUTDOWN_S,
    }


def serve() -> None:
    import uvicorn

    from backend.app.config import Settings
    from backend.app.datadir import DataDirError, resolve_storage
    from backend.app.main import create_app

    settings = Settings()
    try:
        resolve_storage(settings, ROOT)
    except DataDirError as err:
        print(str(err), file=sys.stderr)
        raise SystemExit(1) from None
    uvicorn.run(create_app(settings), **serve_kwargs(settings))


async def save_or_restore(target: str, options: dict) -> None:
    from backend.app.config import Settings
    from backend.app.datadir import resolve_storage
    from backend.app.tools import backup

    def path(value: str) -> Path:
        return ROOT / value  # an absolute value stays itself

    if target == "restore":
        if "FROM" not in options or "DIR" not in options:
            raise ValueError("restore requires FROM=<zip> DIR=<new folder>")
        await backup.restore(path(options["FROM"]), path(options["DIR"]))
        print(f"Restored into {path(options['DIR'])}. Every store opens.")
        return
    settings = Settings()
    storage = resolve_storage(settings, ROOT)
    data_dir, imports = storage.data_dir, storage.imports_dir
    if "DIR" in options:
        data_dir = path(options["DIR"])
        imports = data_dir / "imports"
    out = path(options["OUT"]) if "OUT" in options else None
    if out is None:
        out = ROOT / "backups" / f"wegotchu-{datetime.now():%Y%m%d-%H%M%S}.zip"
    keys = settings.resolved_keys_dir(data_dir)
    await backup.backup(data_dir, path(str(keys)), imports, out)
    print(
        f"Backup written to {out}. It holds the family's keys: keep it somewhere safe."
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "target",
        choices=(
            "serve",
            "setup-code",
            "recovery-code",
            "setup",
            "test",
            "lint",
            "smoke",
            "reset",
            "dev",
            "query",
            "viz",
            "export",
            "checkpoint",
            "demo-data",
            "invite",
            "demo",
            "backup",
            "restore",
        ),
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--embedder", choices=("mock", "local"), default="mock")
    parser.add_argument("options", nargs="*", metavar="KEY=VALUE")
    args = parser.parse_args()
    options = {}
    for option in args.options:
        key, separator, value = option.partition("=")
        if not separator or key not in (
            "Q",
            "RUN_ID",
            "DIR",
            "OUT",
            "PERSON",
            "EMPTY",
            "LIVE",
            "HOST",
            "FROM",
        ):
            parser.error(f"unknown option: {option}")
        options[key] = value
    target = args.target
    if target in ("setup-code", "recovery-code"):
        from backend.app.config import Settings

        try:
            directory = Path(options.get("DIR", str(default_data_dir(Settings()))))
            if not directory.is_absolute():
                directory = ROOT / directory
            asyncio.run(
                setup_code(directory)
                if target == "setup-code"
                else recovery_code(directory)
            )
        except Exception as exc:  # noqa: BLE001 - CLI reports a safe storage error
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        return
    if target == "serve":
        serve()
        return
    if target == "invite":
        person = options.get("PERSON")
        if not person:
            parser.error("invite requires PERSON=<id>")
        from backend.app.config import Settings

        try:
            directory = Path(options.get("DIR", str(default_data_dir(Settings()))))
            asyncio.run(invite(person, directory))
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        return
    if target in ("backup", "restore"):
        try:
            asyncio.run(save_or_restore(target, options))
        except Exception as exc:  # noqa: BLE001 - CLI reports a safe storage error
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        return
    host = options.get("HOST", "127.0.0.1")
    if target == "demo":
        directory = args.out or Path(options.get("DIR", str(ROOT / "relate-data")))
        try:
            asyncio.run(demo_links(directory, host))
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        env = os.environ.copy()
        env.update(
            {
                "DEMO_GUESTS": "true",
                "DATA_DIR": str(directory.resolve()),
                "BIND_HOST": host,
                "PORT": "8000",
                # demo serves the committed household; START_EMPTY=true there is refused.
                "START_EMPTY": "false",
                # Blank beats .env and means not set, so links follow the address in use.
                "PUBLIC_BASE_URL": "",
                "FRONTEND_URL": "",
                "PUBLIC_APP_URL": "",
            }
        )
        if options.get("LIVE") != "1":
            # LIVE=1 keeps the provider, key and embeddings from .env.
            env.update({"LLM_PROVIDER": "mock", "EMBEDDINGS": "mock"})
        subprocess.run(
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                host,
                "--port",
                "8000",
            ],
            cwd=ROOT / "backend",
            env=env,
            check=True,
        )
        return
    if target in ("query", "viz", "export", "checkpoint", "demo-data"):
        from backend.app.tools import judgekit

        directory = Path(options.get("DIR", str(ROOT / "relate-data")))
        try:
            if target == "query":
                if "Q" not in options:
                    parser.error("query requires Q=<file>")
                asyncio.run(
                    judgekit.query(directory, Path(options["Q"]), options.get("RUN_ID"))
                )
            elif target == "viz":
                out = args.out or Path(
                    options.get("OUT", str(ROOT / "assets" / "household.html"))
                )
                asyncio.run(judgekit.viz(directory, out))
            elif target == "export":
                out = args.out or Path(
                    options.get("OUT", str(ROOT / "exports" / "household-snapshot.rl"))
                )
                asyncio.run(judgekit.export(directory, out))
            elif target == "checkpoint":
                asyncio.run(judgekit.checkpoint(directory))
            else:
                if args.out is None:
                    parser.error("demo-data requires --out DIR")
                asyncio.run(judgekit.demo_data(args.out, embedder=args.embedder))
        except Exception as exc:  # noqa: BLE001 - CLI reports database and filesystem errors
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        return
    if target == "setup":
        if not PYTHON.exists():
            run(sys.executable, "-m", "venv", str(VENV))
        run(str(PYTHON), "-m", "pip", "install", "-e", "backend[dev]")
    elif target == "test":
        # Pytest deletes an existing basetemp. Never reuse a path.
        base = ROOT / ".scratch" / "codex" / "pytest" / f"S1-{uuid.uuid4().hex}"
        base.parent.mkdir(parents=True, exist_ok=True)
        run(
            str(PYTHON),
            "-m",
            "pytest",
            "-c",
            "backend/pyproject.toml",
            "backend/tests",
            "--basetemp",
            str(base),
        )
    elif target == "lint":
        run(str(PYTHON), "-m", "ruff", "check", "backend", "tasks.py")
        run(str(PYTHON), "-m", "ruff", "format", "--check", "backend", "tasks.py")
    elif target == "dev":
        env = os.environ.copy()
        env.update({"BIND_HOST": host, "PORT": "8000"})
        # A stale frontend/dist must not take over the setup link while Vite is the app.
        env.setdefault("PUBLIC_APP_URL", "http://localhost:5173")
        env.setdefault("FRONTEND_URL", "http://localhost:5173")
        subprocess.run(
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                host,
                "--port",
                "8000",
            ],
            cwd=ROOT / "backend",
            env=env,
            check=True,
        )
    elif target == "smoke":
        run(str(PYTHON), "backend/scripts/relate_smoke_test.py")
    else:
        asyncio.run(
            reset(args.out or ROOT / "relate-data", empty=options.get("EMPTY") == "1")
        )


if __name__ == "__main__":
    main()
