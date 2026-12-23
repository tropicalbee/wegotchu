import asyncio
import json
from datetime import UTC, datetime, timedelta

from backend.tests.test_api import running, use_member


def test_admin_shape_joined_signed_in_privacy_and_places(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            await use_member(app, client, "william")
            await use_member(app, client, "sarah")
            note = "My confidential violet notebook stays private"
            assert (
                await client.post("/me/notes", json={"kind": "preference", "text": note})
            ).status_code == 201
            await state.household.write(
                "CREATE (:Location {id: 'unlinked-place', name: 'Unlinked place'})"
            )
            response = await client.get("/household/admin")
            assert response.status_code == 200, response.text
            body = response.json()
            assert set(body) == {
                "household_name",
                "timezone",
                "people",
                "places_count",
                "places_without_travel",
            }
            assert body["timezone"] == "America/Los_Angeles"
            people = {person["id"]: person for person in body["people"]}
            assert people["sarah"]["you"] is True
            assert [person["id"] for person in body["people"] if person["you"]] == ["sarah"]
            assert people["william"]["joined"] is True and people["william"]["signed_in"] is True
            assert people["emma"]["joined"] is False and people["emma"]["signed_in"] is False
            assert people["sophie"]["joined"] is None and people["sophie"]["signed_in"] is None
            assert all(
                set(person)
                == {
                    "id",
                    "name",
                    "role",
                    "is_dependent",
                    "has_agent",
                    "can_drive",
                    "joined",
                    "signed_in",
                    "admin",
                    "you",
                    "invite",
                }
                for person in body["people"]
            )
            for secret in (
                "wgt_",
                "wgi_",
                "wgr_",
                note,
                "Weekly sync",
                "Therapy",
                "token_hash",
                "private_text",
            ):
                assert secret not in response.text
            assert body["places_count"] == 6
            assert body["places_without_travel"] == [
                {"id": "unlinked-place", "name": "Unlinked place"}
            ]
            (tmp_path / "admin-evidence.json").write_text(json.dumps(body), encoding="utf-8")
            revoked = await client.post("/household/people/william/revoke-tokens")
            assert revoked.status_code == 200
            refreshed = (await client.get("/household/admin")).json()
            william = next(person for person in refreshed["people"] if person["id"] == "william")
            assert william["joined"] is True and william["signed_in"] is False

    asyncio.run(scenario())


def test_admin_permission_denied_for_member_and_anonymous(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "ellie")
            denied = await client.get("/household/admin")
            assert denied.status_code == 403 and denied.json() == {"detail": "admin required"}
            client.headers.pop("Authorization")
            assert (await client.get("/household/admin")).status_code == 401

    asyncio.run(scenario())


def test_signed_in_ids_expiry_legacy_and_multiple_tokens(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            auth = app.state.wegotchu.auth
            origin = datetime(2026, 1, 1, tzinfo=UTC)
            clock = [origin]
            auth.now = lambda: clock[0]
            for person in ("ellie", "william"):
                await auth.join(await auth.create_invite(person))
            clock[0] = origin + timedelta(days=80)
            await auth.join(await auth.create_invite("william"))
            clock[0] = origin + timedelta(days=91)
            assert "ellie" not in await auth.signed_in_ids()
            assert "william" in await auth.signed_in_ids()
            await auth.auth.write(
                "CREATE (:Token {id: 'legacy-active', person_id: 'ellie', created_at: $created})",
                {"created": clock[0]},
            )
            assert "ellie" in await auth.signed_in_ids()
            await auth.revoke_tokens("william")
            assert "william" not in await auth.signed_in_ids()

    asyncio.run(scenario())


def test_joined_survives_sign_out_but_not_a_household_reset(tmp_path):
    """Joined is "was ever admitted to this household": signing out keeps it, a reset clears it."""

    async def scenario():
        async with running(tmp_path) as (app, client):
            auth = app.state.wegotchu.auth
            await use_member(app, client, "william")
            assert "william" in await auth.joined_ids()
            await auth.revoke_tokens("william")
            assert "william" in await auth.joined_ids()
            assert "william" not in await auth.signed_in_ids()
            await auth.revoke_all()
            # The next household may reuse the slug; it must start unjoined.
            assert "william" not in await auth.joined_ids()

    asyncio.run(scenario())


def test_admin_says_only_what_it_knows_about_invites(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            auth = app.state.wegotchu.auth
            clock = [datetime.now(UTC)]
            auth.now = lambda: clock[0]
            await auth.create_invite("emma")
            clock[0] += timedelta(hours=25)
            code = await auth.create_invite("ellie")

            async def invites():
                response = await client.get("/household/admin")
                assert response.status_code == 200, response.text
                assert "wgi_" not in response.text and code not in response.text
                assert "code_hash" not in response.text
                return {p["id"]: p["invite"] for p in response.json()["people"]}

            seen = await invites()
            assert (seen["william"], seen["ellie"], seen["emma"]) == ("none", "waiting", "expired")
            # a joined person, and a dependent with no phone, have nothing to say
            assert (seen["sarah"], seen["sophie"]) == (None, None)
            clock[0] += timedelta(hours=25)
            assert (await invites())["ellie"] == "expired"
            await auth.revoke_all()
            assert await auth.invite_states() == {}

    asyncio.run(scenario())
