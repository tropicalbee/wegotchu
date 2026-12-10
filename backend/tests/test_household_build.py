"""Build the real seed graph and inspect its privacy boundaries."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from backend.app.embed.embedder import HashEmbedder
from backend.app.graph.actor import StoreActor
from backend.app.graph.household import build_household
from backend.app.graph.private import PrivateStore, build_private
from backend.app.graph.vault import KeyRing
from backend.app.ingest.seed import load_seed

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "seed"


def test_household_graph_edges_and_ledger(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "household")
        try:
            await actor.start()
            counts = await build_household(actor, load_seed(SEED), SEED, HashEmbedder())
            assert counts["Person"] == 5 and counts["Location"] == 5
            assert counts["TRAVEL"] == 12
            seqs = await actor.read(
                "MATCH (p:Person) RETURN p.id AS id, p.seq AS seq ORDER BY p.seq"
            )
            assert [row["id"] for row in seqs] == [p.id for p in load_seed(SEED).household.people]
            assert [row["seq"] for row in seqs] == list(range(5))
            pickup = await actor.read(
                "MATCH (c:Commitment)-[:FOR]->(p:Person), "
                "(c)-[r:REQUIRES]->(d:Person) WHERE c.uid = $uid "
                "RETURN p.id AS person, d.id AS driver, r.capability AS capability",
                {"uid": "sophie-pickup@wegotchu"},
            )
            assert pickup == [{"person": "sophie", "driver": "sarah", "capability": "driver"}]
            dependency = await actor.read(
                "MATCH (a:Commitment)-[:DEPENDS_ON]->(b:Commitment) "
                "RETURN a.uid AS source, b.uid AS target"
            )
            assert dependency == [
                {"source": "ellie-appointment@wegotchu", "target": "ellie-ride@wegotchu"}
            ]
            covers = await actor.read(
                "MATCH (p:Person)-[c:COVERED_FOR]->() "
                "WHERE duration.inDays(c.date, date('2026-12-15')).days <= 28 "
                "RETURN p.id AS person, count(c) AS count ORDER BY person"
            )
            assert covers == [{"person": "emma", "count": 3}, {"person": "sarah", "count": 1}]
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_private_data_isolated_from_household(tmp_path):
    seed = load_seed(SEED)

    async def build():
        actor = StoreActor(tmp_path / "household")
        try:
            await actor.start()
            await build_household(actor, seed, SEED, HashEmbedder())
            await actor.flush()
        finally:
            await actor.close()
        for person_id, private in seed.private.items():
            actor = StoreActor(tmp_path / "private" / person_id)
            try:
                await actor.start()
                await build_private(
                    PrivateStore(actor, person_id, KeyRing(tmp_path / "keys")), private
                )
                await actor.flush()
            finally:
                await actor.close()

    asyncio.run(build())
    shared = (tmp_path / "household" / "graph.json").read_text(encoding="utf-8")
    assert "private_text" not in shared and "Constraint" not in shared and "16:30" not in shared
    for person_id in seed.private:
        content = (tmp_path / "private" / person_id / "graph.json").read_text(encoding="utf-8")
        assert f"{person_id}-pref-1" in content
        assert all(f"{other}-pref-1" not in content for other in seed.private if other != person_id)


def test_reset_refuses_existing_store_without_changes(tmp_path):
    destination = tmp_path / "data"
    command = [sys.executable, str(ROOT / "tasks.py"), "reset", "--out", str(destination)]
    first = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "EMBEDDINGS": "mock"},
    )
    assert first.returncode == 0, first.stderr
    assert {p.name for p in (destination / "private").iterdir()} == {
        "sarah",
        "william",
        "ellie",
        "emma",
    }
    before = {
        p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()
    }
    second = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "EMBEDDINGS": "mock"},
    )
    assert second.returncode != 0 and "store already exists" in second.stderr
    after = {
        p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()
    }
    assert before == after
    assert json.loads((destination / "household" / "graph.json").read_text(encoding="utf-8"))
