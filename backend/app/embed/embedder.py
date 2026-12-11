"""Deterministic offline and lazy local embedding providers."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..config import Settings

DIMS = 384
CACHE_DIR = Path(__file__).resolve().parents[3] / ".cache" / "fastembed"
MODEL = "BAAI/bge-small-en-v1.5"


class EmbedderUnavailable(RuntimeError):
    """The local embedding model could not be loaded or run."""


class Embedder(Protocol):
    dims: int

    @property
    def semantic(self) -> bool: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]


class HashEmbedder:
    """Offline bag-of-tokens baseline; not a semantic embedding model."""

    dims = DIMS

    @property
    def semantic(self) -> bool:
        return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        result = []
        for text in texts:
            vector = [0.0] * DIMS
            for token in re.findall(r"[^\W_]+", text.lower(), flags=re.UNICODE):
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                vector[int.from_bytes(digest, "big") % DIMS] += 1.0
            result.append(_normalize(vector))
        return result


class LocalEmbedder:
    dims = DIMS

    @property
    def semantic(self) -> bool:
        return True

    def __init__(self) -> None:
        self._model = None

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            if self._model is None:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(MODEL, cache_dir=str(CACHE_DIR))
            return [_normalize([float(value) for value in row]) for row in self._model.embed(texts)]
        except Exception as exc:
            raise EmbedderUnavailable(
                f"Local embedding model unavailable; cache: {CACHE_DIR}"
            ) from exc


def get_embedder(settings: Settings) -> Embedder:
    if settings.embeddings == "mock":
        return HashEmbedder()
    if settings.embeddings == "local":
        return LocalEmbedder()
    raise ValueError(f"unknown embeddings provider: {settings.embeddings!r}")
