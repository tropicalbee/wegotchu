"""Private fields are sealed at rest and only unsealed through a PrivateStore."""

import asyncio

import pytest
from backend.app.agents.graph_builder import Proposal, confirm
from backend.app.graph.actor import StoreActor
from backend.app.graph.private import PrivateStore, build_private
from backend.app.graph.vault import KeyRing, MissingKeyError, SealError
from backend.app.ingest.seed import load_seed
from backend.app.main import create_app
from backend.app.planning.apply import apply_plan
from backend.tests.test_api import make_settings, running
from backend.tests.test_apply import approve_all
from backend.tests.test_e2e import approve_all as approve_all_api
from backend.tests.test_e2e import run_to_done


def store_bytes(directory):
    """Every readable data file; the engine's own lock files stay unreadable while open."""
    return b"".join(
        p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file() and not p.name.startswith(".relate")
    )


def seed_secrets(seed):
    out = []
    for data in seed.private.values():
        out += [c.private_text for c in data.constraints]
        out += [p.text for p in data.preferences]
        out += [x.text for x in data.limits]
    return out


def test_round_trip_and_fresh_nonce(tmp_path):
    keys = KeyRing(tmp_path / "keys")
    keys.ensure_key("ellie")
    a, b = keys.seal("ellie", "clinic offered 16:30"), keys.seal("ellie", "clinic offered 16:30")
    assert a.startswith("wgs1:") and a != b
    assert keys.unseal("ellie", a) == keys.unseal("ellie", b) == "clinic offered 16:30"


def test_isolation_between_people(tmp_path):
    keys = KeyRing(tmp_path / "keys")
    keys.ensure_key("ellie")
    keys.ensure_key("emma")
    token = keys.seal("ellie", "secret")
    keys.seal("emma", "other")
    with pytest.raises(SealError):
        keys.unseal("emma", token)


def test_tamper_and_unprefixed_values_are_rejected(tmp_path):
    keys = KeyRing(tmp_path / "keys")
    keys.ensure_key("ellie")
    token = keys.seal("ellie", "secret")
    mid = len(token) // 2
    flipped = token[:mid] + ("A" if token[mid] != "A" else "B") + token[mid + 1 :]
    with pytest.raises(SealError):
        keys.unseal("ellie", flipped)
    with pytest.raises(SealError):
        keys.unseal("ellie", token.removeprefix("wgs1:"))
    with pytest.raises(SealError) as info:
        keys.unseal("ellie", "wgs1:garbage")
    assert "secret" not in str(info.value)


def test_missing_key_and_bad_person_ids(tmp_path):
    keys = KeyRing(tmp_path / "keys")
    with pytest.raises(MissingKeyError):
        keys.unseal("ellie", "wgs1:abc")
    assert not keys.has_key("ellie")
    for bad in ("../x", "a/b", "", "a" * 65):
        with pytest.raises(ValueError):
            keys.seal(bad, "x")
        with pytest.raises(ValueError):
            keys.has_key(bad)
    assert not (tmp_path / "keys").exists() or not list((tmp_path / "keys").iterdir())
    assert not (tmp_path / "x.key").exists()


async def build_all(tmp_path, seed):
    keys = KeyRing(tmp_path / "keys")
    for person_id, data in seed.private.items():
        keys.ensure_key(person_id)
        actor = StoreActor(tmp_path / "private" / person_id)
        try:
            await actor.start()
            await build_private(PrivateStore(actor, person_id, keys), data)
            await actor.flush()
        finally:
            await actor.close()


def test_seed_text_absent_from_store_files(tmp_path, seed_dir):
    seed = load_seed(seed_dir)
    asyncio.run(build_all(tmp_path, seed))
    secrets = seed_secrets(seed)
    assert secrets and any("16:30" in s for s in secrets)
    for person_id in seed.private:
        raw = store_bytes(tmp_path / "private" / person_id)
        for text in secrets:
            assert text.encode("utf-8") not in raw
        assert b"wgs1:" in (tmp_path / "private" / person_id / "graph.json").read_bytes()


def test_builder_reason_is_sealed(household_store, private_store, tmp_path):
    async def scenario():
        household = await household_store()
        store = private_store("sarah")
        try:
            await store.start()
            own = await household.read("MATCH (c:Commitment {owner_id:'sarah'}) RETURN c.id AS id")
            reason = "zebra marmalade reason text"
            proposal = Proposal(
                kind="flexibility",
                from_id=own[0]["id"],
                props={"flexibility": "movable"},
                confidence=0.6,
                reason=reason,
            )
            await confirm(household, store, [proposal], "sarah")
            await store.flush()
            assert reason.encode() not in store_bytes(tmp_path / "private" / "sarah")
            rows = await store.read("MATCH (c:Constraint) RETURN c.private_text AS t")
            assert rows == [{"t": reason}]
        finally:
            await store.close()
            await household.close()

    asyncio.run(scenario())


def test_memory_sealed_at_rest_and_plain_through_store(seed_demo, tmp_path):
    async def scenario():
        async with seed_demo() as demo:
            await approve_all(demo)
            await apply_plan(demo.household, demo.plan_id, private=demo.private)
            rows = await demo.private["ellie"].read("MATCH (m:Memory) RETURN m.text AS text")
            assert len(rows) == 1 and "16:30" in rows[0]["text"]
            await demo.private["ellie"].flush()
            raw = store_bytes(tmp_path / "private" / "ellie")
            assert rows[0]["text"].encode() not in raw
            assert b"wgs1:" in raw

    asyncio.run(scenario())


def test_read_seam_unseals_but_bare_actor_shows_ciphertext(tmp_path, seed_dir):
    seed = load_seed(seed_dir)
    expected = next(
        c.private_text for c in seed.private["ellie"].constraints if "16:30" in c.private_text
    )

    async def scenario():
        keys = KeyRing(tmp_path / "keys")
        keys.ensure_key("ellie")
        actor = StoreActor(tmp_path / "ellie")
        try:
            await actor.start()
            store = PrivateStore(actor, "ellie", keys)
            await build_private(store, seed.private["ellie"])
            query = "MATCH (c:Constraint) RETURN c.private_text AS t"
            plain = [r["t"] for r in await store.read(query)]
            raw = [r["t"] for r in await actor.read(query)]
            assert expected in plain
            assert all(t.startswith("wgs1:") for t in raw) and expected not in raw
            stranger = PrivateStore(actor, "ellie", KeyRing(tmp_path / "other"))
            with pytest.raises(MissingKeyError):
                await stranger.read(query)
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_startup_without_key_names_person_and_fix(tmp_path):
    async def scenario():
        async with running(tmp_path):
            pass
        key = tmp_path / "data" / "keys" / "ellie.key"
        key.rename(key.with_suffix(".moved"))
        app = create_app(make_settings(tmp_path))
        with pytest.raises(RuntimeError) as info:
            async with app.router.lifespan_context(app):
                pass
        assert "ellie" in str(info.value) and "python tasks.py demo" in str(info.value)

    asyncio.run(scenario())


def test_keys_and_private_text_stay_out_of_api_and_household(tmp_path, seed_dir):
    secrets = seed_secrets(load_seed(seed_dir))

    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            await approve_all_api(app, client, run_id)
            response = await client.post("/query", json={"cypher": "MATCH (n) RETURN n LIMIT 50"})
            body = response.text
            await app.state.wegotchu.household.flush()
            graph = (tmp_path / "data" / "household" / "graph.json").read_text("utf-8")
            key_texts = [
                p.read_text("ascii").strip() for p in (tmp_path / "data" / "keys").glob("*.key")
            ]
            assert key_texts
            for text in secrets:
                assert text not in body and text not in graph
            for key in key_texts:
                assert key not in body and key not in graph

    asyncio.run(scenario())
