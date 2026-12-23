"""One person's private context and public negotiation interface."""

import json
import re
import unicodedata
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config import (
    MAX_LIMITS,
    MAX_MEMORIES,
    MAX_PREFERENCES,
    MIN_SECRET_CHARS,
    RELEVANT_WINDOW_MINUTES,
    TITLE_PROMPT_CHARS,
)
from ..llm.client import LLMOutputError, load_prompt
from ..planning.models import PlanChange

MEMORY_DAYS = 28


# What a family member sees when their agent's own words would reveal private context: the
# decision stands, the wording is replaced. Paraphrase can still slip past a word check, so the
# guard is a backstop for isolated private stores, not a confidentiality guarantee.
NEUTRAL_TEXT = {
    "ACCEPT": "Yes, I can do that.",
    "REJECT": "I can't, as things stand.",
    "COUNTER": "I can, if part of my plan moves.",
}


def _words(text: str) -> set[str]:
    return {word for word in _norm(text).split() if len(word) >= 4}


def _norm(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in normalized).split())


def _discloses(private_text: str, public_text: str) -> bool:
    """Match private phrases and content words despite case or punctuation changes."""
    private = _norm(private_text)
    public = _norm(public_text)
    if len(private) < MIN_SECRET_CHARS:
        return False
    if f" {private} " in f" {public} ":
        return True
    private_words = _words(private_text)
    public_words = _words(public_text)
    if len(private_words) >= 3:
        return len(private_words & public_words) >= 0.6 * len(private_words)
    return bool(private_words) and private_words <= public_words


def _prompt_title(title: object) -> str:
    plain = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in str(title))
    return " ".join(plain.split())[:TITLE_PROMPT_CHARS] or "Untitled"


def _private_texts(constraints, preferences, limits, memories) -> tuple[list[str], list[str]]:
    """Every private string the agent read, split into free texts and alternative times."""
    texts = [row["private_text"] for row in constraints]
    texts += [row["text"] for row in (*preferences, *limits, *memories)]
    times = []
    for row in constraints:
        try:
            alternatives = json.loads(row.get("alternatives_json") or "[]")
        except ValueError:
            alternatives = []
        for alternative in alternatives if isinstance(alternatives, list) else []:
            if not isinstance(alternative, dict):
                texts.append(str(alternative))
                continue
            for key, value in alternative.items():
                if key in ("start", "end"):
                    times.append(
                        str(value)[:5] if re.match(r"\d{2}:\d{2}", str(value)) else str(value)
                    )
                elif key != "date" and value is not None:
                    texts.append(str(value))
    return [t for t in texts if isinstance(t, str) and t], times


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


class HelperReply(AgentReply):
    """What a helper's model is asked for: a counter may only move or drop its own events.

    Other kinds still parse, so that one bad change can be left out and the reply kept.
    """

    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        schema = super().model_json_schema(*args, **kwargs)
        change = schema["$defs"]["PlanChange"]["properties"]
        change["kind"]["enum"] = ["move", "drop"]
        del change["to_person_id"]
        return schema


NOT_ALLOWED = (
    "\n\nYour previous counter_changes had a change that is not allowed. Only move or drop "
    "events listed under commitments, never the event you are asked to cover unless it is listed."
)


def _allowed(change: PlanChange, own_ids: set[str]) -> bool:
    return change.kind in ("move", "drop") and change.commitment_id in own_ids


def _settle_confirmation(reply, request, person_id):
    """Round 3 asks for yes or no on a whole plan. A plan that only takes commitments off this
    person, or a "counter" that offers nothing new, is a yes."""
    if request.round != 3 or reply.decision == "ACCEPT":
        return reply
    changes = json.loads(request.context.get("plan_changes", "[]"))
    handed_away = bool(changes) and all(
        c.get("kind") == "reassign" and c.get("to_person_id") not in (None, person_id)
        for c in changes
    )
    empty_counter = reply.decision == "COUNTER" and not reply.counter_changes
    if handed_away or empty_counter:
        return reply.model_copy(
            update={
                "decision": "ACCEPT",
                "public_text": NEUTRAL_TEXT["ACCEPT"],
                "counter_changes": [],
            }
        )
    return reply


def _with_own_alternative(reply, request, commitments, constraints):
    """A yes to "can you adjust this?" names no change from a live model; fill it from this
    person's own store: the first private alternative of the asked commitment, if it may move."""
    if request.round != 2 or reply.decision == "REJECT" or reply.counter_changes:
        return reply
    asked = next((c for c in commitments if c["id"] == request.commitment_id), None)
    rule = asked and next((r for r in constraints if r["commitment_uid"] == asked["uid"]), None)
    if not rule or rule.get("flexibility") != "movable":
        return reply
    alternatives = json.loads(rule.get("alternatives_json") or "[]")
    if not alternatives:
        return reply
    choice = alternatives[0]
    original = datetime.fromisoformat(str(asked["start"]))
    day = date.fromisoformat(str(choice.get("date", original.date())))
    start = datetime.combine(day, time.fromisoformat(choice["start"]), original.tzinfo)
    end = datetime.combine(day, time.fromisoformat(choice["end"]), original.tzinfo)
    move = PlanChange(kind="move", commitment_id=asked["id"], new_start=start, new_end=end)
    return reply.model_copy(
        update={
            "decision": "COUNTER",
            "public_text": f"I can do {start:%H:%M} to {end:%H:%M} instead.",
            "counter_changes": [move],
        }
    )


class PersonAgent:
    def __init__(self, person_id, private, household, llm):
        self.person_id = person_id
        self._private = private
        self._household = household
        self._llm = llm

    async def read_private(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Read this person's store through the actor's classification guard."""
        return await self._private.read(cypher, params, limit=50)

    async def _ask_model(self, user: str) -> AgentReply:
        try:
            raw = await self._llm.complete_json(
                purpose="person_reply",
                system=load_prompt("person_reply"),
                user=user,
                schema=HelperReply,
                agent=self.person_id,
            )
            return AgentReply.model_validate(
                raw.model_dump() if isinstance(raw, HelperReply) else raw
            )
        except (ValidationError, LLMOutputError):
            raise LLMOutputError("Invalid person agent reply") from None

    async def handle(self, request: AgentRequest) -> AgentReply:
        asked = await self._household.read(
            "MATCH (c:Commitment {id: $id}) RETURN c.start AS start, c.end AS end LIMIT 1",
            {"id": request.commitment_id},
            limit=1,
        )
        if not asked:
            raise ValueError("unknown commitment")
        start, end = (asked[0][field] for field in ("start", "end"))
        if isinstance(start, str):
            start = datetime.fromisoformat(start)
        if isinstance(end, str):
            end = datetime.fromisoformat(end)
        window = timedelta(minutes=RELEVANT_WINDOW_MINUTES)
        commitments = await self._household.read(
            "MATCH (c:Commitment {owner_id: $person_id}) "
            "WHERE c.start < datetime($to) AND c.end > datetime($from) "
            "OPTIONAL MATCH (c)-[:AT]->(l:Location) "
            "RETURN c.uid AS uid, c.id AS id, c.title AS title, "
            "c.start AS start, c.end AS end, l.name AS location "
            "ORDER BY CASE WHEN c.id = $asked_id THEN 0 ELSE 1 END LIMIT 50",
            {
                "person_id": self.person_id,
                "from": (start - window).isoformat(),
                "to": (end + window).isoformat(),
                "asked_id": request.commitment_id,
            },
            limit=50,
        )
        constraints = await self.read_private(
            "MATCH (c:Constraint) WHERE c.commitment_uid IN $uids "
            "RETURN c.commitment_uid AS commitment_uid, "
            "c.flexibility AS flexibility, c.alternatives_json AS alternatives_json, "
            "c.private_text AS private_text LIMIT 50",
            {"uids": [row["uid"] for row in commitments]},
        )
        preferences = await self.read_private(
            "MATCH (p:Preference) RETURN p.id AS id, p.text AS text, p.weight AS weight "
            f"ORDER BY p.weight DESC LIMIT {MAX_PREFERENCES}"
        )
        limits = await self.read_private(
            "MATCH (l:Limit) RETURN l.id AS id, l.text AS text, l.kind AS kind "
            f"ORDER BY l.id LIMIT {MAX_LIMITS}"
        )
        memories = await self.read_private(
            "MATCH (m:Memory) WHERE m.ts >= datetime($cutoff) "
            f"RETURN m.ts AS ts, m.text AS text ORDER BY m.ts DESC LIMIT {MAX_MEMORIES}",
            {"cutoff": (datetime.now(UTC) - timedelta(days=MEMORY_DAYS)).isoformat()},
        )
        for row in memories:
            row["ts"] = row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"])
        for row in commitments:
            row["title"] = _prompt_title(row["title"])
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
        user = "\n".join(parts)
        own_ids = {row["id"] for row in commitments}
        reply = await self._ask_model(user)
        left_out = []
        if not all(_allowed(c, own_ids) for c in reply.counter_changes):
            reply = await self._ask_model(user + NOT_ALLOWED)
            kept = [c for c in reply.counter_changes if _allowed(c, own_ids)]
            left_out = [c for c in reply.counter_changes if c not in kept]
            reply = reply.model_copy(update={"counter_changes": kept})
        reply = _with_own_alternative(reply, request, commitments, constraints)
        reply = _settle_confirmation(reply, request, self.person_id)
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

        # A change that was left out still counts: the words around it may repeat what it held.
        public_strings = tuple(
            strings([reply.model_dump(mode="json"), *(c.model_dump(mode="json") for c in left_out)])
        )
        secrets, times = _private_texts(constraints, preferences, limits, memories)

        def leaks(values):
            values = tuple(values)
            return any(_discloses(secret, text) for secret in secrets for text in values)

        if leaks(public_strings):
            return reply.model_copy(
                update={
                    "public_text": NEUTRAL_TEXT[reply.decision],
                    "counter_changes": [
                        change
                        for change in reply.counter_changes
                        if not leaks(strings(change.model_dump(mode="json")))
                    ],
                }
            )
        # An alternative time may be named when the agent counters (that is the offer) or when
        # the request already carried it; anywhere else it reveals a private alternative.
        if reply.decision != "COUNTER":
            known = json.dumps(request.model_dump(mode="json"), ensure_ascii=False)
            if any(
                moment in reply.public_text for moment in times if moment and moment not in known
            ):
                return reply.model_copy(update={"public_text": NEUTRAL_TEXT[reply.decision]})
        return reply
