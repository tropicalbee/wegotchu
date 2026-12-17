"""Secret lifecycle guards tested through Git, stores and HTTP."""

import asyncio
import subprocess
from pathlib import Path

import pytest
from backend.app.api.deps import RunRecord
from backend.app.graph.actor import StoreActor
from backend.app.graph.private import PrivateStore
from backend.app.graph.vault import KeyRing, MissingKeyError
from backend.app.ingest.seed import load_seed
from backend.app.main import create_app
from backend.tests.test_api import make_settings, running
from backend.tests.test_person_agent import ScriptedLLM, make_agent, request

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("path", "ignored"),
    [
        (path, True)
        for path in (
            "relate-data/keys/x.key",
            "relate-data-new/keys/sarah.key",
            "relate-data-new/household/graph.json",
            "relate-data-old/keys/ellie.key",
            "elsewhere/keys/x.key",
            "anywhere/x.key",
            "relate-data/auth/graph.json",
            "relate-data-new/auth/graph.json",
        )
    ]
    + [
        (path, False)
        for path in (
            "relate-data/household/graph.json",
            "relate-data/household/manifest.json",
            "relate-data/private/ellie/graph.json",
            "relate-data/private/ellie/wal/00000002.log",
            "seed/household.yaml",
            "backend/app/auth/tokens.py",
            "backend/app/auth/new_module.py",
        )
    ],
)
def test_ignore_secret_paths_without_hiding_graphs(path, ignored):
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", path],
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == (0 if ignored else 1)


def test_no_tracked_secret_paths():
    result = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    for name in result.stdout.splitlines():
        assert not name.endswith(".key")
        assert "keys" not in Path(name).parts
        assert "auth" not in Path(name).parts or name.startswith("backend/app/auth/")


def test_sealing_requires_explicit_key_creation(tmp_path):
    keys = KeyRing(tmp_path / "keys")
    with pytest.raises(MissingKeyError):
        keys.seal("ellie", "secret")
    assert not keys.key_dir.exists()
    assert keys.ensure_key("ellie") is True
    before = (keys.key_dir / "ellie.key").read_bytes()
    assert keys.ensure_key("ellie") is False
    assert (keys.key_dir / "ellie.key").read_bytes() == before
    assert keys.unseal("ellie", keys.seal("ellie", "secret")) == "secret"
    with pytest.raises(ValueError):
        keys.ensure_key("../x")


def test_missing_key_startup_message_preserves_data(tmp_path):
    async def scenario():
        async with running(tmp_path):
            pass
        data = tmp_path / "data"
        key = data / "keys" / "ellie.key"
        # Keep the key intact while simulating a missing configured key directory.
        key_dir = tmp_path / "absent-keys"
        before = {p.relative_to(data): p.read_bytes() for p in data.rglob("*") if p.is_file()}
        other_key = (data / "keys" / "sarah.key").read_text().strip()
        app = create_app(make_settings(tmp_path, keys_dir=key_dir))
        with pytest.raises(RuntimeError) as info:
            async with app.router.lifespan_context(app):
                pass
        message = str(info.value)
        assert "python tasks.py demo" in message
        assert "tasks.py reset" not in message
        assert ".key" in message and str(key_dir) in message
        assert other_key not in message
        assert {
            p.relative_to(data): p.read_bytes() for p in data.rglob("*") if p.is_file()
        } == before
        assert key.exists() and not key_dir.exists()
        async with running(tmp_path):
            pass

    asyncio.run(scenario())


@pytest.mark.parametrize("empty", [False, True])
def test_reset_revokes_google_and_reports_retained(tmp_path, caplog, empty):
    async def scenario():
        async with running(tmp_path, allow_reset=True) as (app, client):
            state = app.state.wegotchu
            await state.auth.save_google_link("ellie", "wgs1:sealed", "primary")
            people = [p.id for p in load_seed(ROOT / "seed").household.people if p.has_agent]
            expected = (
                sorted([f"private/{p}" for p in people] + [f"keys/{p}.key" for p in people])
                if empty
                else []
            )
            key_texts = [
                (tmp_path / "data" / "keys" / f"{p}.key").read_text().strip() for p in people
            ]
            response = await client.post("/household/reset", params={"empty": int(empty)})
            assert response.status_code == 200
            assert await state.auth.google_link("ellie") is None
            rows = await state.auth_actor.read(
                "MATCH (g:GoogleLink {person_id:'ellie'}) RETURN g.removed_at AS removed, g.refresh_token_sealed AS token"
            )
            assert len(rows) == 1 and rows[0]["removed"] is not None and rows[0]["token"] is None
            assert response.json()["retained"] == expected
            assert all((tmp_path / "data" / path).exists() for path in expected)
            assert "remove these by hand if that family is gone" in caplog.text
            assert all(key not in response.text + caplog.text for key in key_texts)
            if not empty:
                assert (await client.get("/me")).status_code == 200

    asyncio.run(scenario())


@pytest.mark.parametrize("blocked", ["disabled", "running"])
def test_refused_reset_preserves_google_link(tmp_path, blocked):
    async def scenario():
        async with running(tmp_path, allow_reset=blocked == "running") as (app, client):
            state = app.state.wegotchu
            await state.auth.save_google_link("ellie", "wgs1:sealed", "primary")
            before = await state.auth_actor.read("MATCH (g:GoogleLink) RETURN g")
            if blocked == "running":
                state.runs["pending"] = RunRecord("pending")
            response = await client.post("/household/reset")
            assert response.status_code == (409 if blocked == "running" else 403)
            assert "retained" not in response.json()
            assert await state.auth_actor.read("MATCH (g:GoogleLink) RETURN g") == before

    asyncio.run(scenario())


def test_corrupt_private_values_are_isolated(household_store, seed_dir, tmp_path, caplog):
    async def scenario():
        keys = KeyRing(tmp_path / "keys")
        keys.ensure_key("ellie")
        keys.ensure_key("other")
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, store, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            actor = store._actor
            foreign = keys.seal("other", "foreign secret")
            token = keys.seal("ellie", "damaged secret")
            middle = len(token) // 2
            broken = token[:middle] + ("A" if token[middle] != "A" else "B") + token[middle + 1 :]
            await actor.write("MATCH (c:Constraint) SET c.private_text=$bad", {"bad": foreign})
            await actor.write(
                "CREATE (:Constraint {id:'damaged', commitment_uid:'damaged', flexibility:'fixed', private_text:$bad, alternatives_json:$alternatives})",
                {"bad": broken, "alternatives": keys.seal("ellie", "[]")},
            )
            query = "MATCH (c:Constraint) RETURN c.id AS id, c.private_text AS text, c.flexibility AS flexibility, c.alternatives_json AS alternatives ORDER BY c.id"
            before = await actor.read(query)
            with caplog.at_level("WARNING", logger="backend.app.graph.private"):
                rows = await store.read(query)
            assert len(rows) == 2 and all(row["text"] is None for row in rows)
            assert all(row["alternatives"].startswith("[") for row in rows)
            assert {row["flexibility"] for row in rows} == {"fixed", "movable"}
            assert store.unreadable == 2
            warnings = [r for r in caplog.records if r.name == "backend.app.graph.private"]
            assert len(warnings) == 2 and all("ellie" in r.message for r in warnings)
            assert all(value not in caplog.text for value in (foreign, broken, str(keys.key_dir)))
            reply = await agent.handle(request())
            evidence = reply.model_dump_json() + str(llm.calls)
            assert all(
                value not in evidence
                for value in (foreign, broken, (keys.key_dir / "other.key").read_text().strip())
            )
            assert await actor.read(query) == before
            stranger = PrivateStore(actor, "ellie", KeyRing(tmp_path / "missing"))
            with pytest.raises(MissingKeyError):
                await stranger.read(query)
        finally:
            await store.close()
            await household.close()

    asyncio.run(scenario())


def test_runtime_missing_key_does_not_regenerate(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            # Swap only this runtime dependency, without deleting or moving a key.
            keys = KeyRing(tmp_path / "missing-runtime-keys")
            state.sources.keys = keys
            state.sources.fetch = fetched
            before = await state.auth_actor.read("MATCH (c:CalendarLink) RETURN c")
            with pytest.raises(MissingKeyError):
                await client.put(
                    "/me/calendar-link", json={"url": "https://calendar.example/a.ics"}
                )
            assert not keys.key_dir.exists()
            assert await state.auth_actor.read("MATCH (c:CalendarLink) RETURN c") == before

    async def fetched(url):
        return b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\nEND:VCALENDAR\r\n"

    asyncio.run(scenario())


def test_build_household_creates_exactly_the_owner_keys_it_seals(tmp_path, seed_dir):
    from backend.app.embed.embedder import HashEmbedder
    from backend.app.graph.household import build_household

    async def scenario():
        keys = KeyRing(tmp_path / "keys")
        actor = StoreActor(tmp_path / "household")
        try:
            await actor.start()
            await build_household(actor, load_seed(seed_dir), seed_dir, HashEmbedder(), keys=keys)
            rows = await actor.read(
                "MATCH (c:Commitment) WHERE c.title_sealed IS NOT NULL "
                "RETURN c.owner_id AS owner, c.title_sealed AS sealed"
            )
        finally:
            await actor.close()
        owners = {row["owner"] for row in rows}
        assert owners, "the seed must hold at least one busy-only title"
        assert {p.stem for p in keys.key_dir.glob("*.key")} == owners
        assert all(keys.unseal(row["owner"], row["sealed"]) for row in rows)

    asyncio.run(scenario())
