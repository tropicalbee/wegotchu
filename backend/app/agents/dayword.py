"""The day a message says its event is on."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

DAYS_AHEAD = 6  # today and the six days after it


@dataclass(frozen=True)
class EventDay:
    """``day`` is None when no day is named, or when the named one is ``too_far``."""

    day: date | None = None
    too_far: bool = False


WEEKDAYS = {
    name: number
    for number, names in enumerate(
        (
            "mon monday",
            "tue tues tuesday",
            "wed wednesday",
            "thu thur thurs thursday",
            "fri friday",
            "sat saturday",
            "sun sunday",
        )
    )
    for name in names.split()
}
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_NTH = r"(?:st|nd|rd|th)?"
DAY_WORD = re.compile(
    rf"\b(?:(?P<after>day after tomorrow)|(?P<rel>today|tonight|tomorrow)"
    rf"|(?P<week>{'|'.join(sorted(WEEKDAYS, key=len, reverse=True))})"
    rf"|(?P<d1>\d{{1,2}}){_NTH}\s+(?:of\s+)?(?P<m1>{_MONTH})"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}}){_NTH})\b",
    re.IGNORECASE,
)
MOVE = re.compile(
    r"\b(?:mov(?:e|es|ed|ing)|(?:postpon|reschedul)(?:e|es|ed|ing)|push(?:ed|ing)?"
    r"|swap(?:s|ped|ping)?|shift(?:s|ed|ing)?|delay(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)
NEW_TIME = re.compile(r"\b(?:to|till|until|for)\s+(?:(?:this|next|on|the)\s+)*$", re.IGNORECASE)


def event_day(text: str, today: date) -> EventDay:
    """The first day word that names the event's own day; in a move, not the new time."""
    text = text.replace("\u2019", "'")
    moving = MOVE.search(text)
    for found in DAY_WORD.finditer(text):
        before = text[: found.start()]
        if moving and NEW_TIME.search(before):
            continue
        day = _day(found, before, today)
        if day is None:
            continue
        if 0 <= (day - today).days <= DAYS_AHEAD:
            return EventDay(day)
        return EventDay(too_far=True)
    return EventDay()


def _day(found: re.Match, before: str, today: date) -> date | None:
    if found["after"]:
        return today + timedelta(days=2)
    if rel := found["rel"]:
        return today + timedelta(days=rel.casefold() == "tomorrow")
    if word := found["week"]:
        # "sat", "sun" and "wed" are also plain words.
        if word in ("sat", "sun", "wed") and not re.search(
            r"\b(?:on|this|next)\s+$", before, re.IGNORECASE
        ):
            return None
        ahead = (WEEKDAYS[word.casefold()] - today.weekday()) % 7
        if not ahead and re.search(r"\bnext\s+$", before, re.IGNORECASE):
            ahead = 7
        return today + timedelta(days=ahead)
    month = MONTHS.index((found["m1"] or found["m2"])[:3].casefold()) + 1
    number = int(found["d1"] or found["d2"])
    for year in (today.year, today.year + 1):
        try:
            day = date(year, month, number)
        except ValueError:
            continue
        if day >= today:
            return day
    return None
