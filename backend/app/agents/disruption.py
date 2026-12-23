"""Find a disruption's commitment using vector search and graph context."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from ..planning.models import CommitmentChange, DisruptionMatch
from ..planning.provenance import reported_by
from .dayword import DAYS_AHEAD, event_day

if TYPE_CHECKING:
    from ..embed.embedder import Embedder
    from ..graph.actor import StoreActor
    from ..llm.client import LLM

SEARCH_ALL = """
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q LIMIT 50) SCORE AS score
OPTIONAL MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location, score
ORDER BY score DESC
"""
SEARCH_OWNER = """
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q WHERE c.owner_id = $owner LIMIT 50) SCORE AS score
OPTIONAL MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location, score
ORDER BY score DESC
"""

DAY_TITLES = """
MATCH (c:Commitment)
OPTIONAL MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
WHERE $owner IS NULL OR c.owner_id = $owner
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location,
       c.visibility AS visibility, c.title_sealed AS title_sealed
"""
PLAN_PEOPLE = """
MATCH (c:Commitment)-[:FOR]->(p:Person) RETURN c.id AS id, p.id AS person
UNION MATCH (p:Person)-[:ATTENDS]->(c:Commitment) RETURN c.id AS id, p.id AS person
"""
LINK = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)\S*", re.IGNORECASE)
STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "today",
        "tomorrow",
        "till",
        "until",
        "running",
        "runs",
        "run",
        "late",
        "will",
        "can",
        "cant",
        "can't",
        "not",
        "has",
        "have",
        "had",
        "are",
        "was",
        "were",
        "is",
        "its",
        "it's",
    ]
)
# Reciprocal rank fusion constant (Cormack et al. 2009); it damps the top ranks.
RRF_K = 60


CLOCK = re.compile(
    r"(?<!\d)([01]?\d|2[0-3]):[0-5]\d(?!\d)(?:\s?[ap]m\b)?|(?<!\d)(1[0-2]|0?[1-9])\s?(am|pm)\b",
    re.IGNORECASE,
)


class NoMatch(ValueError):
    """No matching commitment on the requested day."""


TOO_FAR = "I can only plan the next 7 days. Tell me again closer to the day."


class TooFar(NoMatch):
    """The message names a day that cannot be planned yet."""


def clean_text(text: str) -> str:
    """Drop links and control characters; a link names no commitment and should not reach the LLM."""
    text = LINK.sub(" ", text)
    # Line breaks and tabs count as control characters but separate words, so they stay.
    text = "".join(ch for ch in text if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(text.split())


def has_words(text: str) -> bool:
    """True when the text still says something after links and symbols are removed."""
    return bool(_terms(clean_text(text)))


def has_clock_time(text: str) -> bool:
    """Recognise a clock time after removing links and control characters."""
    return bool(CLOCK.search(clean_text(text)))


def is_bare_time(text: str) -> bool:
    """A clock time and no other word, in any script."""
    rest, found = CLOCK.subn("", clean_text(text))
    return bool(found) and not any(ch.isalpha() for ch in rest)


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return {w.removesuffix("s") for w in words if len(w) >= 3 and w not in STOPWORDS}


def _datetime(value: datetime | str) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def _plan_terms(text: str) -> set[str]:
    joined = re.sub(
        r"\bpick(?:s|ed|ing)?[\s-]+up\b", "pickup", clean_text(text), flags=re.IGNORECASE
    )
    return _terms(joined)


async def fix_day(household, text: str, *, today: date, reporter: str | None = None) -> date:
    """The day a message is about.

    A day word gives that day (``TooFar`` outside the next 7). Without one: today, unless no
    plan of today shares a title word with the message and a later day's plan does. The plans
    looked at are the named person's, else the reporter's, else everyone's.
    """
    event = event_day(clean_text(text), today)
    if event.too_far:
        raise TooFar(TOO_FAR)
    if event.day:
        return event.day
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    words = _plan_terms(text) - _terms(" ".join(p["name"] for p in people))
    named = {
        p["id"]
        for p in people
        if re.search(r"(?<!\w)" + re.escape(p["name"]) + r"(?!\w)", text, re.IGNORECASE)
    }
    rows = await household.read(DAY_TITLES, {"owner": None})
    reporter = reporter or reported_by.get()
    if named:
        linked = {r["id"] for r in await household.read(PLAN_PEOPLE) if r["person"] in named}
        rows = [r for r in rows if r["owner_id"] in named or r["id"] in linked]
    elif reporter:
        rows = [r for r in rows if r["owner_id"] == reporter]
    days = {
        _datetime(r["start"]).date()
        for r in rows
        if r["visibility"] != "busy_only" and not r["title_sealed"] and words & _terms(r["title"])
    }
    if today in days:
        return today
    return min((d for d in days if 0 < (d - today).days <= DAYS_AHEAD), default=today)


async def check_hash_match(household, embedder, text, *, day, reporter=None, now=None):
    """Reject an ungrounded hash match before a run is started."""
    if embedder.semantic:
        return
    text = clean_text(text)
    terms = _terms(text)
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    owner = next(
        (
            person["id"]
            for person in people
            if re.search(r"(?<!\w)" + re.escape(person["name"]) + r"(?!\w)", text, re.IGNORECASE)
        ),
        None,
    )
    if owner is None:
        owner = reporter if reporter is not None else reported_by.get()
    if owner is None:
        return
    rows = await household.read(DAY_TITLES, {"owner": owner})
    candidates = [r for r in rows if _datetime(r["start"]).date() == day]
    if candidates and not any(terms & _terms(r["title"]) for r in candidates):
        asker = reporter or reported_by.get() or owner
        raise NoMatch(await which_plan_question(household, asker, day=day, text=text, now=now))


async def visible_plans(household, day: date, *, days: int = 1) -> list[dict]:
    """The plans of ``days`` days that may be named: busy-only and sealed titles stay out."""
    rows = await household.read(DAY_TITLES, {"owner": None})
    return sorted(
        (
            r
            for r in rows
            if day <= _datetime(r["start"]).date() < day + timedelta(days=days)
            and r["visibility"] != "busy_only"
            and not r["title_sealed"]
        ),
        key=lambda r: (_datetime(r["start"]), r["id"]),
    )


async def plan_choices(
    household, asker: str, *, day: date, text: str = "", now: datetime | None = None
) -> list[dict]:
    """At most five plans of ``day`` a message may be about, as ``{"id", "title", "when"}``.

    ``when`` is set when the plan is not on ``now``'s day.

    First those sharing a title word with it, then the asker's own, then plans for or
    attended by a person it names.
    """
    from ..thread import day_time

    words = _plan_terms(text)
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    named = {p["id"] for p in people if _terms(p["name"]) & words}
    linked = {r["id"] for r in await household.read(PLAN_PEOPLE) if r["person"] in named}

    def rank(row):
        if words & _terms(row["title"]):
            return 0
        if row["owner_id"] == asker:
            return 1
        return 2 if row["id"] in linked or row["owner_id"] in named else None

    ranked = [(rank(r), r) for r in await visible_plans(household, day)]
    ranked = sorted((pair for pair in ranked if pair[0] is not None), key=lambda pair: pair[0])
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "when": day_time(_datetime(r["start"]), now)
            if now and _datetime(r["start"]).date() != now.date()
            else None,
        }
        for _, r in ranked[:5]
    ]


async def which_plan_question(
    household, asker: str, *, day: date, text: str = "", now: datetime | None = None
) -> str:
    """The question that names the plans ``plan_choices`` offers."""
    titles = [
        f"{c['title']}, {c['when']}" if c["when"] else c["title"]
        for c in await plan_choices(household, asker, day=day, text=text, now=now)
    ]
    return "Which plan changed: " + ", ".join(titles) + "?" if titles else "Which plan changed?"


async def match_disruption(
    household: StoreActor,
    embedder: Embedder,
    llm: LLM,
    text: str,
    *,
    day: date,
    reporter: str | None = None,
    about: str | None = None,
) -> DisruptionMatch:
    """Find the commitment a message is about. A message that names nobody is about its reporter.

    ``reporter`` defaults to the person who posted the run (the ``reported_by`` context), so
    "my meeting runs late" in the family thread searches the reporter's own commitments.
    """
    text = clean_text(text)
    if about is None:
        hit = await _best_match(household, embedder, text, day=day, reporter=reporter)
    else:  # the sender picked the plan; only the change is read from the text
        rows = await household.read(DAY_TITLES, {"owner": None})
        hit = next(
            (r for r in rows if r["id"] == about and _datetime(r["start"]).date() == day), None
        )
        if hit is None:
            raise NoMatch(f"no matching commitment on {day.isoformat()}")
        hit = {**hit, "score": 1.0}
    return await _read_change(llm, text, hit)


async def _best_match(household, embedder, text, *, day, reporter) -> dict:
    terms = _terms(text)
    if not terms:
        raise NoMatch("describe the change in words, for example: Sarah's meeting runs till 18:30")
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    owner = next(
        (
            person["id"]
            for person in people
            if re.search(r"(?<!\w)" + re.escape(person["name"]) + r"(?!\w)", text, re.IGNORECASE)
        ),
        None,
    )
    if owner is None:
        owner = reporter if reporter is not None else reported_by.get()
    await check_hash_match(household, embedder, text, day=day, reporter=reporter)
    params = {"q": embedder.embed([text])[0]}
    if owner is not None:
        params["owner"] = owner
    hits = await household.read(SEARCH_OWNER if owner is not None else SEARCH_ALL, params)
    rows = await household.read(DAY_TITLES, {"owner": owner})
    candidates = {r["id"]: {**r, "score": 0.0} for r in rows if _datetime(r["start"]).date() == day}
    vector_rank = {}
    for row in hits:
        if row["id"] in candidates:
            vector_rank[row["id"]] = len(vector_rank) + 1
            candidates[row["id"]]["score"] = row["score"]
    overlap = {cid: len(terms & _terms(c["title"])) for cid, c in candidates.items()}
    if owner is None and not any(overlap.values()):
        # Embeddings rank any text against every title, junk included, so an
        # unnamed request must share a word with an event title to count.
        raise NoMatch("name the person or the event that changed")
    keyword_order = sorted(
        (cid for cid in candidates if overlap[cid]), key=lambda cid: -overlap[cid]
    )
    keyword_rank = {cid: rank for rank, cid in enumerate(keyword_order, start=1)}

    def fused(cid: str) -> float:
        return sum(
            1 / (RRF_K + ranks[cid]) for ranks in (vector_rank, keyword_rank) if cid in ranks
        )

    ranked = sorted((cid for cid in candidates if fused(cid) > 0), key=fused, reverse=True)
    if not ranked:
        raise NoMatch(f"no matching commitment on {day.isoformat()}")
    return candidates[ranked[0]]


async def _read_change(llm, text: str, hit: dict) -> DisruptionMatch:
    start, end = _datetime(hit["start"]), _datetime(hit["end"])
    user = (
        f"Disruption: {text}\nCommitment: {hit['title']}\nPerson: {hit['person']}\n"
        f"Location: {hit['location'] or 'no place set'}\nStart: {start.isoformat()}\nEnd: {end.isoformat()}"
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
