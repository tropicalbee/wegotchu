import asyncio

from backend.app.planning.provenance import why_not


def test_why_not_william_emma_and_unknown(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            william = await why_not(demo.household, demo.run_id, "william")
            text = william.path_text
            assert "William" in text and "double_booking" in text
            assert "ride" in text.lower() or "Ellie" in text
            assert william.rows and william.rows[0]["violations"]
            emma = await why_not(demo.household, demo.run_id, "emma")
            assert "Emma" in emma.path_text and "fairness" in emma.path_text
            assert "overloaded: Emma covered 3 of last 4" in emma.path_text
            nobody = await why_not(demo.household, demo.run_id, "sophie")
            assert "No plan" in nobody.path_text and nobody.rows == []
            ghost = await why_not(demo.household, demo.run_id, "zed")
            assert "No plan" in ghost.path_text

    asyncio.run(scenario())
