"""Cross-platform entry points for development tasks."""

import argparse
import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / "backend" / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args: str) -> None:
    subprocess.run(args, cwd=ROOT, check=True)


async def reset(out: Path) -> None:
    from backend.app.config import Settings
    from backend.app.embed.embedder import get_embedder
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.household import build_household
    from backend.app.graph.private import PrivateStore, build_private
    from backend.app.graph.vault import KeyRing
    from backend.app.ingest.seed import load_seed

    seed_dir = ROOT / "seed"
    seed = load_seed(seed_dir)
    keys = KeyRing(out / "keys")
    targets = [(out / "household", None)] + [
        (out / "private" / person.id, person.id)
        for person in seed.household.people
        if person.has_agent
    ]
    for path, _ in targets:
        if path.exists():
            raise FileExistsError(f"store already exists: {path}")
    for _, person_id in targets:
        if person_id is not None and keys.has_key(person_id):
            raise FileExistsError(
                f"key already exists: {out / 'keys' / (person_id + '.key')}"
            )
    os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
    for path, person_id in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        actor = StoreActor(path)
        try:
            await actor.start()
            if person_id is None:
                await build_household(actor, seed, seed_dir, get_embedder(Settings()))
            else:
                await build_private(
                    PrivateStore(actor, person_id, keys), seed.private[person_id]
                )
            await actor.flush()
        finally:
            await actor.close()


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


async def demo_links(directory: Path) -> list[str]:
    from backend.app.auth.tokens import AuthStore
    from backend.app.config import Settings
    from backend.app.embed.embedder import get_embedder
    from backend.app.graph.actor import StoreActor
    from backend.app.graph.household import build_household
    from backend.app.graph.private import PrivateStore, build_private
    from backend.app.graph.schema import initialize_auth
    from backend.app.graph.vault import KeyRing
    from backend.app.ingest.seed import load_seed

    directory.mkdir(parents=True, exist_ok=True)
    keys = KeyRing(directory / "keys")
    seed = load_seed(ROOT / "seed")
    household_path = directory / "household"
    if not household_path.exists():
        household = StoreActor(household_path)
        actors = [household]
        try:
            await household.start()
            await build_household(
                household,
                seed,
                ROOT / "seed",
                get_embedder(Settings(embeddings="mock")),
            )
            (directory / "private").mkdir(parents=True, exist_ok=True)
            for person in seed.household.people:
                if person.has_agent:
                    actor = StoreActor(directory / "private" / person.id)
                    actors.append(actor)
                    await actor.start()
                    await build_private(
                        PrivateStore(actor, person.id, keys), seed.private[person.id]
                    )
            for actor in actors:
                await actor.flush()
        finally:
            for actor in actors:
                await actor.close()
    # A fresh clone has committed private stores sealed with keys that were never shared.
    # Re-seal them with new keys through the actor; no file is touched.
    for person in seed.household.people:
        path = directory / "private" / person.id
        if person.has_agent and path.is_dir() and not keys.has_key(person.id):
            actor = StoreActor(path)
            try:
                await actor.start()
                await actor.write("MATCH (n) DETACH DELETE n")
                await build_private(
                    PrivateStore(actor, person.id, keys), seed.private[person.id]
                )
                await actor.flush()
            finally:
                await actor.close()
    auth_actor = StoreActor(directory / "auth")
    household = StoreActor(directory / "household", read_only=True)
    try:
        await household.start()
        await auth_actor.start()
        await initialize_auth(auth_actor)
        auth = AuthStore(auth_actor, household)
        links = []
        people = await household.read(
            "MATCH (p:Person {has_agent: true}) RETURN p.id AS id ORDER BY p.id"
        )
        for person in people:
            code = await auth.create_invite(person["id"])
            links.append(f"http://localhost:5173/join?code={code}")
    finally:
        await auth_actor.close()
        await household.close()
    for link in links:
        print(link)
    return links


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "target",
        choices=(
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
        ),
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--embedder", choices=("mock", "local"), default="mock")
    parser.add_argument("options", nargs="*", metavar="KEY=VALUE")
    args = parser.parse_args()
    options = {}
    for option in args.options:
        key, separator, value = option.partition("=")
        if not separator or key not in ("Q", "RUN_ID", "DIR", "OUT", "PERSON"):
            parser.error(f"unknown option: {option}")
        options[key] = value
    target = args.target
    if target == "invite":
        person = options.get("PERSON")
        if not person:
            parser.error("invite requires PERSON=<id>")
        try:
            asyncio.run(
                invite(person, Path(options.get("DIR", str(ROOT / "relate-data"))))
            )
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        return
    if target == "demo":
        directory = args.out or Path(options.get("DIR", str(ROOT / "relate-data")))
        try:
            asyncio.run(demo_links(directory))
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        env = os.environ.copy()
        env.update(
            {
                "LLM_PROVIDER": "mock",
                "EMBEDDINGS": "mock",
                "DATA_DIR": str(directory.resolve()),
            }
        )
        subprocess.run(
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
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
        subprocess.run(
            [str(PYTHON), "-m", "uvicorn", "app.main:app", "--port", "8000"],
            cwd=ROOT / "backend",
            check=True,
        )
    elif target == "smoke":
        run(str(PYTHON), "backend/scripts/relate_smoke_test.py")
    else:
        asyncio.run(reset(args.out or ROOT / "relate-data"))


if __name__ == "__main__":
    main()
