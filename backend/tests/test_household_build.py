"""Build the real seed graph and inspect its privacy boundaries."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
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
            counts = await build_household(
                actor, load_seed(SEED), SEED, HashEmbedder(), keys=KeyRing(tmp_path / "keys")
            )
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
            await build_household(
                actor, seed, SEED, HashEmbedder(), keys=KeyRing(tmp_path / "keys")
            )
            await actor.flush()
        finally:
            await actor.close()
        for person_id, private in seed.private.items():
            actor = StoreActor(tmp_path / "private" / person_id)
            keys = KeyRing(tmp_path / "keys")
            keys.ensure_key(person_id)
            try:
                await actor.start()
                await build_private(PrivateStore(actor, person_id, keys), private)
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


def test_demo_links_reseals_seed_busy_title_without_deleting_records(tmp_path, capsys):
    from backend.app.ingest.ics import export_calendar
    from icalendar import Calendar
    from tasks import demo_links

    async def scenario():
        seed = load_seed(SEED)
        original = tmp_path / "original"
        keys = KeyRing(original / "keys")
        household = StoreActor(original / "household")
        try:
            await household.start()
            await build_household(household, seed, SEED, HashEmbedder(), keys=keys)
        finally:
            await household.close()
        for person_id, private_seed in seed.private.items():
            keys.ensure_key(person_id)
            actor = StoreActor(original / "private" / person_id)
            try:
                await actor.start()
                store = PrivateStore(actor, person_id, keys)
                await build_private(store, private_seed)
                await store.write("CREATE (:Untouched {id: 'preserve-me', value: 'unchanged'})")
            finally:
                await actor.close()
        # A clone contains graph stores but no original machine's keys.
        clone = tmp_path / "clone"
        shutil.copytree(original / "household", clone / "household")
        shutil.copytree(original / "private", clone / "private")
        links = await demo_links(clone)
        assert len(links) == 4
        # The frontend's join route reads the code from the hash (App.tsx, Join.tsx).
        assert [link.split(": ", 1)[0] for link in links] == ["Sarah", "William", "Ellie", "Emma"]
        assert all(
            link.split(": ", 1)[1].startswith("http://localhost:5173/app/join#code=wgi_")
            for link in links
        )
        assert capsys.readouterr().out.splitlines() == links
        restored_keys = KeyRing(clone / "keys")
        assert (clone / "keys/emma.key").read_bytes() != (original / "keys/emma.key").read_bytes()
        household = StoreActor(clone / "household")
        try:
            await household.start()
            data = await export_calendar(household, "emma", viewer_id="emma", keys=restored_keys)
            event = next(
                event
                for event in Calendar.from_ical(data).walk("VEVENT")
                if str(event["UID"]) == "emma-busy@wegotchu"
            )
            assert str(event["SUMMARY"]) == "Therapy"
            foreign = await export_calendar(
                household, "emma", viewer_id="sarah", keys=restored_keys
            )
            assert b"Therapy" not in foreign
        finally:
            await household.close()
        for person_id, private_seed in seed.private.items():
            actor = StoreActor(clone / "private" / person_id)
            try:
                await actor.start()
                store = PrivateStore(actor, person_id, restored_keys)
                assert await store.read("MATCH (n:Untouched) RETURN n.value AS value") == [
                    {"value": "unchanged"}
                ]
                preferences = await store.read(
                    "MATCH (n:Preference) RETURN n.id AS id, n.text AS text"
                )
                assert {row["id"]: row["text"] for row in preferences} == {
                    preference.id: preference.text for preference in private_seed.preferences
                }
                constraints = await store.read(
                    "MATCH (c:Constraint) RETURN c.commitment_uid AS uid, "
                    "c.private_text AS text, c.alternatives_json AS alternatives"
                )
                assert {
                    row["uid"]: (row["text"], json.loads(row["alternatives"]))
                    for row in constraints
                } == {
                    constraint.commitment_uid: (
                        constraint.private_text,
                        [
                            alternative.model_dump(mode="json")
                            for alternative in constraint.alternatives
                        ],
                    )
                    for constraint in private_seed.constraints
                }
                limits = await store.read("MATCH (n:Limit) RETURN n.id AS id, n.text AS text")
                assert {row["id"]: row["text"] for row in limits} == {
                    limit.id: limit.text for limit in private_seed.limits
                }
            finally:
                await actor.close()

    asyncio.run(scenario())


def test_demo_links_refuses_missing_keys_for_non_seed_household(tmp_path):
    from tasks import demo_links

    async def scenario():
        original = tmp_path / "original"
        keys = KeyRing(original / "keys")
        household = StoreActor(original / "household")
        try:
            await household.start()
            await build_household(household, load_seed(SEED), SEED, HashEmbedder(), keys=keys)
            await household.write("MATCH (p:Person {id: 'sarah'}) SET p.name='Different person'")
        finally:
            await household.close()
        clone = tmp_path / "clone"
        shutil.copytree(original / "household", clone / "household")
        # Existing private-store directory is enough to request key recovery;
        # rejection must happen before it is opened or new credentials are written.
        private_path = clone / "private/sarah"
        private_path.mkdir(parents=True)
        marker = private_path / "untouched.txt"
        marker.write_bytes(b"existing private data")
        graph = clone / "household/graph.json"
        before = graph.read_bytes()
        original_key = (original / "keys/emma.key").read_bytes()
        with pytest.raises(ValueError, match="fictional seed household"):
            await demo_links(clone)
        assert graph.read_bytes() == before
        assert marker.read_bytes() == b"existing private data"
        assert not (clone / "keys").exists()
        assert not (clone / "auth").exists()
        assert (original / "keys/emma.key").read_bytes() == original_key

    asyncio.run(scenario())
