"""Disruption retrieval with a fake parser and a real household graph."""

import asyncio
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from backend.app.agents.disruption import CommitmentChange, NoMatch, match_disruption
from backend.app.embed.embedder import CACHE_DIR, HashEmbedder, LocalEmbedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.household import build_household
from backend.app.ingest.seed import load_seed

DAY = date(2026, 12, 15)
IST = timezone(timedelta(hours=5, minutes=30))


class FakeLLM:
    async def complete_json(self, *, purpose, system, user, schema, agent):
        assert purpose == "parse_disruption" and agent == "disruption"
        assert schema is CommitmentChange and "Start:" in user and "Location:" in user
        return {"kind": "extend", "new_end": "18:30"}


def test_named_match_and_change(household_store):
    async def exercise():
        actor = await household_store()
        try:
            result = await match_disruption(
                actor, HashEmbedder(), FakeLLM(), "Sarah's weekly sync runs till 18:30", day=DAY
            )
            assert result.title == "Weekly sync" and result.owner_id == "sarah"
            assert result.score > 0
            assert result.change.new_end == datetime(2026, 12, 15, 18, 30, tzinfo=IST)
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_owner_filter_and_unnamed(household_store):
    async def exercise():
        actor = await household_store()
        try:
            unnamed = await match_disruption(
                actor, HashEmbedder(), FakeLLM(), "weekly sync runs late", day=DAY
            )
            assert unnamed.title == "Weekly sync"
            named = await match_disruption(
                actor, HashEmbedder(), FakeLLM(), "Priya's weekly sync is cancelled", day=DAY
            )
            assert named.owner_id == "priya"
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_no_match_for_other_day(household_store):
    async def exercise():
        actor = await household_store()
        try:
            with pytest.raises(NoMatch):
                await match_disruption(
                    actor, HashEmbedder(), FakeLLM(), "Sarah's weekly sync", day=date(2027, 1, 1)
                )
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_change_rejects_naive_datetime():
    with pytest.raises(ValueError):
        CommitmentChange(kind="extend", new_end=datetime(2026, 12, 15, 18, 30))
    with pytest.raises(ValueError):
        CommitmentChange.model_validate({"kind": "cancel", "unexpected": 1})


def test_original_phrase_with_local_model(tmp_path, seed_dir):
    if os.environ.get("EMBEDDINGS") != "local" or not CACHE_DIR.exists():
        pytest.skip("EMBEDDINGS=local not set or fastembed cache .cache/fastembed missing")

    async def exercise():
        actor = StoreActor(tmp_path / "local")
        embedder = LocalEmbedder()
        try:
            await actor.start()
            await build_household(actor, load_seed(seed_dir), seed_dir, embedder)
            result = await match_disruption(
                actor, embedder, FakeLLM(), "Sarah's meeting is running till 18:30", day=DAY
            )
            assert result.title == "Weekly sync" and result.owner_id == "sarah"
            assert result.change.new_end == datetime(2026, 12, 15, 18, 30, tzinfo=IST)
        finally:
            await actor.close()

    asyncio.run(exercise())
