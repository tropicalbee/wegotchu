"""Decide which folder holds a household. The only place that makes this choice."""

from dataclasses import dataclass
from pathlib import Path

from .config import Settings


class DataDirError(ValueError):
    pass


@dataclass(frozen=True)
class Storage:
    data_dir: Path
    imports_dir: Path
    demo: bool


def resolve_storage(settings: Settings, root: Path) -> Storage:
    """Reads only whether `relate-data-family/household` exists; creates and writes nothing."""
    root = root.resolve()
    demo_dir = root / "relate-data"
    family_dir = root / "relate-data-family"
    fields = settings.model_fields_set
    if "data_dir" in fields:
        data_dir = (root / settings.data_dir).resolve()
    elif settings.start_empty or (family_dir / "household").exists():
        # A family folder that exists is kept even if START_EMPTY goes back to false.
        data_dir = family_dir
    else:
        data_dir = demo_dir
    demo = data_dir == demo_dir
    if data_dir == root or demo_dir in data_dir.parents:
        raise DataDirError(
            f"DATA_DIR resolves to {data_dir}, which is the project folder or inside the committed "
            "relate-data folder. Pick a folder outside the project, or one named relate-data-<name>."
        )
    if demo and settings.start_empty:
        raise DataDirError(
            f"START_EMPTY=true would put a real family in the committed demo folder {data_dir}. "
            "Set DATA_DIR to another folder, or remove DATA_DIR to use relate-data-family."
        )
    if "imports_dir" in fields:
        imports_dir = (root / settings.imports_dir).resolve()
        if imports_dir == root:
            raise DataDirError(
                f"IMPORTS_DIR resolves to {imports_dir}, the project folder. "
                "Set it to a folder of its own or remove it."
            )
    else:
        imports_dir = root / "imports" if demo else data_dir / "imports"
    return Storage(data_dir, imports_dir, demo)
