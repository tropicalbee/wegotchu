"""One zip of the whole data folder, and back again into an empty folder."""

import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from ..graph.actor import StoreActor

RUNNING = "Stop wegotchu first, then run this again."


class BackupError(RuntimeError):
    pass


def _stores(data_dir: Path) -> list[Path]:
    private = data_dir / "private"
    people = sorted(p for p in private.iterdir() if p.is_dir()) if private.is_dir() else []
    return [p for p in (data_dir / "household", data_dir / "auth", *people) if p.is_dir()]


async def _open(path: Path, **options) -> StoreActor:
    actor = StoreActor(path, **options)
    try:
        await actor.start()
    except BaseException:
        await actor.close()
        raise
    return actor


async def backup(data_dir: Path, keys_dir: Path, imports_dir: Path, out: Path | None) -> Path:
    """Refuse while a server holds the stores, checkpoint each one, then zip the folder."""
    data_dir = data_dir.resolve()
    if not (data_dir / "household").is_dir():
        raise BackupError(f"No family data in {data_dir}.")
    out = out or Path("backups") / f"wegotchu-{datetime.now():%Y%m%d-%H%M%S}.zip"
    if out.exists():
        raise BackupError(f"{out} already exists; nothing was written.")
    actors = []
    try:
        for path in _stores(data_dir):
            try:
                actors.append(await _open(path))
            except Exception as err:
                if "lock" in str(err).lower():
                    raise BackupError(RUNNING) from None
                raise
            await actors[-1].flush()
    finally:
        for actor in actors:
            await actor.close()
    # shortcut: the stores are closed while zipping, because Windows cannot read a held lock file
    # and Relate needs its contents; hold a lock of our own if a backup ever has to be unattended.
    files = {}
    # Keys and uploads may be configured outside the data folder.
    for folder, prefix in ((data_dir, ""), (keys_dir, "keys/"), (imports_dir, "imports/")):
        folder = folder.resolve()
        if prefix and folder.is_relative_to(data_dir):
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                files[prefix + path.relative_to(folder).as_posix()] = path
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, path in files.items():
            archive.write(path, name)
    return out


def _safe_name(name: str) -> bool:
    windows = PureWindowsPath(name)
    return not (
        windows.drive or windows.root or ".." in windows.parts or PurePosixPath(name).is_absolute()
    )


async def restore(source: Path, target: Path) -> None:
    """Unpack into a new or empty folder, then open every store once to prove it reads."""
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(f"{target} is not empty; restore into a new folder.")
    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if not all(_safe_name(name) for name in names):
            raise BackupError("This zip has file names that leave the folder; nothing was written.")
        if not any(name.startswith("household/") for name in names):
            raise BackupError("This is not a wegotchu backup; nothing was written.")
        target.mkdir(parents=True, exist_ok=True)
        archive.extractall(target)
    for path in _stores(target):
        actor = await _open(path, read_only=True)
        try:
            await actor.read("MATCH (n) RETURN count(n) AS n")
        finally:
            await actor.close()
