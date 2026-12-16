import asyncio
import logging

import pytest
from backend.tests.test_api import parse_sse, running


@pytest.mark.parametrize("enabled, expected", [(False, 404), (True, 200)])
def test_docs_are_opt_in(tmp_path, enabled, expected):
    async def scenario():
        options = {"enable_docs": True} if enabled else {}
        async with running(tmp_path, **options) as (_app, client):
            for path in ("/openapi.json", "/docs"):
                assert (await client.get(path)).status_code == expected

    asyncio.run(scenario())


def test_run_error_is_generic_but_logged(tmp_path, monkeypatch, caplog):
    from backend.app.api import routes

    async def fail(*args, **kwargs):
        raise RuntimeError("secret-detail 12345")

    monkeypatch.setattr(routes, "run_graph", fail)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            with caplog.at_level(logging.ERROR):
                response = await client.post(
                    "/runs", json={"text": "My weekly sync runs till 18:30"}
                )
                assert response.status_code == 202
                stream = await client.get(f"/runs/{response.json()['run_id']}/stream")
            errors = [data["message"] for event, data in parse_sse(stream.text) if event == "error"]
            assert errors == ["The run failed. An admin can check the server log."]
            assert "secret-detail" not in stream.text
            assert "secret-detail 12345" in caplog.text

    asyncio.run(scenario())
