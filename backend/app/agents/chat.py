"""Sort family messages and answer questions from the household graph only."""

import json
import re
from datetime import date, datetime, time, timedelta
from typing import Literal

import relate
from pydantic import BaseModel, ConfigDict, Field

from ..graph.actor import LimitRequired, ReadOnlyViolation
from ..graph.redact import strip_vectors
from ..llm.client import load_prompt
from ..planning.provenance import WHY_REJECTED_QUERY, why_not
from .dayword import event_day
from .disruption import TOO_FAR, TooFar, _terms, clean_text, fix_day, has_clock_time

DEMO_DAY = date(2026, 12, 15)
REFUSAL = "I can't answer that one."
HELP = "I can answer: why not a person, who is doing something, your day, who has covered most."
# The question shapes answered from the graph alone; loose, for a message that names wegotchu.
WHY = re.compile(r"\bwhy\s+(?:not|didn't)\s+(.+?)[?.!]*$")
WHO = re.compile(
    r"\bwho\s+(?:(?:is\s+)?(?:picking\s+up|driving|doing|taking)|has(?!\s+covered)|does|takes)\b"
)
MY_DAY = re.compile(r"\bmy (?:day|schedule)\b")
FAIR = re.compile(r"\bwho\s+(?:has\s+)?covered\s+(?:the\s+)?most\b|\bfair")
# Without the name the whole message has to be the question, or it is a remark for the family.
WHOLE_QUESTION = re.compile(
    r"(?:(?:what(?:'?s| is)|show(?: me)?) my (?:day|schedule)"
    r"(?: (?:today|tonight|tomorrow|(?:on )?(?:this |next )?"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|on [0-9a-z ]{4,16}))?"
    r"|who (?:has )?covered (?:the )?most|is (?:this|it) fair"
    r"|why not \S+|why didn't \S+ (?:take|do|get)\b[^.!?]*)[?.!]*"
)
# This one also needs a word from a plan's title.
WHOLE_WHO = re.compile(
    r"who(?: has| takes|(?:'s| is) (?:doing|driving|picking up|taking)) [^.!?]+[?.!]*"
)
NAMED = re.compile(r"\bwegotchu\b")
CALL = re.compile(r"@?\bwegotchu\b[,:]?", re.IGNORECASE)
CHANGE_WORDS = re.compile(
    r"\b(?:late|till|until|cancel(?:s|l?ed|l?ing)?|can't|cannot|won't\s+mak(?:e|es|ing)|sick|ill"
    r"|fever|hospital|mov(?:e|es|ed|ing)|(?:postpon|reschedul)(?:e|es|ed|ing)|delay(?:s|ed|ing)?"
    r"|stuck|traffic|running|overr(?:un|uns|an|unning)|early|swap(?:s|ped|ping)?|instead"
    r"|pick(?:s|ed|ing)?[\s-]?up|pickups|drop(?:s|ped|ping)?[\s-]?off|collect(?:s|ed|ing)?"
    r"|cover(?:s|ed|ing)?)\b"
)
PLAN_WORDS_QUERY = """
MATCH (c:Commitment)
WHERE date(c.start) >= date($day) AND date(c.start) <= date($last)
  AND coalesce(c.visibility, 'shared') <> 'busy_only'
RETURN DISTINCT c.title AS title
"""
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
    # False when there is nothing to tell, so the message can go to the family instead.
    found: bool = Field(default=True, exclude=True)


def _normal(text):
    return text.casefold().replace("\u2019", "'")


def without_name(text: str) -> str:
    """The message as wegotchu reads it once it has been called."""
    return " ".join(CALL.sub(" ", text).split())


def _one_word_pickup(text):
    return re.sub(r"\bpicking\s+up\b", "pickup", text, flags=re.IGNORECASE)


def graph_question(text: str) -> bool:
    """Whether a message that called wegotchu holds a question the graph answers alone."""
    lowered = _normal(clean_text(text))
    return any(shape.search(lowered) for shape in (WHY, WHO, MY_DAY, FAIR))


def chat_route(text: str, plan_words: set[str]) -> Literal["called", "answer", "offer", "chat"]:
    """Where a family message goes, without AI.

    called: it names wegotchu. answer: a graph question. offer: perhaps a change, so the
    family gets it and the sender is offered a fix. chat: only the family.
    """
    lowered = _normal(clean_text(text))
    if NAMED.search(lowered):
        return "called"
    if WHOLE_QUESTION.fullmatch(lowered) or (
        WHOLE_WHO.fullmatch(lowered) and _terms(_one_word_pickup(lowered)) & plan_words
    ):
        return "answer"
    if has_clock_time(text) or CHANGE_WORDS.search(lowered) or _terms(lowered) & plan_words:
        return "offer"
    return "chat"


async def plan_words(household, day: date) -> set[str]:
    """Distinctive words of the titles from today to a week ahead; busy-only titles stay out.

    So do people's names: "Thanks Sophie!" and "who has Sophie's jacket?" are family talk.
    """
    rows = await household.read(
        PLAN_WORDS_QUERY,
        {"day": day.isoformat(), "last": (day + timedelta(days=7)).isoformat()},
    )
    people = await household.read("MATCH (p:Person) RETURN p.name AS name LIMIT 50")
    names = _terms(" ".join(str(p["name"]) for p in people))
    return _terms(" ".join(str(r["title"]) for r in rows)) - names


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


async def answer_question(
    text, member, household, llm, embedder, *, day=DEMO_DAY, now=None
) -> Answer:
    """``day`` is the household's today; a question may name another of the next seven."""
    from ..thread import day_time

    def titled(row):
        start = str(row["start"])
        if start[:10] == day.isoformat():
            return str(row["title"])
        at = datetime.fromisoformat(start)
        return f"{row['title']}, {day_time(at, datetime.combine(day, time.min, at.tzinfo))}"

    text = clean_text(text)  # the same text chat_route read
    lowered = _normal(text)
    why = WHY.search(lowered)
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
            answer = await why_not(household, runs[0]["id"], person["id"], now=now)
            return Answer(
                text=answer.path_text,
                cypher=WHY_REJECTED_QUERY,
                rows=_public_rows(answer.rows),
                found=bool(answer.rows),
            )
        return Answer(text="There is no matching household decision yet.", found=False)
    if WHO.search(lowered):
        query_text = _one_word_pickup(text)
        try:
            asked = await fix_day(household, query_text, today=day)
        except TooFar:
            return Answer(text=TOO_FAR)
        # Search the same commitment vector index as disruption matching, then
        # traverse REQUIRES/FOR. A dependent's name is not an owner filter.
        hits = await household.read(
            WHO_QUERY, {"q": embedder.embed([query_text])[0]}, max_limit=50, timeout_ms=2000
        )
        terms = _terms(query_text)
        candidates = [r for r in hits if str(r["start"])[:10] == asked.isoformat()]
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
                text=f"{hit['person']} is doing {titled(hit)}.",
                cypher=WHO_QUERY,
                rows=_public_rows([hit]),
            )
        return Answer(text="I couldn't find that commitment.", cypher=WHO_QUERY, found=False)
    if MY_DAY.search(lowered):
        event = event_day(text, day)
        if event.too_far:
            return Answer(text=TOO_FAR)
        rows = await household.read(
            DAY_QUERY,
            {"person": member.person_id, "day": (event.day or day).isoformat()},
            max_limit=50,
            timeout_ms=2000,
        )
        return Answer(
            text="Your day: " + ("; ".join(titled(r) for r in rows) or "no commitments."),
            cypher=DAY_QUERY,
            rows=_public_rows(rows),
            found=bool(rows),
        )
    if FAIR.search(lowered):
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
            found=bool(rows),
        )
    if llm is None or llm.provider == "mock":
        return Answer(text=HELP, found=False)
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
        return Answer(text=REFUSAL, found=False)
    public = _public_rows(strip_vectors(rows)[0])
    return Answer(
        text=json.dumps(public, ensure_ascii=False) if public else "No matching household records.",
        cypher=cypher,
        rows=public,
        found=bool(public),
    )
