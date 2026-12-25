"""Find a disruption's commitment using vector search and graph context."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from ..planning.models import CommitmentChange, DisruptionMatch
from ..planning.provenance import reported_by
from .dayword import DAYS_AHEAD, MOVE, event_day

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
UNION MATCH (a:Commitment)-[:FOR]->(p:Person) MATCH (a)-[:DEPENDS_ON]->(c:Commitment)
RETURN c.id AS id, p.id AS person
"""
COVER_EDGES = """
MATCH (c:Commitment {id: $id})
OPTIONAL MATCH (c)-[:FOR]->(f:Person)
OPTIONAL MATCH (c)-[q:REQUIRES]->(r:Person)
OPTIONAL MATCH (d:Commitment)-[:DEPENDS_ON]->(c)
OPTIONAL MATCH (c)-[:DEPENDS_ON]->(s:Commitment)
RETURN f.id AS for_id, r.id AS required, q.capability AS capability, d.id AS dependent, s.id AS support,
       s.owner_id AS support_owner
"""
CANNOT = re.compile(
    r"\b(?:can'?t|cannot|can not|won'?t be able to|unable to|not able to|couldn'?t make it"
    r"|(?:someone|somebody) else (?:needs|has) to|can (?:someone|somebody))\b",
    re.IGNORECASE,
)
CALLED_OFF = re.compile(
    r"\bcancel(?:s|l?ed|l?ing)?\b|\bis off\b|\bcalled off\b|\bno school\b"
    r"|(?:isn'?t|is not) happening",
    re.IGNORECASE,
)


def says_cannot(text: str) -> bool:
    """The words of someone who cannot do an event, as opposed to it not happening."""
    text = clean_text(text).replace("\u2019", "'")
    return bool(CANNOT.search(text)) and not (CALLED_OFF.search(text) or MOVE.search(text))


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


def _named(people: list[dict], text: str) -> set[str]:
    return {
        p["id"]
        for p in people
        if re.search(r"(?<!\w)" + re.escape(p["name"]) + r"(?!\w)", text, re.IGNORECASE)
    }


async def _theirs(household, rows: list[dict], named: set[str]) -> list[dict]:
    """The rows the named people own or attend, or that are for them."""
    linked = {r["id"] for r in await household.read(PLAN_PEOPLE) if r["person"] in named}
    return [r for r in rows if r["owner_id"] in named or r["id"] in linked]


async def _scope(household, text: str, reporter: str | None) -> tuple[list[dict], set[str], list]:
    """The plans a message can be about (the named people's, else the reporter's, else all),
    who it names, and everyone."""
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    named = _named(people, text)
    rows = await household.read(DAY_TITLES, {"owner": None})
    if named:
        rows = await _theirs(household, rows, named)
    elif reporter:
        rows = [r for r in rows if r["owner_id"] == reporter]
    return rows, named, people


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
    rows, _named_people, people = await _scope(household, text, reporter or reported_by.get())
    words = _plan_terms(text) - _terms(" ".join(p["name"] for p in people))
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
    terms = _plan_terms(text)
    reporter = reporter if reporter is not None else reported_by.get()
    rows, named, _people = await _scope(household, text, reporter)
    if not named and reporter is None:
        return
    candidates = [r for r in rows if _datetime(r["start"]).date() == day]
    if candidates and not any(terms & _terms(r["title"]) for r in candidates):
        asker = reporter or min(named)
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
    named = _named(people, text)
    linked = {r["id"] for r in await _theirs(household, await visible_plans(household, day), named)}

    def rank(row):
        if words & _terms(row["title"]):
            return 0
        if row["owner_id"] == asker:
            return 1
        return 2 if row["id"] in linked else None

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
    if says_cannot(text):
        cover = await _cover(household, text, hit, reporter or reported_by.get())
        if cover is not None:
            hit, dropper = cover
            return _match(hit, CommitmentChange(kind="cover"), dropper)
    match = await _read_change(llm, text, hit)
    if match.change.kind == "cover":  # words the rule missed
        cover = await _cover(household, text, hit, reporter or reported_by.get())
        if cover is None:
            raise NoMatch("say what changed, for example: it is cancelled")
        return _match(cover[0], match.change, cover[1])
    return match


async def _cover(household, text: str, hit: dict, reporter: str | None) -> tuple[dict, str] | None:
    """The event someone else has to take and who drops out, or None when nobody else needs it.

    The one who drops out is the reporter if they hold the event, else who the message names,
    else its owner. Naming an appointment someone else owns hands over the drive to it.
    """
    edges = await household.read(COVER_EDGES, {"id": hit["id"]})
    for_ids = {e["for_id"] for e in edges} - {None}
    holders = {hit["owner_id"], *(e["required"] for e in edges)} - {None}
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    owner = hit["owner_id"]
    named = _named(people, text) - for_ids
    if reporter in holders:
        dropper = reporter
    elif named & holders - {owner}:
        dropper = min(named & holders - {owner})
    elif named <= {owner} and reporter in {e["support_owner"] for e in edges} - {None}:
        dropper = reporter  # their own drive to it
    elif named and owner not in named:
        dropper = min(named)
    else:
        dropper = hit["owner_id"]
    if dropper != hit["owner_id"]:
        drive = next((e["support"] for e in edges if e["support_owner"] == dropper), None)
        if drive is not None:
            rows = await household.read(DAY_TITLES, {"owner": dropper})
            support = next(r for r in rows if r["id"] == drive)
            return {**support, "score": hit["score"]}, dropper
    needed = for_ids or any(e["required"] or e["dependent"] for e in edges)
    if not needed or dropper in for_ids or dropper not in holders:
        return None  # their own event: whether it still happens is the model's to read
    return hit, dropper


def _match(hit: dict, change: CommitmentChange, dropper: str | None = None) -> DisruptionMatch:
    return DisruptionMatch(
        commitment_id=hit["id"],
        title=hit["title"],
        owner_id=hit["owner_id"],
        score=hit["score"],
        change=change,
        dropped_person=dropper,
    )


async def _best_match(household, embedder, text, *, day, reporter) -> dict:
    terms = _plan_terms(text)
    if not terms:
        raise NoMatch("describe the change in words, for example: Sarah's meeting runs till 18:30")
    await check_hash_match(household, embedder, text, day=day, reporter=reporter)
    reporter = reporter if reporter is not None else reported_by.get()
    rows, named, people = await _scope(household, text, reporter)
    candidates = {r["id"]: {**r, "score": 0.0} for r in rows if _datetime(r["start"]).date() == day}
    q = embedder.embed([text])[0]
    if named or reporter:
        hits = []
        for owner in sorted({r["owner_id"] for r in candidates.values()}):
            hits += await household.read(SEARCH_OWNER, {"q": q, "owner": owner})
        hits.sort(key=lambda r: -r["score"])
    else:
        hits = await household.read(SEARCH_ALL, {"q": q})
    vector_rank = {}
    for row in hits:
        if row["id"] in candidates:
            vector_rank[row["id"]] = len(vector_rank)
            candidates[row["id"]]["score"] = row["score"]
    shared = {cid: terms & _terms(c["title"]) for cid, c in candidates.items()}
    if not named and not reporter and not any(shared.values()):
        # Embeddings rank any text against every title, junk included, so an
        # unnamed request must share a word with an event title to count.
        raise NoMatch("name the person or the event that changed")
    names = _terms(" ".join(p["name"] for p in people))

    def rank(cid: str):
        """Shared title words first (names aside), then how much of the title they are,
        then the named person's own, then a shared name, then the vector rank."""
        title = _terms(candidates[cid]["title"]) - names
        words = terms & title
        return (
            -len(words),
            -(len(words) / len(title) if title else 0),
            candidates[cid]["owner_id"] not in named,
            -len(shared[cid]),
            vector_rank.get(cid, len(candidates)),
        )

    ranked = sorted((c for c in candidates if c in vector_rank or shared[c]), key=rank)
    if not ranked:
        raise NoMatch(f"no matching commitment on {day.isoformat()}")
    return candidates[ranked[0]]


def _complete(change: CommitmentChange, start: datetime, end: datetime) -> CommitmentChange:
    """Fill what a model left out of a change, or refuse it when it names no usable time."""
    if change.kind in ("cancel", "cover"):
        return CommitmentChange(kind=change.kind)
    new_start, new_end = change.new_start, change.new_end
    if change.kind == "extend":
        if new_end is not None and new_end > start:
            return CommitmentChange(kind="extend", new_end=new_end)
        if new_start is None:
            raise NoMatch("say the new time, for example: runs till 18:30")
    elif new_start is None and new_end is None:
        raise NoMatch("say the new time, for example: moved to 16:30")
    new_start = new_start or new_end - (end - start)
    if new_end is None or new_end <= new_start:
        new_end = new_start + (end - start)
    return CommitmentChange(kind="move", new_start=new_start, new_end=new_end)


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
    return _match(hit, _complete(result, start, end))
