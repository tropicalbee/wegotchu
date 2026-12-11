"""Remove embeddings and sealed titles from arbitrary household read results."""

from collections.abc import Mapping
from numbers import Real

from .vault import PREFIX

HIDDEN = "<vector hidden>"


def strip_vectors(rows: list[dict]) -> tuple[list[dict], bool]:
    hidden = False

    def walk(value, key=None):
        nonlocal hidden
        vector_type = (
            type(value).__module__ == "relate._native" and type(value).__name__ == "Vector"
        )
        numeric = (
            isinstance(value, (list, tuple))
            and len(value) >= 32
            and all(isinstance(n, Real) and not isinstance(n, bool) for n in value)
        )
        if (
            key == "title_sealed"
            or vector_type
            or numeric
            or isinstance(value, str)
            and value.startswith(PREFIX)
        ):
            if value is not None:
                hidden = True
                return HIDDEN
            return None
        if isinstance(value, Mapping):
            return {k: walk(v, k) for k, v in value.items()}
        # Relate Node/Relationship values expose their property map through items().
        if hasattr(value, "items") and callable(value.items):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(item) for item in value]
        return value

    return [walk(row) for row in rows], hidden
