import asyncio

import pytest
from backend.app.planning.candidates import find_candidates
from backend.app.planning.cascade import find_cascade
from backend.app.planning.models import PlanChange
from backend.tests.test_cascade import DAY, cid


def test_candidates_and_read_only(household_store):
    async def scenario():
        actor = await household_store()
        try:
            node_query = "MATCH (n) RETURN count(n) AS count"
            edge_query = "MATCH ()-[r]->() RETURN count(r) AS count"
            before = (await actor.read(node_query), await actor.read(edge_query))
            candidates = {
                c.person_id: c for c in await find_candidates(actor, cid("sophie-pickup"), "driver")
            }
            assert set(candidates) == {"sarah", "william", "emma"}
            assert cid("ellie-ride") in candidates["william"].conflicts
            assert not candidates["william"].can_fulfil
            assert cid("emma-gym") in candidates["emma"].conflicts
            await find_cascade(
                actor,
                [
                    PlanChange(
                        kind="reassign", commitment_id=cid("sophie-pickup"), to_person_id="william"
                    )
                ],
                DAY,
            )
            assert before == (await actor.read(node_query), await actor.read(edge_query))
            with pytest.raises(KeyError):
                await find_candidates(actor, "absent", "driver")
        finally:
            await actor.close()

    asyncio.run(scenario())
