"""What a family message means, read once against the events of the next seven days.

A live model sees the shared events and picks one; fixed rules in code then keep its reading
safe. Without a live model (the practice model) the word matcher in ``disruption`` stands in.
"""

from __future__ import annotations

import itertools
import json
import re
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..llm.client import load_prompt
from ..planning.models import CommitmentChange, DisruptionMatch
from ..planning.provenance import reported_by
from .dayword import DAYS_AHEAD, event_day
from .disruption import (
    COVER_EDGES,
    DAY_TITLES,
    PLAN_PEOPLE,
    SEARCH_ALL,
    TOO_FAR,
    NoMatch,
    _complete,
    _cover,
    _datetime,
    _match,
    clean_text,
    fix_day,
    match_disruption,
    plan_choices,
    which_plan_question,
)

MAX_EVENTS = 60
WHAT_CHANGED = "What changed? Tell us the new time, or say it\u2019s cancelled."
CHOICES = (("cancel", "It\u2019s cancelled"), ("cover", "Someone else needs to do it"))
# A second reading by the model is no safety net: what somebody else needs is only called off
# when the message itself says so.
NOT_HAPPENING = re.compile(
    r"\b(?:cancel\w*|called off|is off|it'?s off|off today|closed|skip\w*|binned|scrapped"
    r"|no (?:school|class(?:es)?|lessons?|sessions?|practice|training|pick ?up)\b(?! from me)"
    r"|refus\w* to go"
    r"|(?:don'?t|doesn'?t|do not|does not|no longer) need\w*|not needed"
    r"|(?:not|isn'?t) happening)\b",
    re.IGNORECASE,
)
SICK = re.compile(r"\b(?:sick|ill|fever|unwell)\b", re.IGNORECASE)
# The writer, not the person it is for.
SICK_ME = re.compile(
    r"\bi(?:'m| am|'ve| have| feel| got|'ve got)\b[^.!?,;]*\b(?:sick|ill|fever|unwell)\b",
    re.IGNORECASE,
)
_CANNOT = (
    r"(?:(?:really|just|still|also|honestly|definitely)\s+)?"
    r"(?:can'?t|cannot|can not|won'?t be able to|will not be able to|(?:am )?(?:unable|not able) to)\b"
)
_JOB = r"\s+(?:do|take|drive|get|grab|pick|collect|fetch|bring|drop|cover|watch|mind)\b"
SOMEONE_ELSE = re.compile(rf"\bcan (?:someone|somebody|anyone){_JOB}", re.IGNORECASE)
# "I can't", also with the "I" left out at the start of a sentence, or after a comma when a job
# follows ("car broke, can't take him"); never "she can't" or "she is tired, can't go".
I_CANNOT = re.compile(
    rf"(?:(?:^|[.!?;:\n\u2013\u2014-])\s*|\b(?:i|sorry)\s+){_CANNOT}"
    r"(?!\s+(?:believe|remember|recall|wait|tell|think|say|see|find|help)\b)"
    rf"|,\s*{_CANNOT}{_JOB}|{SOMEONE_ELSE.pattern}",
    re.IGNORECASE,
)
AM_PM = re.compile(r"\d\s*[ap]\.?m\b", re.IGNORECASE)
PEOPLE = """
MATCH (p:Person)
OPTIONAL MATCH (p)-[:CARES_FOR]->(c:Person)
RETURN p.id AS id, p.name AS name, p.role AS role, p.is_dependent AS dependent,
       collect(c.name) AS cares_for
"""


def _off_by(word: str, target: str) -> int:
    """Letters to add, drop or change to turn one word into the other."""
    row = list(range(len(target) + 1))
    for i, a in enumerate(word, 1):
        last, row[0] = row[0], i
        for j, b in enumerate(target, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (a != b))
    return row[-1]


def says_off(text: str) -> bool:
    """Whether the message itself says it is not happening, however it is spelt."""
    said = text.replace("\u2019", "'").casefold()
    if NOT_HAPPENING.search(said):
        return True
    words = re.findall(r"[a-z]+", said)
    # "cancer" and "candle" are close too, so a misspelling keeps both c's and the l.
    if any(
        len(w) >= 6
        and w.count("c") >= 2
        and "l" in w
        and min(_off_by(w, t) for t in ("cancel", "cancelled", "canceled")) <= 2
        for w in words
    ):
        return True
    return any(
        first.startswith("ca") and _off_by(first, "called") <= 2 and second == "off"
        for first, second in itertools.pairwise(words)
    )


class Reading(BaseModel):
    """The model's strict answer."""

    model_config = ConfigDict(extra="forbid")

    message: Literal["change", "question", "other", "later_date"]
    event: int | None = None
    change: Literal["extend", "move", "cancel", "cover"] | None = None
    new_start: str | None = Field(default=None, description="HH:MM, 24-hour")
    new_end: str | None = Field(default=None, description="HH:MM, 24-hour")
    still_happens: bool | None = Field(
        default=None, description="the event still takes place or is still needed"
    )
    more: bool = Field(default=False, description="the message also holds a second change")


class Understood(BaseModel):
    kind: Literal["change", "question", "other", "unclear", "too_far"]
    match: DisruptionMatch | None = None
    # For unclear and too_far: what to say, and the plans the app offers to pick from.
    detail: str = ""
    choices: list[dict] = Field(default_factory=list)
    # The message held a second change, which the sender has to send by itself.
    more: bool = False


def live(llm) -> bool:
    return getattr(llm, "provider", "mock") != "mock"


async def understand(
    household,
    embedder,
    llm,
    text: str,
    *,
    today: date,
    reporter: str | None,
    about=None,
    change=None,
    now=None,
) -> Understood:
    """One model call. ``about`` is the plan the sender picked; with ``change`` ("cancel" or
    "cover") they also said what happened, and no call is made. ``now`` words the choices."""
    text = clean_text(text)
    reporter = reporter or reported_by.get()
    people = await household.read(PEOPLE)
    events = await _events(household, embedder, text, today)
    if about is not None:
        events = [e for e in events if e["id"] == about]

    async def unclear(event=None):
        if event is not None or about is not None:
            return Understood(kind="unclear", detail=WHAT_CHANGED)
        try:
            day = await fix_day(household, text, today=today, reporter=reporter)
        except NoMatch:
            day = today
        asked = {"day": day, "text": text, "now": now}
        return Understood(
            kind="unclear",
            detail=await which_plan_question(household, reporter, **asked),
            choices=await plan_choices(household, reporter, **asked),
        )

    if about is not None and not events:
        return await unclear()
    if about is not None and change is not None:
        return await _chosen(household, text, events[0], change, reporter)
    reading = Reading.model_validate(
        await llm.complete_json(
            purpose="understand",
            system=load_prompt("understand"),
            user=_prompt(text, reporter, people, events, about, today),
            schema=Reading,
            agent="disruption",
        )
    )
    if reading.message == "later_date":
        return Understood(kind="too_far", detail=TOO_FAR)
    if (
        reading.message == "question"
        and reading.event is not None
        and 1 <= reading.event <= len(events)
        and (asked := events[reading.event - 1])["owner_id"] == reporter
        and asked["about"]
        and SOMEONE_ELSE.search(text)
    ):  # "can someone get her?" from the one who does it is no question
        reading = reading.model_copy(update={"message": "change", "change": "cover"})
    if reading.message != "change":
        return await unclear() if about is not None else Understood(kind=reading.message)
    if event_day(text, today).too_far:
        return Understood(kind="too_far", detail=TOO_FAR)
    if about is not None:
        hit = events[0]
    elif reading.event is not None and 1 <= reading.event <= len(events):
        hit = events[reading.event - 1]
    else:
        return await unclear()

    if reading.change in ("cover", "cancel"):
        result = await _gone(household, text, hit, reading, reporter, people)
    else:
        timed = _timed(reading, text, hit)
        result = None if timed is None else _changed(hit, None, timed)
    if result is None:
        return await unclear(hit)
    return result.model_copy(update={"more": reading.more})


async def _gone(household, text, hit, reading: Reading, reporter, people) -> Understood | None:
    """Whether the event is off, or still on and needs someone else. The model says both what
    changed and whether the event still happens; when the two do not fit, ask."""
    edges = await household.read(COVER_EDGES, {"id": hit["id"]})
    for_ids = {e["for_id"] for e in edges} - {None}
    needed = bool(for_ids or any(e["required"] or e["dependent"] or e["support"] for e in edges))
    # A sitter's own hours, say; needing a driver does not make a patient the one who does it.
    carer = any(e["required"] == reporter and e["capability"] != "driver" for e in edges)
    carer = carer and not any(p["dependent"] for p in people if p["id"] == reporter)
    said = text.replace("\u2019", "'")
    # Whoever does it says they cannot, which is no reason to think it is off.
    does_it = {hit["owner_id"], *(e["support_owner"] for e in edges)}
    cannot = reporter in does_it and bool(I_CANNOT.search(said))
    sick, off = bool(SICK.search(said)), says_off(text)
    # Something only the writer attends: not going themselves calls it off.
    solo = (
        hit["owner_id"] == reporter
        and for_ids <= {reporter}
        and not any(e["dependent"] for e in edges)
    )
    called_off = reading.change == "cancel" and reading.still_happens is False
    if not needed or (solo and not carer) or (solo and called_off and not cannot):
        return _changed(hit, None, CommitmentChange(kind="cancel"))
    if called_off and not cannot:
        dependents = {p["id"] for p in people if p["dependent"]}
        theirs = sick and not SICK_ME.search(said) and dependents & {hit["owner_id"], *for_ids}
        if off or theirs:
            return _changed(hit, None, CommitmentChange(kind="cancel"))
    if (cannot and not off and not sick) or (
        reading.change == "cover" and reading.still_happens is True
    ):
        cover = await _cover(household, text, hit, reporter)
        return None if cover is None else _changed(*cover, CommitmentChange(kind="cover"))
    return Understood(
        kind="unclear",
        detail=f"Is {hit['title']} cancelled, or does someone else need to do it?",
        choices=[
            {"id": hit["id"], "title": label, "when": None, "change": kind}
            for kind, label in CHOICES
        ],
    )


async def _chosen(household, text, hit, change: str, reporter) -> Understood:
    """The sender's own answer to "cancelled, or someone else?"."""
    if change == "cancel":
        return _changed(hit, None, CommitmentChange(kind="cancel"))
    cover = await _cover(household, text, hit, reporter) or (hit, hit["owner_id"])
    return _changed(*cover, CommitmentChange(kind="cover"))


def _changed(hit: dict, dropper: str | None, change: CommitmentChange) -> Understood:
    match = _match(hit, change, dropper).model_copy(update={"day": _datetime(hit["start"]).date()})
    return Understood(kind="change", match=match)


def _nearest(value: str | None, ref: datetime, after: datetime | None, said: bool):
    """A clock reading as the moment it means: the one nearest the event's own time, which may
    be on the next day. Without am or pm the other half of the day counts too."""
    found = re.search(r"(?:^|T)(\d{1,2}):(\d{2})", value or "")
    if not found:
        return None
    given = ref.replace(
        hour=int(found[1]), minute=int(found[2]), second=0, microsecond=0
    )  # ValueError for 25:00
    halves = (0,) if said else (0, 12, -12)
    options = [given + timedelta(hours=h, days=d) for h in halves for d in (0, -1, 1)]
    options = [o for o in options if after is None or o > after]
    return min(options, key=lambda o: abs(o - ref), default=None)


def _timed(reading: Reading, text: str, hit: dict) -> CommitmentChange | None:
    """The new times, or None when they cannot be right."""
    start, end = _datetime(hit["start"]), _datetime(hit["end"])
    said = bool(AM_PM.search(text))
    kind = reading.change
    if kind not in ("extend", "move"):
        return None
    try:
        new_start = _nearest(reading.new_start, start, None, said)
        if kind == "move" and reading.new_end and new_start in (None, start):
            kind = "extend"  # a new end with the start unchanged, earlier or later
        if kind == "extend":
            new_start = None
        new_end = _nearest(reading.new_end, end, new_start or start, said)
    except ValueError:
        return None
    if reading.new_end and new_end is None:
        return None
    moved = [(new_start, start), (new_end, end)]
    if not said and any(new and abs(new - old) > timedelta(hours=8) for new, old in moved):
        return None
    try:
        return _complete(
            CommitmentChange(kind=kind, new_start=new_start, new_end=new_end), start, end
        )
    except NoMatch:
        return None


async def _events(household, embedder, text: str, today: date) -> list[dict]:
    """The events that may be named: today's first, then the closest by vector score."""
    rows = await household.read(DAY_TITLES, {"owner": None})
    hits = await household.read(SEARCH_ALL, {"q": embedder.embed([text or " "])[0]})
    score = {r["id"]: r["score"] for r in hits}
    events = [
        {**r, "score": score.get(r["id"], 0.0)}
        for r in rows
        if 0 <= (_datetime(r["start"]).date() - today).days <= DAYS_AHEAD
        and r["visibility"] != "busy_only"
        and not r["title_sealed"]
    ]
    events.sort(
        key=lambda r: (_datetime(r["start"]).date() != today, -r["score"], _datetime(r["start"]))
    )
    events = events[:MAX_EVENTS]
    for_names: dict[str, list[str]] = {}
    for row in await household.read(PLAN_PEOPLE):
        for_names.setdefault(row["id"], []).append(row["person"])
    for event in events:
        event["about"] = sorted(set(for_names.get(event["id"], [])) - {event["owner_id"]})
    return events


def _prompt(text, reporter, people, events, about, today: date) -> str:
    names = {p["id"]: p["name"] for p in people}
    writer = next((p for p in people if p["id"] == reporter), None)
    lines = [
        f"MESSAGE: {json.dumps(text, ensure_ascii=False)}",
        f"WRITER: {writer['name']}, {writer['role']}" if writer else "WRITER: not known",
        "PEOPLE:",
    ]
    for person in people:
        line = f"- {person['name']}, {person['role']}"
        if person["dependent"]:
            line += ", a dependent"
        if person["cares_for"]:
            line += ", cares for " + " and ".join(person["cares_for"])
        lines.append(line)
    lines.append(f"TODAY: {today:%a %d %b}")
    lines.append("EVENTS:")
    for number, event in enumerate(events, 1):
        start, end = _datetime(event["start"]), _datetime(event["end"])
        who = ", ".join(names.get(p, p) for p in event["about"])
        lines.append(
            f"{number}. {' '.join(str(event['title']).split())[:80]} | {event['person']}"
            f"{f' | for {who}' if who else ''} | {event['location'] or 'no place'}"
            f" | {start:%a %d %b} {start:%H:%M}-{end:%H:%M}"
        )
    if about is not None:
        lines.append("The writer picked event 1: the message is a change to it.")
    return "\n".join(lines)


async def match_for_run(
    household, embedder, llm, text: str, *, day: date, about=None, understood=None
) -> DisruptionMatch:
    """The match a run works from: what the request already understood, else read it now."""
    if understood is not None:
        return understood
    if not live(llm):
        return await match_disruption(household, embedder, llm, text, day=day, about=about)
    read = await understand(household, embedder, llm, text, today=day, reporter=None, about=about)
    if read.match is None:
        raise NoMatch(read.detail or WHAT_CHANGED)
    return read.match
