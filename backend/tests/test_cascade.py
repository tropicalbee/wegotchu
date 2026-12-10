import asyncio
from datetime import date, datetime

import pytest
from backend.app.planning.cascade import find_cascade
from backend.app.planning.models import PlanChange

DAY = date(2026, 12, 15)


def cid(uid):
    return f"{uid}@wegotchu|{DAY}"


async def lookup(actor, uid):
    rows = await actor.read(
        "MATCH (c:Commitment {uid: $uid}) RETURN c.id AS id", {"uid": f"{uid}@wegotchu"}
    )
    return next(row["id"] for row in rows if row["id"].endswith(str(DAY)))


def when(hour, minute):
    return datetime.fromisoformat(f"2026-12-15T{hour:02}:{minute:02}:00+05:30")


def test_meeting_breaks_pickup(household_store):
    async def scenario():
        actor = await household_store()
        try:
            meeting = await lookup(actor, "sarah-meeting")
            pickup = await lookup(actor, "sophie-pickup")
            changes = [PlanChange(kind="extend", commitment_id=meeting, new_end=when(18, 30))]
            breaks = await find_cascade(actor, changes, DAY)
            assert (pickup, "sarah", 1, "time_conflict") in [
                (b.commitment_id, b.person_id, b.hop, b.reason) for b in breaks
            ]
            assert (pickup, "sophie", 1, "unattended_dependent") in [
                (b.commitment_id, b.person_id, b.hop, b.reason) for b in breaks
            ]
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_reassign_william_and_hop_limit(household_store):
    async def scenario():
        actor = await household_store()
        try:
            pickup = await lookup(actor, "sophie-pickup")
            ride = await lookup(actor, "ellie-ride")
            appointment = await lookup(actor, "ellie-appointment")
            changes = [PlanChange(kind="reassign", commitment_id=pickup, to_person_id="william")]
            breaks = await find_cascade(actor, changes, DAY)
            assert any(
                b.commitment_id == ride
                and b.person_id == "william"
                and b.hop == 1
                and b.reason == "time_conflict"
                for b in breaks
            )
            assert any(
                b.commitment_id == appointment
                and b.person_id == "ellie"
                and b.hop == 2
                and b.reason == "unfulfilled_requirement"
                for b in breaks
            )
            limited = await find_cascade(actor, changes, DAY, max_hops=1)
            assert any(b.commitment_id == ride and b.hop == 1 for b in limited)
            assert all(b.hop == 1 for b in limited)
            with pytest.raises(KeyError, match="absent"):
                await find_cascade(actor, [PlanChange(kind="drop", commitment_id="absent")], DAY)
            with pytest.raises(KeyError, match="absent"):
                await find_cascade(
                    actor,
                    [PlanChange(kind="reassign", commitment_id=pickup, to_person_id="absent")],
                    DAY,
                )
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_drop_and_travel(household_store):
    async def scenario():
        actor = await household_store()
        try:
            pickup = await lookup(actor, "sophie-pickup")
            reassign = lambda p: PlanChange(kind="reassign", commitment_id=pickup, to_person_id=p)
            drop = PlanChange(kind="drop", commitment_id=cid("emma-gym"))
            assert await find_cascade(actor, [reassign("emma"), drop], DAY) == []
            moves = [
                PlanChange(
                    kind="move",
                    commitment_id=cid(uid),
                    new_start=when(16, 30),
                    new_end=when(17, 15),
                )
                for uid in ("ellie-ride", "ellie-appointment")
            ]
            assert not any(
                b.person_id == "william"
                for b in await find_cascade(actor, [*moves, reassign("william")], DAY)
            )
            await actor.write(
                "MATCH (:Location {id: 'clinic'})-[r:TRAVEL]->(:Location {id: 'school'}) SET r.minutes = 20"
            )
            assert any(
                b.person_id == "william" and b.reason == "time_conflict"
                for b in await find_cascade(actor, [*moves, reassign("william")], DAY)
            )
        finally:
            await actor.close()

    asyncio.run(scenario())
