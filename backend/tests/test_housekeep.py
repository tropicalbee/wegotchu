"""S89: removing a person, a second admin, backup, upgrades, push and page headers."""

import asyncio
import json
import os
import zipfile
from base64 import urlsafe_b64encode
from pathlib import Path

import http_ece
import httpx
import pytest
from backend.app import push as push_module
from backend.app.graph import migrate as migrate_module
from backend.app.graph.actor import StoreActor
from backend.app.graph.vault import SealError
from backend.app.notify import Notifier
from backend.app.spa import mount_spa
from backend.app.tools import backup
from backend.tests.test_api import running, use_member
from backend.tests.test_notify import approve_all, run_to_done
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI

SEED = Path(__file__).resolve().parents[2] / "seed"
ENDPOINT = "https://fcm.googleapis.com/fcm/send/device-1"


def b64(data):
    return urlsafe_b64encode(data).decode().rstrip("=")


def browser():
    """A subscribing browser: its private key, auth secret and subscription body."""
    key = ec.generate_private_key(ec.SECP256R1())
    secret = os.urandom(16)
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    body = {"endpoint": ENDPOINT, "keys": {"p256dh": b64(public), "auth": b64(secret)}}
    return key, secret, body


async def public_address(host, port, **_):
    return [(2, 1, 6, "", ("93.184.216.34", port))]


def test_removing_a_person(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            run_id, _ = await run_to_done(client)
            plan_id = (await client.get(f"/runs/{run_id}")).json()["plans"][0]["plan_id"]
            await use_member(app, client, "ellie")
            ellie_auth = client.headers["Authorization"]
            note = await client.post(
                "/me/notes", json={"kind": "preference", "text": "violet notebook"}
            )
            assert note.status_code == 201
            assert (await client.delete("/household/people/emma")).status_code == 403
            old_store = state.private["ellie"]
            sealed = old_store.seal("secret")
            imports = state.onboarding.imports_dir
            imports.mkdir(parents=True, exist_ok=True)
            theirs = imports / "ellie-20261215T100000.ics"
            other = imports / "ellie-2-20261215T100000.ics"
            theirs.write_text("x")
            other.write_text("x")

            await use_member(app, client, "sarah")
            assert (await client.delete("/household/people/sarah")).status_code == 409
            assert (await client.delete("/household/people/nobody")).status_code == 404
            async with state.notifier.subscribe("ellie") as events:
                removed = await client.delete("/household/people/ellie")
                assert removed.status_code == 204, removed.text
                async with asyncio.timeout(5):
                    assert [event async for event in events] == []

            read = state.household.read
            assert await read("MATCH (p:Person {id: 'ellie'}) RETURN p.id") == []
            assert await read("MATCH (p:FormerPerson {id: 'ellie'}) RETURN p.name AS n") == [
                {"n": "Ellie"}
            ]
            assert await read("MATCH (c:Commitment {owner_id: 'ellie'}) RETURN c.id") == []
            edges = "MATCH (:FormerPerson)-[r:ATTENDS|REQUIRES|FOR|CARES_FOR]-() RETURN r"
            assert await read(edges) == []
            card = (await client.get(f"/plans/{plan_id}/card")).json()
            assert card["outdated"] is True and card["can_approve"] is False
            assert "ellie" not in state.private
            with pytest.raises(SealError):
                state.onboarding.keys.unseal("ellie", sealed)
            assert not theirs.exists() and other.exists()
            gone = await client.get("/me", headers={"Authorization": ellie_auth})
            assert gone.status_code == 401
            added = await client.post("/household/people", json={"name": "Ellie"})
            assert added.json()["person"]["id"] == "ellie-2"

    asyncio.run(scenario())


def test_a_half_finished_removal_completes_on_the_next_start(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            key = state.onboarding.keys.key_dir / "emma.key"
            before = key.read_bytes()

            async def stopped(_person_id):
                raise OSError("power cut")

            with monkeypatch.context() as patch:
                patch.setattr(state.auth, "end_person", stopped)
                with pytest.raises(OSError):
                    await client.delete("/household/people/emma")
            assert key.read_bytes() == before
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            assert key.read_bytes() != before
            rows = await state.household.read(
                "MATCH (p:FormerPerson {id: 'emma'}) RETURN p.cleanup_pending AS pending"
            )
            assert rows == [{"pending": False}]

    asyncio.run(scenario())


def test_a_second_admin(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            path = "/household/people/"
            # The seed has two admins: one may step down, the last one may not.
            assert (await client.patch(path + "william", json={"admin": False})).status_code == 200
            alone = await client.patch(path + "sarah", json={"admin": False})
            assert alone.status_code == 409
            child = await client.patch(path + "sophie", json={"admin": True})
            assert child.status_code == 422
            await use_member(app, client, "william")
            assert (await client.patch(path + "william", json={"admin": True})).status_code == 403
            await use_member(app, client, "sarah")
            made = await client.patch(path + "emma", json={"admin": True})
            assert made.status_code == 200 and made.json()["admin"] is True
            checklist = (await client.get("/household/checklist")).json()["people"]
            assert {p["person_id"] for p in checklist if p["admin"]} == {"sarah", "emma"}
            assert (await client.patch(path + "sarah", json={"admin": False})).status_code == 200
            assert (await client.get("/household/admin")).status_code == 403

    asyncio.run(scenario())


def test_backup_and_restore(tmp_path):
    data = tmp_path / "data"
    out = tmp_path / "backups" / "one.zip"
    args = (data, data / "keys", tmp_path / "imports")

    async def scenario():
        async with running(tmp_path):
            with pytest.raises(backup.BackupError, match="Stop wegotchu first"):
                await backup.backup(*args, out)
            assert not out.exists()
        await backup.backup(*args, out)
        names = zipfile.ZipFile(out).namelist()
        assert {"keys/sarah.key", "household/manifest.json"} <= set(names)
        with pytest.raises(backup.BackupError, match="already exists"):
            await backup.backup(*args, out)
        with pytest.raises(backup.BackupError, match="not empty"):
            await backup.restore(out, data)
        await backup.restore(out, tmp_path / "restored")
        actor = StoreActor(tmp_path / "restored" / "household")
        try:
            rows = await actor.read("MATCH (p:Person) RETURN count(p) AS n")
            assert rows == [{"n": 5}]
        finally:
            await actor.close()

        for number, bad in enumerate(("../escaped.txt", "/escaped.txt", "C:/escaped.txt")):
            evil = tmp_path / f"evil{number}.zip"
            with zipfile.ZipFile(evil, "w") as archive:
                archive.writestr("household/graph.json", "{}")
                archive.writestr(bad, "x")
            target = tmp_path / f"evil-target{number}"
            with pytest.raises(backup.BackupError, match="leave the folder"):
                await backup.restore(evil, target)
            assert not target.exists() and not (tmp_path / "escaped.txt").exists()

    asyncio.run(scenario())


def test_upgrades_run_once_and_newer_data_is_refused(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path):
            pass
        fake = {2: [("MATCH (p:Person) SET p.upgraded = coalesce(p.upgraded, 0) + 1", {})]}
        monkeypatch.setattr(migrate_module, "MIGRATIONS", fake)
        upgraded = "MATCH (p:Person {id: 'sarah'}) RETURN p.upgraded AS n"
        for _ in range(2):
            async with running(tmp_path) as (app, _client):
                assert await app.state.wegotchu.household.read(upgraded) == [{"n": 1}]
        monkeypatch.setattr(migrate_module, "MIGRATIONS", {})
        with pytest.raises(migrate_module.NewerData, match="newer wegotchu"):
            async with running(tmp_path):
                pass

    asyncio.run(scenario())


def test_push_says_only_fixed_words_and_ends_with_the_sign_in(tmp_path):
    async def scenario():
        sent, status = [], [201]

        def service(request):
            sent.append(request)
            return httpx.Response(status[0])

        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            push = state.notifier.push
            push.transport, push.resolver = httpx.MockTransport(service), public_address
            key, secret, body = browser()
            for bad in (
                "http://fcm.googleapis.com/x",
                "https://evil.example/x",
                "https://fcm.googleapis.com.evil.example/x",
                "https://user@fcm.googleapis.com/x",
                "https://127.0.0.1/x",
            ):
                refused = await client.put("/me/push", json={**body, "endpoint": bad})
                assert refused.status_code == 422, bad
            assert (await client.put("/me/push", json=body)).status_code == 204
            status_body = (await client.get("/me/push")).json()
            assert status_body == {"public_key": push.public_key, "devices": 1}
            rows = await state.auth_actor.read("MATCH (a:PushAddress) RETURN a.sealed AS s")
            assert "device-1" not in json.dumps(rows)

            async def publish(kind):
                state.notifier.publish(
                    ["sarah"], {"kind": kind, "run_id": "r-private", "plan_id": "p-private"}
                )
                await asyncio.gather(*push.tasks)

            await publish("run_updated")
            assert sent == []
            for kind, words in push_module.WORDS.items():
                await publish(kind)
                request = sent[-1]
                assert request.url.host == "93.184.216.34"
                assert request.headers["host"] == "fcm.googleapis.com"
                assert request.headers["authorization"].startswith("vapid t=")
                plain = http_ece.decrypt(
                    request.content, private_key=key, auth_secret=secret, version="aes128gcm"
                )
                assert json.loads(plain) == {"body": words, "url": "/app"}

            count = len(sent)
            assert (await client.post("/auth/logout")).status_code == 204
            await publish("plan_applied")
            assert len(sent) == count

            await use_member(app, client, "sarah")
            assert (await client.put("/me/push", json=body)).status_code == 204
            status[0] = 410
            await publish("plan_applied")
            assert (await client.get("/me/push")).json()["devices"] == 0

    asyncio.run(scenario())


def test_sign_out_ends_open_streams(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            notifier = app.state.wegotchu.notifier
            for path in ("/household/people/sarah/revoke-tokens", "/auth/logout"):
                await use_member(app, client, "sarah")
                async with notifier.subscribe("sarah") as events:
                    assert (await client.post(path)).status_code in (200, 204)
                    async with asyncio.timeout(5):
                        assert [event async for event in events] == []

    asyncio.run(scenario())


def test_a_failing_push_never_fails_the_action():
    class Broken:
        def send(self, *_):
            raise RuntimeError("no network")

    notifier = Notifier()
    notifier.push = Broken()
    notifier.publish(["sarah"], {"kind": "plan_applied", "run_id": None, "plan_id": None})


def test_me_names_the_household_timezone(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            assert (await client.get("/me")).json()["timezone"] == "America/Los_Angeles"

    asyncio.run(scenario())


def test_page_policy_and_installable_files(tmp_path):
    (tmp_path / "icons").mkdir()
    for name in ("index.html", "sw.js", "manifest.webmanifest", "icons/a.png"):
        (tmp_path / name).write_text("x")
    app = FastAPI()
    mount_spa(app, tmp_path)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for path in ("/", "/app", "/app/settings"):
                policy = (await client.get(path)).headers["content-security-policy"]
                assert "default-src 'self'" in policy and "frame-src 'self'" in policy
                assert "img-src 'self' data: blob:" in policy and "script-src" not in policy
            worker = await client.get("/sw.js")
            assert worker.headers["cache-control"] == "no-cache"
            for path in ("/manifest.webmanifest", "/icons/a.png"):
                assert (await client.get(path)).text == "x"

    asyncio.run(scenario())


def test_removing_someone_who_covered_leaves_other_peoples_events(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            await approve_all(app, client, run_id)
            await use_member(app, client, "sarah")
            applied = await client.post(f"/plans/{plan['plan_id']}/apply", json={})
            assert applied.status_code == 200, applied.text
            read = state.household.read
            taken = await read(
                "MATCH (c:Commitment {owner_id: 'william'}) WHERE c.calendar_owner = 'sarah' "
                "RETURN c.id AS id"
            )
            assert taken, "the plan hands one of Sarah's events to William"
            pickup = {"id": taken[0]["id"]}
            held = (
                "MATCH (c:Commitment {id: $id}) OPTIONAL MATCH (c)-[:REQUIRES]->(r) "
                "OPTIONAL MATCH (a:Person)-[:ATTENDS]->(c) "
                "RETURN c.owner_id AS owner, r.id AS driver, a.id AS attends"
            )
            assert (await client.delete("/household/people/william")).status_code == 204
            back = [{"owner": "sarah", "driver": "sarah", "attends": "sarah"}]
            assert await read(held, pickup) == back
            for person in ("ellie", "sarah", "sophie", "emma"):
                await state.sources.ingest(
                    person, (SEED / f"{person}.ics").read_bytes(), replace=True, keep_copy=False
                )
            assert await read(held, pickup) == back

            ledger = (await client.get("/ledger")).json()
            assert "William" in {row["by"] for row in ledger["history"]}
            assert "william" not in {p["person_id"] for p in ledger["people"]}
            card = (await client.get(f"/plans/{plan['plan_id']}/card")).json()
            assert "William" in {a["name"] for a in card["approvals"]}
            why = await client.get(f"/runs/{run_id}/why/william")
            assert why.json()["path_text"].count("William") >= 1

    asyncio.run(scenario())


def test_an_event_someone_else_took_over_stays_with_them(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            sealed = state.onboarding.keys.seal("emma", "Surprise")
            await state.household.write(
                "MATCH (p:Person {id: 'sarah'}) "
                "CREATE (p)-[:ATTENDS]->(:Commitment {id: $id, uid: 'x@t', owner_id: 'sarah', "
                "calendar_owner: 'emma', source: 'ics', title: 'Busy', title_sealed: $sealed, "
                "visibility: 'busy_only', version: 1, start: datetime($day), end: datetime($day)})",
                {"id": f"x@t|{day}", "sealed": sealed, "day": f"{day}T12:00:00Z"},
            )
            assert (await client.delete("/household/people/emma")).status_code == 204
            rows = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.owner_id AS owner, "
                "c.calendar_owner AS source_of, c.source AS source, c.title_sealed AS sealed",
                {"id": f"x@t|{day}"},
            )
            assert [(r["owner"], r["source_of"], r["source"]) for r in rows] == [
                ("sarah", "sarah", "manual")
            ]
            assert state.onboarding.keys.unseal("sarah", rows[0]["sealed"]) == "Surprise"

    asyncio.run(scenario())
