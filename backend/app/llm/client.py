"""LLM interfaces and shared per-run accounting."""

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Protocol

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    BadRequestError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from ..config import LLM_REQUEST_TIMEOUT_S, PROVIDER_BASE_URLS, PROVIDER_KEY_ENV, Settings


class LLM(Protocol):
    provider: str
    model: str

    async def complete_json(
        self, *, purpose: str, system: str, user: str, schema: type[BaseModel], agent: str
    ) -> BaseModel: ...


class CallBudgetExceeded(RuntimeError):
    """The run has used its LLM call budget."""


class AILimitReached(RuntimeError):
    """The provider asks for a longer wait than a person will sit through."""

    def __init__(self) -> None:
        super().__init__(
            "The AI\u2019s limit for now is used up. Try again later, or switch the AI provider."
        )


class LLMOutputError(RuntimeError):
    """A response did not match the requested schema."""


@dataclass(frozen=True)
class CallRecord:
    purpose: str
    agent: str
    provider: str
    model: str
    latency_ms: float
    system: str
    user: str


class CallLog:
    """Per-run call count and records; an optional daily budget is charged per call."""

    def __init__(self, max_calls: int, budget=None) -> None:
        if max_calls < 0:
            raise ValueError("max_calls must be nonnegative")
        self.max_calls = max_calls
        self.budget = budget
        self._count = 0
        self._records: list[CallRecord] = []
        self._lock = Lock()

    def reserve(self) -> None:
        with self._lock:
            if self._count >= self.max_calls:
                raise CallBudgetExceeded(f"LLM call budget of {self.max_calls} exceeded")
            if self.budget is not None:
                self.budget.take()
            self._count += 1

    def record(self, rec: CallRecord) -> None:
        with self._lock:
            self._records.append(rec)

    @property
    def count(self) -> int:
        with self._lock:
            return self._count

    @property
    def records(self) -> list[CallRecord]:
        with self._lock:
            return self._records.copy()

    def prompts(self, agent: str | None = None) -> list[str]:
        return [f"{r.system}\n{r.user}" for r in self.records if agent is None or r.agent == agent]


def load_prompt(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("prompt name must contain only letters, digits, underscores or hyphens")
    return (Path(__file__).parent / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def parse_model(schema: type[BaseModel], raw: str) -> BaseModel:
    text = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1)
    try:
        json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        return schema.model_validate_json(text)
    except (ValueError, ValidationError) as exc:
        raise LLMOutputError(f"Invalid {schema.__name__}: {exc}") from exc


LLM_RETRIES = 4
LLM_MAX_WAIT_S = 30.0


def _retry_wait(exc: Exception, attempt: int) -> float | None:
    """The provider's own wait ("try again in 14m24s" or Retry-After), else 2, 4, 8... seconds.

    None when it asks for more than ``LLM_MAX_WAIT_S``: waiting is no use then.
    """
    response = getattr(exc, "response", None)
    header = response.headers.get("retry-after") if response is not None else None
    # Gemini's error is a list, which the SDK leaves out of str(exc).
    body = response.text if response is not None else str(exc)
    if "PerDay" in body:  # Gemini can name a short wait for a limit that lasts all day
        return None
    asked = None
    if header:
        try:
            asked = float(header)
        except ValueError:
            pass
    if asked is None:
        said = re.search(
            r"(?:try again|retry) in ((?:[0-9.]+(?:ms|h|m|s))+|[0-9.]+ (?:ms|s))", body
        )
        if said:
            units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
            parts = re.findall(r"([0-9.]+) ?(ms|h|m|s)", said[1])
            asked = sum(float(number) * units[unit] for number, unit in parts)
    if asked is None:
        return min(2.0 ** (attempt + 1), LLM_MAX_WAIT_S)
    if asked > LLM_MAX_WAIT_S:
        return None
    return min(asked + 0.5, LLM_MAX_WAIT_S)


class MissingApiKey(RuntimeError):
    """A live provider was selected without an API key."""


class OpenAICompatLLM:
    """One OpenAI-compatible chat client for nvidia, groq and gemini."""

    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        log: CallLog,
        *,
        http_client: httpx.AsyncClient | None = None,
        request_timeout_s: float = LLM_REQUEST_TIMEOUT_S,
    ) -> None:
        if provider not in PROVIDER_BASE_URLS:
            raise ValueError(f"unknown provider {provider!r}; valid: {sorted(PROVIDER_BASE_URLS)}")
        self.provider = provider
        self.model = model
        self._log = log
        self._json_mode = True
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=PROVIDER_BASE_URLS[provider],
            http_client=http_client,
            max_retries=0,
            timeout=request_timeout_s,
        )

    async def _chat(self, *, purpose: str, agent: str, system: str, user: str) -> str:
        started = time.perf_counter()
        kwargs = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        try:
            try:
                response = await self._create(kwargs)
            except BadRequestError as exc:
                if not self._json_mode or "response_format" not in str(exc):
                    raise
                self._json_mode = False
                response = await self._create(kwargs)
        finally:
            latency_ms = (time.perf_counter() - started) * 1000
            self._log.record(
                CallRecord(
                    purpose=purpose,
                    agent=agent,
                    provider=self.provider,
                    model=self.model,
                    latency_ms=latency_ms,
                    system=system,
                    user=user,
                )
            )
        return response.choices[0].message.content or ""

    async def _create(self, kwargs: dict):
        extra = {"response_format": {"type": "json_object"}} if self._json_mode else {}
        # Free tiers rate-limit per minute and busy providers answer 5xx: wait as asked, then retry.
        for attempt in range(LLM_RETRIES + 1):
            try:
                return await self._client.chat.completions.create(**kwargs, **extra)
            except (RateLimitError, APIConnectionError, APIStatusError) as exc:
                status = getattr(exc, "status_code", None)
                transient = isinstance(exc, (RateLimitError, APIConnectionError)) or (
                    status is not None and status >= 500
                )
                if not transient:
                    raise
                wait = _retry_wait(exc, attempt)
                if wait is None:
                    raise AILimitReached from exc
                if attempt == LLM_RETRIES:
                    raise
                await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    async def complete_json(
        self, *, purpose: str, system: str, user: str, schema: type[BaseModel], agent: str
    ) -> BaseModel:
        self._log.reserve()
        full_system = (
            f"{system}\n\nReply with one JSON object only, matching this schema: "
            f"{json.dumps(schema.model_json_schema())}"
        )
        raw = await self._chat(purpose=purpose, agent=agent, system=full_system, user=user)
        try:
            return parse_model(schema, raw)
        except LLMOutputError as first:
            repair_user = (
                f"{user}\n\nYour previous reply was:\n{raw}\n\nIt failed validation: {first}\n"
                "Reply with the corrected JSON object only."
            )
            raw = await self._chat(
                purpose=f"{purpose}:repair", agent=agent, system=full_system, user=repair_user
            )
            try:
                return parse_model(schema, raw)
            except LLMOutputError as second:
                raise LLMOutputError(f"{purpose}: {second}") from second


def get_llm(
    settings: Settings, log: CallLog, *, http_client: httpx.AsyncClient | None = None
) -> LLM:
    provider = settings.llm_provider
    if provider == "mock":
        from .mock import MockLLM

        # The daily allowance is for live providers; replayed answers never count.
        log.budget = None
        return MockLLM(log)
    if provider not in PROVIDER_BASE_URLS:
        valid = ", ".join(["mock", *PROVIDER_BASE_URLS])
        raise ValueError(f"unknown LLM provider {provider!r}; valid: {valid}")
    env_name = PROVIDER_KEY_ENV[provider]
    key = getattr(settings, env_name.lower())
    if not key.strip():
        raise MissingApiKey(f"{env_name} is empty; set it in .env")
    return OpenAICompatLLM(provider, settings.effective_model, key, log, http_client=http_client)
