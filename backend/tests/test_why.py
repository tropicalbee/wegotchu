import asyncio

from backend.app.planning.provenance import why_not


def test_why_not_william_emma_and_unknown(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            william = await why_not(demo.household, demo.run_id, "william")
            text = william.path_text
            assert text == (
                "William would be busy with Drive Ellie to appointment then. "
                "Sophie would be left alone."
            )
            assert william.rows and william.rows[0]["violations"]
            emma = await why_not(demo.household, demo.run_id, "emma")
            assert emma.path_text == "Emma has stepped in a lot lately, so we asked someone else."
            nobody = await why_not(demo.household, demo.run_id, "sophie")
            assert nobody.path_text == "We didn't ask Sophie to do anything this time."
            assert nobody.rows == []
            ghost = await why_not(demo.household, demo.run_id, "zed")
            assert ghost.path_text == "We didn't ask them to do anything this time."

    asyncio.run(scenario())
