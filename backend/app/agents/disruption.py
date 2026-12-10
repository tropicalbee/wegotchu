"""Find a disruption's commitment using vector search and graph context."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import TYPE_CHECKING

from ..planning.models import CommitmentChange, DisruptionMatch

if TYPE_CHECKING:
    from ..embed.embedder import Embedder
    from ..graph.actor import StoreActor
    from ..llm.client import LLM

SEARCH_ALL = """
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q LIMIT 5) SCORE AS score
MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location, score
ORDER BY score DESC
"""
SEARCH_OWNER = """
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q WHERE c.owner_id = $owner LIMIT 5) SCORE AS score
MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location, score
ORDER BY score DESC
"""


class NoMatch(ValueError):
    """No matching commitment on the requested day."""


def _datetime(value: datetime | str) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


async def match_disruption(
    household: StoreActor, embedder: Embedder, llm: LLM, text: str, *, day: date
) -> DisruptionMatch:
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    owner = next(
        (
            person["id"]
            for person in people
            if re.search(r"(?<!\w)" + re.escape(person["name"]) + r"(?!\w)", text, re.IGNORECASE)
        ),
        None,
    )
    params = {"q": embedder.embed([text])[0]}
    if owner is not None:
        params["owner"] = owner
    hits = await household.read(SEARCH_OWNER if owner is not None else SEARCH_ALL, params)
    hit = next((row for row in hits if _datetime(row["start"]).date() == day), None)
    if hit is None:
        raise NoMatch(f"no matching commitment on {day.isoformat()}")
    start, end = _datetime(hit["start"]), _datetime(hit["end"])
    user = (
        f"Disruption: {text}\nCommitment: {hit['title']}\nPerson: {hit['person']}\n"
        f"Location: {hit['location']}\nStart: {start.isoformat()}\nEnd: {end.isoformat()}"
    )
    result = await llm.complete_json(
        purpose="parse_disruption",
        system="Return the change with timezone-aware ISO datetimes; use the commitment date and timezone for times without a date.",
        user=user,
        schema=CommitmentChange,
        agent="disruption",
    )
    if not isinstance(result, CommitmentChange):
        values = dict(result)
        for key in ("new_start", "new_end"):
            value = values.get(key)
            if isinstance(value, str) and re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?", value):
                values[key] = datetime.combine(
                    start.date(), time.fromisoformat(value), start.tzinfo
                )
        result = CommitmentChange.model_validate(values)
    return DisruptionMatch(
        commitment_id=hit["id"],
        title=hit["title"],
        owner_id=hit["owner_id"],
        score=hit["score"],
        change=result,
    )
