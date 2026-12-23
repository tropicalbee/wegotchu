"""Deterministic mock responses for development and tests."""

import json
import re
from datetime import date, datetime, time
from time import perf_counter
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from ..agents.coordinator_policy import guided_step
from .client import CallLog, CallRecord


def _parse_disruption(user: str) -> dict:
    fields = {}
    for line in user.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().casefold()] = value.strip()
    text = fields.get("disruption", "")
    if re.search(r"\b(cancelled|canceled|cancel)\b", text, re.IGNORECASE):
        return {"kind": "cancel", "new_start": None, "new_end": None}
    match = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if not match:
        raise ValueError("disruption must include a time or cancellation")
    start_text = fields.get("start", fields.get("commitment_start"))
    end_text = fields.get("end", fields.get("commitment_end"))
    start = datetime.fromisoformat(start_text) if start_text else None
    end = datetime.fromisoformat(end_text) if end_text else None
    if start is not None and start.tzinfo is not None:
        day, zone = start.date(), start.tzinfo
    else:
        day = date.fromisoformat(fields["commitment_date"])
        zone = ZoneInfo(fields["timezone"])
    new_time = datetime.combine(day, time(int(match.group(1)), int(match.group(2))), zone)
    if re.search(r"\b(moved?|rescheduled)\b", text, re.IGNORECASE):
        if start is None or end is None:
            raise ValueError("move requires the original start and end")
        return {
            "kind": "move",
            "new_start": new_time.isoformat(),
            "new_end": (new_time + (end - start)).isoformat(),
        }
    return {"kind": "extend", "new_start": None, "new_end": new_time.isoformat()}


class MockLLM:
    provider = "mock"
    model = "mock-1"

    def __init__(self, log: CallLog) -> None:
        self.log = log

    async def complete_json(
        self, *, purpose: str, system: str, user: str, schema: type[BaseModel], agent: str
    ) -> BaseModel:
        dispatch = {
            "chat_sort": _chat_sort,
            "chat_answer": lambda _user: {
                "cypher": "MATCH (p:Person) RETURN p.name AS name LIMIT 50"
            },
            "parse_disruption": _parse_disruption,
            "person_reply": _person_reply,
            "advocate_review": _advocate_review,
            "coordinator_step": _coordinator_step,
            "baseline_plan": _baseline_plan,
            "graph_builder": _graph_builder,
        }
        if purpose not in dispatch:
            raise NotImplementedError(f"mock purpose {purpose} is added by a later task")
        self.log.reserve()
        started = perf_counter()
        try:
            return schema.model_validate(dispatch[purpose](user))
        finally:
            self.log.record(
                CallRecord(
                    purpose=purpose,
                    agent=agent,
                    provider=self.provider,
                    model=self.model,
                    latency_ms=(perf_counter() - started) * 1000,
                    system=system,
                    user=user,
                )
            )


def _graph_builder(user: str) -> dict:
    context = json.loads(user)
    dependent = next((p["id"] for p in context["people"] if p["is_dependent"]), None)
    proposals = []
    for commitment in context["commitments"]:
        title = commitment["title"].casefold()
        common = {"from_id": commitment["id"], "confidence": 0.6}
        if "pickup" in title:
            if dependent is not None:
                proposals.append(
                    {
                        **common,
                        "kind": "FOR",
                        "to_id": dependent,
                        "reason": "Pickup supports a household dependent.",
                    }
                )
            proposals.append(
                {
                    **common,
                    "kind": "REQUIRES",
                    "to_id": context["person_id"],
                    "props": {"capability": "driver"},
                    "reason": "Pickup needs a driver.",
                }
            )
        else:
            fixed = "meeting" in title or "weekly sync" in title
            proposals.append(
                {
                    **common,
                    "kind": "flexibility",
                    "props": {"flexibility": "fixed" if fixed else "movable"},
                    "reason": "scheduled meeting" if fixed else "ordinary recurring event",
                }
            )
    return {"proposals": proposals}


def baseline_choice(user: str) -> str:
    """Flat-calendar rule: the person with the fewest lines today covers, ties by appearance."""
    fields = {}
    lines = []
    in_calendar = False
    for line in user.splitlines():
        if in_calendar:
            lines.append(line)
        elif line.startswith("CALENDAR:"):
            in_calendar = True
        else:
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    ids = {}
    for pair in fields["PEOPLE"].split(", "):
        person_id, _, name = pair.partition("=")
        ids[name] = person_id
    counts = {}
    for line in lines:
        parts = line.split("  ")
        if len(parts) >= 3:
            counts[parts[1]] = counts.get(parts[1], 0) + 1
    candidates = [n for n in counts if n != fields["BROKEN_OWNER"] and n in ids]
    if not candidates:
        raise ValueError("no candidate in the flat calendar")
    return ids[min(candidates, key=lambda n: counts[n])]


def _baseline_plan(user):
    person_id = baseline_choice(user)
    commitment_id = next(
        line.partition(":")[2].strip()
        for line in user.splitlines()
        if line.startswith("BROKEN_ID:")
    )
    return {
        "changes": [
            {"kind": "reassign", "commitment_id": commitment_id, "to_person_id": person_id}
        ],
        "explanation": f"{person_id} has the fewest items on the calendar today.",
    }


def _sections(user):
    result = {}
    for part in user.split("## ")[1:]:
        name, _, content = part.partition("\n")
        result[name.strip()] = json.loads(content.strip())
    return result


def _person_reply(user):
    sections = _sections(user)
    request = sections["request"]
    commitments = sections["commitments"]
    constraints = sections["constraints"]
    flexibility = {
        c["id"]: rule["flexibility"]
        for c in commitments
        for rule in constraints
        if c["uid"] == rule["commitment_uid"]
    }
    limits = sections.get("limits", [])
    if any("cap reached" in (item.get("text") or "").casefold() for item in limits):
        return {
            "decision": "REJECT",
            "public_text": "I have reached my limit for extra commitments.",
            "counter_changes": [],
            "flexibility": flexibility,
        }
    context = request.get("context", {})
    agreed = json.loads(context.get("plan_changes", "[]"))
    conflicts = set(json.loads(context.get("conflicts", "[]")))
    if request["commitment_id"] in flexibility:
        conflicts.add(request["commitment_id"])
    for commitment in commitments:
        if commitment["id"] not in conflicts:
            continue
        rule = next((r for r in constraints if r["commitment_uid"] == commitment["uid"]), None)
        if not rule:
            continue
        alternatives = json.loads(rule.get("alternatives_json") or "[]")
        if alternatives:
            alternative = alternatives[0]
            original = datetime.fromisoformat(commitment["start"])
            day = date.fromisoformat(str(alternative.get("date", original.date())))
            start = datetime.combine(day, time.fromisoformat(alternative["start"]), original.tzinfo)
            end = datetime.combine(day, time.fromisoformat(alternative["end"]), original.tzinfo)
            if any(
                change["commitment_id"] == commitment["id"]
                and change.get("new_start")
                and change.get("new_end")
                and datetime.fromisoformat(change["new_start"]) == start
                and datetime.fromisoformat(change["new_end"]) == end
                for change in agreed
            ):
                return {
                    "decision": "ACCEPT",
                    "public_text": f"{start:%H:%M} to {end:%H:%M} works for me.",
                    "counter_changes": [],
                    "flexibility": flexibility,
                }
            return {
                "decision": "COUNTER",
                "public_text": f"I can do {start:%H:%M} to {end:%H:%M} instead.",
                "counter_changes": [
                    {
                        "kind": "move",
                        "commitment_id": commitment["id"],
                        "new_start": start.isoformat(),
                        "new_end": end.isoformat(),
                    }
                ],
                "flexibility": flexibility,
            }
        if rule["flexibility"] == "droppable":
            return {
                "decision": "ACCEPT",
                "public_text": "I can make room by dropping a commitment.",
                "counter_changes": [{"kind": "drop", "commitment_id": commitment["id"]}],
                "flexibility": flexibility,
            }
    return {
        "decision": "ACCEPT",
        "public_text": "I can help.",
        "counter_changes": [],
        "flexibility": flexibility,
    }


def _advocate_review(user):
    violations = _sections(user)["violations"]
    return {
        "decision": "REJECT" if violations else "ACCEPT",
        "public_text": "The dependent has a scheduling conflict."
        if violations
        else "The dependent's arrangements are covered.",
        "counter_changes": [],
        "flexibility": {},
    }


def _coordinator_step(user):
    return guided_step(user)


def _chat_sort(text: str) -> dict:
    normalized = text.strip().casefold().replace("\u2019", "'")
    if not any(ch.isalpha() for ch in normalized):
        kind = "other"
    elif re.match(
        r"^(who|why|what|when|where|which|how|is|are|does|do|can(?!'t|not))\b", normalized
    ) or normalized.endswith("?"):
        kind = "question"
    else:
        change = re.search(
            r"\b(sick|ill|fever|late|till|until|cancel(?:led|ed)?|can't|cannot|moved|delay(?:ed)?|stuck|running)\b",
            normalized,
        )
        subject = re.search(
            r"\b(sarah|william|sophie|ellie|emma|meeting|sync|pickup|school|appointment|gym|drive|ride)\b|\b\d{1,2}:\d{2}\b",
            normalized,
        )
        kind = "change" if change and subject else "other"
    return {"kind": kind}
