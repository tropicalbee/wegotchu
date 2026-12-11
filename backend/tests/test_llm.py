import asyncio
from datetime import date, datetime

import pytest
from backend.app.agents.disruption import CommitmentChange, match_disruption
from backend.app.embed.embedder import HashEmbedder
from backend.app.llm.client import (
    CallBudgetExceeded,
    CallLog,
    LLMOutputError,
    load_prompt,
    parse_model,
)
from backend.app.llm.mock import MockLLM
from pydantic import BaseModel, ConfigDict


class StrictExample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


def call(llm, user, purpose="parse_disruption"):
    return asyncio.run(
        llm.complete_json(
            purpose=purpose, system="system", user=user, schema=CommitmentChange, agent="disruption"
        )
    )


def test_budget_logging_and_determinism():
    log = CallLog(max_calls=2)
    llm = MockLLM(log)
    user = "DISRUPTION: Sarah's meeting is running till 18:30\nCOMMITMENT_DATE: 2026-12-15\nTIMEZONE: America/Los_Angeles"
    first = call(llm, user)
    assert first == call(llm, user)
    assert first.kind == "extend" and first.new_start is None
    assert first.new_end == datetime.fromisoformat("2026-12-15T18:30:00-08:00")
    record = log.records[0]
    assert (record.purpose, record.agent, record.provider, record.model) == (
        "parse_disruption",
        "disruption",
        "mock",
        "mock-1",
    )
    assert record.latency_ms > 0 and record.user == user
    assert log.prompts("disruption") == ["system\n" + user] * 2
    log.records.clear()
    assert len(log.records) == 2
    with pytest.raises(CallBudgetExceeded):
        call(llm, user)
    assert log.count == 2


def test_unknown_purpose_does_not_consume_budget():
    log = CallLog(1)
    with pytest.raises(NotImplementedError, match="unknown"):
        call(MockLLM(log), "", purpose="unknown")
    assert log.count == 0 and log.records == []


def test_move_and_cancel():
    log = CallLog(2)
    llm = MockLLM(log)
    context = "\nStart: 2026-12-15T15:00:00-08:00\nEnd: 2026-12-15T17:00:00-08:00"
    moved = call(llm, "Disruption: moved to 16:00" + context)
    assert moved.kind == "move"
    assert moved.new_start.isoformat() == "2026-12-15T16:00:00-08:00"
    assert moved.new_end.isoformat() == "2026-12-15T18:00:00-08:00"
    assert call(llm, "Disruption: cancelled" + context).kind == "cancel"


def test_parse_model_and_prompt():
    assert parse_model(StrictExample, '{"value": 3}').value == 3
    assert parse_model(StrictExample, '```json\n{"value": 3}\n```').value == 3
    with pytest.raises(LLMOutputError, match="StrictExample"):
        parse_model(StrictExample, "not json")
    with pytest.raises(LLMOutputError, match="StrictExample"):
        parse_model(StrictExample, '{"value": 3, "extra": true}')
    assert load_prompt("parse_disruption")
    with pytest.raises(FileNotFoundError, match="missing_prompt.md"):
        load_prompt("missing_prompt")
    with pytest.raises(ValueError):
        load_prompt("../client")


def test_mock_integrates_with_disruption_match(household_store):
    async def scenario():
        actor = await household_store()
        try:
            log = CallLog(1)
            result = await match_disruption(
                actor,
                HashEmbedder(),
                MockLLM(log),
                "Sarah's weekly sync is running till 18:30",
                day=date(2026, 12, 15),
            )
            assert result.title == "Weekly sync" and result.owner_id == "sarah"
            assert result.change.kind == "extend"
            assert result.change.new_end == datetime.fromisoformat("2026-12-15T18:30:00-08:00")
            assert log.count == 1
        finally:
            await actor.close()

    asyncio.run(scenario())
