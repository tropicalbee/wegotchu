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
    from backend.app.graph.private import build_private
    from backend.app.ingest.seed import load_seed

    seed_dir = ROOT / "seed"
    seed = load_seed(seed_dir)
    targets = [(out / "household", None)] + [
        (out / "private" / person.id, person.id)
        for person in seed.household.people
        if person.has_agent
    ]
    for path, _ in targets:
        if path.exists():
            raise FileExistsError(f"store already exists: {path}")
    os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
    for path, person_id in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        actor = StoreActor(path)
        try:
            await actor.start()
            if person_id is None:
                await build_household(actor, seed, seed_dir, get_embedder(Settings()))
            else:
                await build_private(actor, seed.private[person_id])
            await actor.flush()
        finally:
            await actor.close()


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
        ),
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--embedder", choices=("mock", "local"), default="mock")
    parser.add_argument("options", nargs="*", metavar="KEY=VALUE")
    args = parser.parse_args()
    options = {}
    for option in args.options:
        key, separator, value = option.partition("=")
        if not separator or key not in ("Q", "RUN_ID", "DIR", "OUT"):
            parser.error(f"unknown option: {option}")
        options[key] = value
    target = args.target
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
