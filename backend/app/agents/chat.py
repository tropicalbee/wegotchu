"""Sort family messages and answer questions from the household graph only."""

import json
import re
from datetime import date
from typing import Literal

import relate
from pydantic import BaseModel, ConfigDict, Field

from ..graph.actor import LimitRequired, ReadOnlyViolation
from ..graph.redact import strip_vectors
from ..llm.client import load_prompt
from ..planning.provenance import WHY_REJECTED_QUERY, why_not
from .disruption import _terms

DEMO_DAY = date(2026, 12, 15)
REFUSAL = "I can't answer that one."
HELP = "I can answer: why not a person, who is doing something, your day, who has covered most."
WHO_QUERY = """
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q LIMIT 50) SCORE AS score
MATCH (c)-[:REQUIRES]->(p:Person)
OPTIONAL MATCH (c)-[:FOR]->(d:Person)
RETURN c.id AS commitment_id, c.title AS title, p.id AS person_id,
       p.name AS person, d.name AS dependent, c.start AS start, score
ORDER BY score DESC LIMIT 50
"""
DAY_QUERY = """
MATCH (c:Commitment {owner_id: $person})
WHERE date(c.start) = date($day)
RETURN c.id AS commitment_id, c.owner_id AS owner_id, c.title AS title,
       c.start AS start, c.end AS end ORDER BY c.start LIMIT 50
"""
FAIR_QUERY = """
MATCH (p:Person)-[c:COVERED_FOR]->()
WHERE c.date <= date($day)
RETURN p.id AS person_id, p.name AS person, count(c) AS covered,
       sum(c.cost * 2.0 ^ (-duration.inDays(c.date, date($day)).days / 14.0)) AS load
ORDER BY load DESC LIMIT 50
"""


class SortedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["change", "question", "other"]


class QueryAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cypher: str = Field(min_length=1, max_length=4000)


class Answer(BaseModel):
    text: str
    cypher: str | None = None
    rows: list[dict] = Field(default_factory=list, max_length=50)


async def sort_message(text, llm) -> Literal["change", "question", "other"]:
    if not any(ch.isalpha() for ch in text):
        return "other"
    response = await llm.complete_json(
        purpose="chat_sort",
        system=load_prompt("chat_sort"),
        user=text,
        schema=SortedMessage,
        agent="chat",
    )
    return SortedMessage.model_validate(response).kind


def _public_rows(rows):
    return json.loads(json.dumps(rows[:50], default=str))


async def answer_question(text, member, household, llm, embedder, *, day=DEMO_DAY) -> Answer:
    lowered = text.casefold().replace("’", "'")
    why = re.search(r"\bwhy\s+(?:not|didn't)\s+(.+?)[?.!]*$", lowered)
    if why:
        people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name LIMIT 50")
        person = next(
            (
                p
                for p in people
                if re.search(r"\b" + re.escape(p["name"].casefold()) + r"\b", why[1])
            ),
            None,
        )
        runs = await household.read(
            "MATCH (r:Run {mode: 'graph'}) RETURN r.id AS id ORDER BY r.started_at DESC LIMIT 1"
        )
        if person and runs:
            answer = await why_not(household, runs[0]["id"], person["id"])
            return Answer(
                text=answer.path_text, cypher=WHY_REJECTED_QUERY, rows=_public_rows(answer.rows)
            )
        return Answer(text="There is no matching household decision yet.")
    if re.search(
        r"\bwho\s+(?:(?:is\s+)?(?:picking\s+up|driving|doing|taking)|has|does|takes)\b", lowered
    ):
        query_text = re.sub(r"\bpicking\s+up\b", "pickup", text, flags=re.IGNORECASE)
        # Search the same commitment vector index as disruption matching, then
        # traverse REQUIRES/FOR. A dependent's name is not an owner filter.
        hits = await household.read(
            WHO_QUERY, {"q": embedder.embed([query_text])[0]}, max_limit=50, timeout_ms=2000
        )
        terms = _terms(query_text)
        candidates = [r for r in hits if str(r["start"])[:10] == day.isoformat()]
        candidates = [
            r for r in candidates if terms & _terms(r["title"] + " " + (r["dependent"] or ""))
        ]
        candidates.sort(
            key=lambda r: (
                len(terms & _terms(r["title"] + " " + (r["dependent"] or ""))),
                r["score"],
            ),
            reverse=True,
        )
        if candidates:
            hit = candidates[0]
            return Answer(
                text=f"{hit['person']} is doing {hit['title']}.",
                cypher=WHO_QUERY,
                rows=_public_rows([hit]),
            )
        return Answer(text="I couldn't find that commitment.", cypher=WHO_QUERY)
    if "my day" in lowered or "my schedule" in lowered:
        rows = await household.read(
            DAY_QUERY,
            {"person": member.person_id, "day": day.isoformat()},
            max_limit=50,
            timeout_ms=2000,
        )
        return Answer(
            text="Your day: " + ("; ".join(str(r["title"]) for r in rows) or "no commitments."),
            cypher=DAY_QUERY,
            rows=_public_rows(rows),
        )
    if re.search(r"\bwho\s+(?:has\s+)?covered\s+(?:the\s+)?most\b|\bfair", lowered):
        rows = await household.read(
            FAIR_QUERY, {"day": day.isoformat()}, max_limit=50, timeout_ms=2000
        )
        return Answer(
            text=(
                f"{rows[0]['person']} has covered most, with {rows[0]['covered']} covers."
                if rows
                else "There are no recorded covers yet."
            ),
            cypher=FAIR_QUERY,
            rows=_public_rows(rows),
        )
    if llm.provider == "mock":
        return Answer(text=HELP)
    query = await llm.complete_json(
        purpose="chat_answer",
        system=load_prompt("chat_answer"),
        user=text,
        schema=QueryAnswer,
        agent="chat",
    )
    cypher = QueryAnswer.model_validate(query).cypher
    try:
        rows = await household.read(cypher, limit=50, max_limit=50, timeout_ms=2000)
    except (LimitRequired, ReadOnlyViolation, relate.Error):
        return Answer(text=REFUSAL)
    public = _public_rows(strip_vectors(rows)[0])
    return Answer(
        text=json.dumps(public, ensure_ascii=False) if public else "No matching household records.",
        cypher=cypher,
        rows=public,
    )
