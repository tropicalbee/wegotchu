"""Embedding provider contracts and indexed household vectors."""

import asyncio
import math
import os

import pytest
from backend.app.config import Settings
from backend.app.embed.embedder import CACHE_DIR, DIMS, HashEmbedder, LocalEmbedder, get_embedder


def cosine(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def test_hash_embeddings():
    embedder = HashEmbedder()
    values = embedder.embed(["Weekly sync", "weekly sync meeting", "School", ""])
    assert DIMS == 384
    assert embedder.embed([]) == []
    assert values == embedder.embed(["Weekly sync", "weekly sync meeting", "School", ""])
    assert all(len(v) == 384 and math.isclose(cosine(v, v), 1, abs_tol=1e-6) for v in values)
    assert cosine(values[0], values[1]) > cosine(values[0], values[2])


def test_provider_selection():
    assert isinstance(get_embedder(Settings(embeddings="mock")), HashEmbedder)
    assert isinstance(get_embedder(Settings(embeddings="local")), LocalEmbedder)
    with pytest.raises(ValueError, match="bogus"):
        get_embedder(Settings.model_construct(embeddings="bogus"))


def test_household_vectors_and_index(household_store):
    async def exercise():
        actor = await household_store()
        try:
            rows = await actor.read(
                "MATCH (c:Commitment) RETURN count(c) AS total, count(c.emb) AS embedded"
            )
            assert rows[0]["total"] > 0 and rows[0]["total"] == rows[0]["embedded"]
            hits = await actor.read(
                "MATCH (c:Commitment) SEARCH c IN (VECTOR INDEX commitment_title FOR $q LIMIT 5) "
                "SCORE AS score RETURN c.title AS title, score",
                {"q": HashEmbedder().embed(["Weekly sync"])[0]},
            )
            assert any(hit["title"] == "Weekly sync" for hit in hits)
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_local_embedding_similarity():
    if os.environ.get("EMBEDDINGS") != "local" or not CACHE_DIR.exists():
        pytest.skip("EMBEDDINGS=local not set or fastembed cache .cache/fastembed missing")
    vectors = LocalEmbedder().embed(["meeting", "Weekly sync", "Gym"])
    assert all(len(vector) == 384 for vector in vectors)
    assert all(math.isclose(cosine(v, v), 1, abs_tol=1e-6) for v in vectors)
    assert cosine(vectors[0], vectors[1]) > cosine(vectors[0], vectors[2])
