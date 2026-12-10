import asyncio

from backend.app.planning.provenance import why_not


def test_why_not_dev_priya_and_unknown(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            dev = await why_not(demo.household, demo.run_id, "dev")
            text = dev.path_text
            assert "Dev" in text and "double_booking" in text
            assert "ride" in text.lower() or "Rosa" in text
            assert dev.rows and dev.rows[0]["violations"]
            priya = await why_not(demo.household, demo.run_id, "priya")
            assert "Priya" in priya.path_text and "fairness" in priya.path_text
            assert "overloaded: Priya covered 3 of last 4" in priya.path_text
            nobody = await why_not(demo.household, demo.run_id, "mia")
            assert "No plan" in nobody.path_text and nobody.rows == []
            ghost = await why_not(demo.household, demo.run_id, "zed")
            assert "No plan" in ghost.path_text

    asyncio.run(scenario())
