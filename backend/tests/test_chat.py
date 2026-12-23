import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from backend.app.agents.chat import REFUSAL, answer_question, sort_message
from backend.app.auth.tokens import Member
from backend.app.ingest.seed import load_seed
from backend.app.llm.client import CallLog
from backend.app.llm.mock import MockLLM
from backend.app.planning.provenance import why_not
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import DISRUPTION, run_to_done


@pytest.mark.parametrize("text", ["@wegotchu I'm running late, till 18:30", "18:30"])
def test_time_only_chat_asks_without_run(tmp_path, text):
    async def scenario():
        async with running(tmp_path) as (app, client):
            response = await client.post("/chat", json={"text": text})
            assert response.status_code == 200
            assert response.json()["kind"] == "answer"
            assert (
                response.json()["text"] == "Which plan changed: Weekly sync, Sophie school pickup?"
            )
            assert "Gym" not in response.json()["text"]
            assert "appointment" not in response.json()["text"]
            assert (
                await app.state.wegotchu.household.read(
                    "MATCH (r:Run {mode: 'graph'}) RETURN r.id AS id"
                )
                == []
            )

    asyncio.run(scenario())


def test_wordless_chat_without_time_rejected(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            assert (await client.post("/chat", json={"text": "..."})).status_code == 422

    asyncio.run(scenario())


def test_non_latin_greeting_is_posted_without_the_sorter(tmp_path, monkeypatch):
    from backend.app.api import routes

    original = routes.sort_message
    seen = []

    async def observe(text, llm):
        seen.append(text)
        return await original(text, llm)

    monkeypatch.setattr(routes, "sort_message", observe)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            response = await client.post("/chat", json={"text": "नमस्ते"})
            assert response.status_code == 200
            assert response.json()["kind"] == "message"
            assert seen == []

    asyncio.run(scenario())


def test_time_only_run_without_reporter_rejected(tmp_path):
    from backend.app.api.routes import RunBody, start_run
    from fastapi import HTTPException

    async def scenario():
        async with running(tmp_path) as (app, _client):
            request = SimpleNamespace(
                app=app,
                path_params={},
                headers={},
                state=SimpleNamespace(member=SimpleNamespace(person_id=None)),
            )
            with pytest.raises(HTTPException) as exc:
                await start_run(RunBody(text="18:30"), request)
            assert exc.value.status_code == 422
            assert exc.value.detail.startswith("describe the change in words")

    asyncio.run(scenario())


def test_worded_change_still_sorted(tmp_path, monkeypatch):
    from backend.app.api import routes

    original = routes.sort_message
    seen = []

    async def observe(text, llm):
        seen.append(text)
        return await original(text, llm)

    monkeypatch.setattr(routes, "sort_message", observe)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            text = "My weekly sync is running till 18:30"
            called = f"@wegotchu {text}"
            response = await client.post("/chat", json={"text": called})
            assert response.status_code == 200
            assert response.json()["kind"] == "change"
            await client.get(f"/runs/{response.json()['run_id']}/stream")
            assert seen == [text]

    asyncio.run(scenario())


def test_mock_message_sorting():
    async def scenario():
        llm = MockLLM(CallLog(20))
        for text, expected in (
            ("Sarah's meeting is running till 18:30", "change"),
            ("why not William?", "question"),
            ("who is picking up Sophie", "question"),
            ("plans for today?", "question"),
            ("hi", "other"),
            ("thanks!", "other"),
            ("???", "other"),
            ("running", "other"),
            ("appointment moved 16:30", "change"),
            # The composer chips: "Can't" is not the question word "can".
            ("Can’t do pickup", "change"),
            ("can't do the pickup", "change"),
            ("Who has pickup?", "question"),
        ):
            assert await sort_message(text, llm) == expected

    asyncio.run(scenario())


def test_chat_graph_answers_and_private_values_absent(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            household = app.state.wegotchu.household
            expected_why = await why_not(household, run_id, "william")
            why = (await client.post("/chat", json={"text": "why not William?"})).json()
            assert why["kind"] == "answer" and why["text"] == expected_why.path_text
            assert why["rows"] and why["cypher"]
            (tmp_path / "chat-answer.json").write_text(json.dumps(why), encoding="utf-8")
            violations = [
                v["message"] for row in expected_why.rows for v in row.get("violations", [])
            ]
            assert violations and all(message in why["text"] for message in violations)
            pickup = await household.read(
                "MATCH (c:Commitment)-[:FOR]->(:Person {id: 'sophie'}) "
                "MATCH (c)-[:REQUIRES]->(p:Person) RETURN c.id AS id, p.id AS person_id, p.name AS name"
            )
            doing = (await client.post("/chat", json={"text": "who is picking up Sophie"})).json()
            assert doing["kind"] == "answer" and doing["rows"]
            assert doing["rows"][0]["commitment_id"] == pickup[0]["id"]
            assert doing["rows"][0]["person_id"] == pickup[0]["person_id"]
            assert pickup[0]["name"] in doing["text"]
            await use_member(app, client, "ellie")
            day = (await client.post("/chat", json={"text": "what is my day"})).json()
            expected_day = await household.read(
                "MATCH (c:Commitment {owner_id: 'ellie'}) "
                "WHERE date(c.start) = date('2026-12-15') RETURN c.id AS id"
            )
            assert day["kind"] == "answer" and day["rows"]
            assert {r["commitment_id"] for r in day["rows"]} == {r["id"] for r in expected_day}
            assert all(r["owner_id"] == "ellie" for r in day["rows"])
            fair = (await client.post("/chat", json={"text": "who covered most?"})).json()
            ledger = await household.read(
                "MATCH (p:Person)-[c:COVERED_FOR]->() RETURN p.id AS id, count(c) AS n ORDER BY n DESC"
            )
            assert fair["rows"][0]["person_id"] == ledger[0]["id"]
            emma = load_seed(Path(__file__).resolve().parents[2] / "seed").private["emma"]
            for answer in (why, doing, day, fair):
                serialized = json.dumps(answer)
                for item in [*emma.limits, *emma.preferences]:
                    assert item.text not in serialized
            assert len(day["rows"]) <= 50

    asyncio.run(scenario())


def test_live_chat_rejects_write_and_missing_limit(tmp_path):
    class LiveLLM:
        provider = "groq"

        def __init__(self, cypher):
            self.cypher = cypher

        async def complete_json(self, *, schema, **_kwargs):
            return schema.model_validate({"cypher": self.cypher})

    async def scenario():
        async with running(tmp_path) as (app, _client):
            household = app.state.wegotchu.household
            before = await household.read("MATCH (n) RETURN count(n) AS n")
            for cypher in ("CREATE (:ChatWrite) RETURN 1 AS n LIMIT 1", "MATCH (n) RETURN n"):
                result = await answer_question(
                    "tell me something unusual",
                    Member("ellie", False),
                    household,
                    LiveLLM(cypher),
                    app.state.wegotchu.embedder,
                )
                assert result.text == REFUSAL and result.cypher is None and result.rows == []
                assert await household.read("MATCH (n) RETURN count(n) AS n") == before
            result = await answer_question(
                "tell me something unusual",
                Member("ellie", False),
                household,
                LiveLLM("MATCH (p:Person) RETURN p.name AS name LIMIT 2"),
                app.state.wegotchu.embedder,
            )
            assert len(result.rows) == 2 and result.cypher.endswith("LIMIT 2")
            for cypher in (
                "MATCH (c:Commitment) RETURN c.emb AS private_value LIMIT 1",
                (
                    "MATCH (c:Commitment {visibility: 'busy_only'}) "
                    "RETURN c.title_sealed AS private_value LIMIT 1"
                ),
            ):
                result = await answer_question(
                    "tell me something unusual",
                    Member("ellie", False),
                    household,
                    LiveLLM(cypher),
                    app.state.wegotchu.embedder,
                )
                assert result.rows == [{"private_value": "<vector hidden>"}]
                assert "wgs1:" not in result.text

    asyncio.run(scenario())


def test_chat_change_reporter_and_concurrent_guard(tmp_path, monkeypatch):
    from backend.app.api import routes

    async def scenario():
        async with running(tmp_path) as (app, client):
            gate = asyncio.Event()
            original = routes.get_llm

            class GatedLLM:
                provider = "mock"
                model = "mock-1"

                def __init__(self, delegate):
                    self.delegate = delegate

                async def complete_json(self, *, purpose, **kwargs):
                    if purpose == "coordinator_step":
                        await gate.wait()
                    return await self.delegate.complete_json(purpose=purpose, **kwargs)

            monkeypatch.setattr(
                routes, "get_llm", lambda settings, log: GatedLLM(original(settings, log))
            )
            await use_member(app, client, "ellie")
            first = await client.post("/chat", json={"text": "@wegotchu " + DISRUPTION})
            assert first.status_code == 200 and first.json()["kind"] == "change"
            second = await client.post("/chat", json={"text": "@wegotchu " + DISRUPTION})
            assert second.status_code == 409
            gate.set()
            run_id = first.json()["run_id"]
            await client.get(f"/runs/{run_id}/stream")
            reporter = await app.state.wegotchu.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption) RETURN d.reported_by AS reporter",
                {"id": run_id},
            )
            assert reporter == [{"reporter": "ellie"}]
            baseline_id = app.state.wegotchu.runs[run_id].baseline_run_id
            assert baseline_id
            baseline = await app.state.wegotchu.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption) RETURN d.reported_by AS reporter",
                {"id": baseline_id},
            )
            assert baseline == [{"reporter": "ellie"}]

    asyncio.run(scenario())


def test_chat_limits_auth_and_other_reply(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            assert (await client.post("/chat", json={"text": "a" * 501})).status_code == 422
            for _ in range(20):
                response = await client.post("/chat", json={"text": "hi"})
                assert response.status_code == 200 and response.json()["kind"] == "message"
                assert response.json()["message"]["text"] == "hi"
                stored = await app.state.wegotchu.household.read(
                    "MATCH (m:ChatMessage {id: $id}) RETURN m.text AS text",
                    {"id": response.json()["message"]["id"]},
                )
                assert stored == [{"text": "hi"}]
            assert (await client.post("/chat", json={"text": "hi"})).status_code == 429
            await use_member(app, client, "ellie")
            assert (await client.post("/chat", json={"text": "hi"})).status_code == 200
            client.headers.pop("Authorization")
            assert (await client.post("/chat", json={"text": "hi"})).status_code == 401

    asyncio.run(scenario())


def test_composer_question_chips_are_answered_from_the_graph(tmp_path):
    """The thread's question chips work in the no-key demo, answered from the household graph."""

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            await use_member(app, client, "sarah")
            pickup = await household.read(
                "MATCH (c:Commitment)-[:FOR]->(:Person {id: 'sophie'}) "
                "MATCH (c)-[:REQUIRES]->(p:Person) RETURN c.id AS id, p.name AS name"
            )
            who = (await client.post("/chat", json={"text": "Who has pickup?"})).json()
            assert who["kind"] == "answer" and who["rows"]
            assert who["rows"][0]["commitment_id"] == pickup[0]["id"]
            assert pickup[0]["name"] in who["text"]
            day = (await client.post("/chat", json={"text": "What's my day?"})).json()
            assert day["kind"] == "answer" and day["text"].startswith("Your day: ")

    asyncio.run(scenario())


def test_chat_reports_a_provider_failure_instead_of_crashing(tmp_path, monkeypatch):
    """A retired model or a provider outage is a 502 with a readable reason, never a 500."""
    import httpx
    import openai
    from backend.app.api import routes

    async def gone(*_args, **_kwargs):
        raise openai.APIStatusError(
            "model retired",
            response=httpx.Response(410, request=httpx.Request("POST", "https://llm.test")),
            body=None,
        )

    monkeypatch.setattr(routes, "sort_message", gone)

    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "sarah")
            response = await client.post(
                "/chat", json={"text": "@wegotchu My weekly sync is running late"}
            )
            assert response.status_code == 502, response.text
            assert "AI provider" in response.json()["detail"]
            assert "410" in response.json()["detail"]

    asyncio.run(scenario())


def test_vague_change_returns_question_without_graph_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "sarah")
            response = await client.post(
                "/chat", json={"text": "@wegotchu My meeting is running till 18:30"}
            )
            assert response.status_code == 200
            assert response.json()["kind"] == "answer"
            assert (
                response.json()["text"] == "Which plan changed: Weekly sync, Sophie school pickup?"
            )
            rows = await app.state.wegotchu.household.read(
                "MATCH (r:Run {mode: 'graph'}) RETURN r.id AS id"
            )
            assert rows == []

    asyncio.run(scenario())
