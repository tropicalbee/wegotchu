import asyncio
import json

import httpx
import pytest
from backend.app.config import PROVIDER_BASE_URLS, PROVIDER_DEFAULT_MODELS, Settings
from backend.app.llm.client import (
    CallBudgetExceeded,
    CallLog,
    LLMOutputError,
    MissingApiKey,
    OpenAICompatLLM,
    get_llm,
)
from backend.app.llm.mock import MockLLM
from pydantic import BaseModel

KEY = "sk-test-secret-123"


class Answer(BaseModel):
    value: int


def completion(content: str) -> dict:
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
    }


def make(handler, provider="nvidia", model=None, max_calls=5, key=KEY):
    log = CallLog(max_calls)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    llm = OpenAICompatLLM(
        provider, model or PROVIDER_DEFAULT_MODELS[provider], key, log, http_client=client
    )
    return llm, log


def ask(llm, purpose="p"):
    return asyncio.run(
        llm.complete_json(purpose=purpose, system="sys", user="usr", schema=Answer, agent="a")
    )


@pytest.mark.parametrize("provider", ["nvidia", "groq", "gemini"])
@pytest.mark.parametrize("override", [None, "custom-model"])
def test_valid_json_request_shape(provider, override):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=completion('{"value": 7}'))

    settings = Settings(
        _env_file=None,
        llm_provider=provider,
        llm_model=override or "",
        **{f"{provider}_api_key": KEY},
    )
    log = CallLog(3)
    llm = get_llm(
        settings, log, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    assert ask(llm) == Answer(value=7)
    request = seen[0]
    assert str(request.url).startswith(PROVIDER_BASE_URLS[provider])
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == (override or PROVIDER_DEFAULT_MODELS[provider])
    assert body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    assert "Reply with one JSON object only" in body["messages"][0]["content"]
    record = log.records[0]
    assert (record.provider, record.model) == (provider, body["model"])
    assert record.latency_ms > 0


def test_repair_after_invalid_output():
    bodies = []
    replies = iter(["not json", '{"value": 3}'])

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=completion(next(replies)))

    llm, log = make(handler)
    assert ask(llm, "plan") == Answer(value=3)
    assert [r.purpose for r in log.records] == ["plan", "plan:repair"]
    assert "not json" in bodies[1]["messages"][1]["content"]
    assert log.count == 1


def test_two_failures_raise_naming_purpose():
    def handler(request):
        return httpx.Response(200, json=completion("still not json"))

    llm, log = make(handler)
    with pytest.raises(LLMOutputError, match="myplan"):
        ask(llm, "myplan")
    assert len(log.records) == 2


@pytest.mark.parametrize("provider", ["nvidia", "groq", "gemini"])
def test_missing_key_names_env_var_only(provider):
    others = {f"{name}_api_key": KEY for name in PROVIDER_BASE_URLS if name != provider}
    settings = Settings(_env_file=None, llm_provider=provider, **others)
    with pytest.raises(MissingApiKey) as err:
        get_llm(settings, CallLog(1))
    assert f"{provider.upper()}_API_KEY" in str(err.value)
    assert KEY not in str(err.value)


def test_key_never_appears_in_errors_or_records():
    def handler(request):
        return httpx.Response(200, json=completion("bad"))

    llm, log = make(handler)
    with pytest.raises(LLMOutputError) as err:
        ask(llm)
    assert KEY not in str(err.value)
    assert all(KEY not in f"{r.system}{r.user}" for r in log.records)


def test_response_format_400_falls_back_and_is_remembered():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(
                400, json={"error": {"message": "response_format is not supported"}}
            )
        return httpx.Response(200, json=completion('{"value": 1}'))

    llm, _ = make(handler)
    assert ask(llm) == Answer(value=1)
    assert "response_format" in bodies[0] and "response_format" not in bodies[1]
    ask(llm)
    assert "response_format" not in bodies[2]


def test_budget_blocks_before_any_http_request():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=completion('{"value": 1}'))

    llm, _ = make(handler, max_calls=1)
    ask(llm)
    with pytest.raises(CallBudgetExceeded):
        ask(llm)
    assert len(calls) == 1


def test_get_llm_mock_and_unknown_provider():
    log = CallLog(1)
    assert isinstance(get_llm(Settings(_env_file=None, llm_provider="mock"), log), MockLLM)
    settings = Settings(_env_file=None)
    object.__setattr__(settings, "llm_provider", "bogus")
    with pytest.raises(ValueError, match="nvidia"):
        get_llm(settings, log)


def test_rate_limit_and_outage_are_retried_after_the_asked_wait(monkeypatch):
    """Free tiers answer 429 with a wait; a busy provider answers 503. Both are retried, then succeed."""
    from backend.app.llm import client as client_module

    waits = []

    async def no_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", no_sleep)
    replies = iter(
        [
            httpx.Response(429, json={"error": {"message": "Please try again in 6.9s."}}),
            httpx.Response(503, json={"error": {"message": "busy"}}),
            # Gemini's shape: a list, and "retry in".
            httpx.Response(429, json=[{"error": {"message": "Please retry in 20.877565622s."}}]),
            httpx.Response(200, json=completion('{"value": 3}')),
        ]
    )
    llm, _ = make(lambda request: next(replies))
    assert ask(llm) == Answer(value=3)
    assert waits[0] == pytest.approx(6.9, abs=0.5) and len(waits) == 3
    assert waits[2] == pytest.approx(20.9, abs=0.5)


def test_rate_limit_gives_up_after_bounded_retries(monkeypatch):
    from backend.app.llm import client as client_module

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(client_module.asyncio, "sleep", no_sleep)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": {"message": "slow down"}})

    llm, _ = make(handler)
    with pytest.raises(Exception, match="429"):
        ask(llm)
    assert 2 <= len(calls) <= 6
