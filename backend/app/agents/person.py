"""One person's private context and public negotiation interface."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..llm.client import LLMOutputError, load_prompt
from ..planning.models import PlanChange

MEMORY_DAYS = 28


def _words(text: str) -> set[str]:
    return {word for word in re.split(r"[^a-z]+", text.lower()) if len(word) >= 4}


def _discloses(private_text: str, public_text: str) -> bool:
    """True when a public string repeats most of a private text's content words."""
    private_words = _words(private_text)
    if len(private_words) < 3:
        return False
    return len(private_words & _words(public_text)) >= 0.6 * len(private_words)


class AgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    round: int
    commitment_id: str
    capability: str
    ask: str
    context: dict[str, str] = Field(default_factory=dict)


class AgentReply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["ACCEPT", "REJECT", "COUNTER"]
    public_text: str
    counter_changes: list[PlanChange] = Field(default_factory=list)
    flexibility: dict[str, Literal["fixed", "movable", "droppable"]] = Field(default_factory=dict)


class PersonAgent:
    def __init__(self, person_id, private, household, llm):
        self.person_id = person_id
        self._private = private
        self._household = household
        self._llm = llm

    async def read_private(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Read this person's store through the actor's classification guard."""
        return await self._private.read(cypher, params, limit=50)

    async def handle(self, request: AgentRequest) -> AgentReply:
        constraints = await self.read_private(
            "MATCH (c:Constraint) RETURN c.commitment_uid AS commitment_uid, "
            "c.flexibility AS flexibility, c.alternatives_json AS alternatives_json, "
            "c.private_text AS private_text"
        )
        preferences = await self.read_private(
            "MATCH (p:Preference) RETURN p.id AS id, p.text AS text, p.weight AS weight"
        )
        limits = await self.read_private(
            "MATCH (l:Limit) RETURN l.id AS id, l.text AS text, l.kind AS kind"
        )
        memories = await self.read_private(
            "MATCH (m:Memory) WHERE m.ts >= datetime($cutoff) "
            "RETURN m.ts AS ts, m.text AS text ORDER BY m.ts",
            {"cutoff": (datetime.now(UTC) - timedelta(days=MEMORY_DAYS)).isoformat()},
        )
        for row in memories:
            row["ts"] = row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"])
        commitments = await self._household.read(
            "MATCH (c:Commitment {owner_id: $person_id}) "
            "OPTIONAL MATCH (c)-[:AT]->(l:Location) "
            "RETURN c.uid AS uid, c.id AS id, c.title AS title, "
            "c.start AS start, c.end AS end, l.name AS location",
            {"person_id": self.person_id},
            limit=50,
        )
        for row in commitments:
            for field in ("start", "end"):
                value = row[field]
                row[field] = value.isoformat() if hasattr(value, "isoformat") else str(value)
        parts = [f"PERSON_ID: {self.person_id}"]
        for name, value in (
            ("request", request.model_dump(mode="json")),
            ("commitments", commitments),
            ("constraints", constraints),
            ("preferences", preferences),
            ("limits", limits),
            ("memories", memories),
        ):
            parts.append(f"## {name}\n{json.dumps(value, ensure_ascii=False)}")
        try:
            raw = await self._llm.complete_json(
                purpose="person_reply",
                system=load_prompt("person_reply"),
                user="\n".join(parts),
                schema=AgentReply,
                agent=self.person_id,
            )
            reply = AgentReply.model_validate(raw)
        except (ValidationError, LLMOutputError):
            raise LLMOutputError("Invalid person agent reply") from None
        own_ids = {row["id"] for row in commitments}
        if not set(reply.flexibility) <= own_ids:
            raise LLMOutputError(
                "Person agent returned flexibility for another person's commitment"
            )

        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for key, item in value.items():
                    yield from strings(key)
                    yield from strings(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    yield from strings(item)

        public_strings = tuple(strings(reply.model_dump(mode="json")))
        if any(
            secret and (secret in text or _discloses(secret, text))
            for row in constraints
            for secret in [row["private_text"]]
            for text in public_strings
        ):
            raise LLMOutputError("Person agent reply disclosed private text")
        return reply
