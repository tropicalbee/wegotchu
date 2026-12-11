import asyncio

from backend.tests.test_api import running


def test_comparison_survives_application_reopen(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_, client):
            response = await client.post(
                "/runs", json={"text": "Sarah's weekly sync is running till 18:30", "mode": "both"}
            )
            assert response.status_code == 202
            run_id = response.json()["run_id"]
            await client.get(f"/runs/{run_id}/stream")
            detail = (await client.get(f"/runs/{run_id}")).json()
            baseline_id = detail["baseline_run_id"]
            assert baseline_id
            baseline = (await client.get(f"/runs/{baseline_id}")).json()
            assert baseline["mode"] == "baseline"
            assert baseline["plans"]
            assert baseline["baseline_run_id"] is None
        async with running(tmp_path) as (_, client):
            detail = (await client.get(f"/runs/{run_id}")).json()
            assert detail["baseline_run_id"] == baseline_id
            assert (await client.get(f"/runs/{baseline_id}")).json()["mode"] == "baseline"

    asyncio.run(scenario())
