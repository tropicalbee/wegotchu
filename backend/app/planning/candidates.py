"""Find adults with the requested capability and identify schedule conflicts."""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel


class Candidate(BaseModel):
    person_id: str
    can_fulfil: bool
    conflicts: list[str]
    travel_minutes: int | None


def _time(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


async def find_candidates(
    household, commitment_id: str, capability: Literal["driver", "supervisor", "companion"]
) -> list[Candidate]:
    if capability not in {"driver", "supervisor", "companion"}:
        raise ValueError(f"unknown capability: {capability}")
    exists = await household.read(
        "MATCH (c:Commitment {id: $id}) RETURN c.id AS id", {"id": commitment_id}
    )
    if not exists:
        raise KeyError(commitment_id)
    query = (Path(__file__).resolve().parents[3] / "queries" / "candidates.cypher").read_text()
    rows = await household.read(query, {"commitment_id": commitment_id, "capability": capability})
    people = {}
    for row in rows:
        entry = people.setdefault(row["person_id"], {"conflicts": set(), "latest": None})
        if row["commitment_id"] is None or row["commitment_id"] == commitment_id:
            continue
        end, target_start = _time(row["end"]), _time(row["target_start"])
        if row["conflicts"]:
            entry["conflicts"].add(row["commitment_id"])
        if end <= target_start and (entry["latest"] is None or end > entry["latest"][0]):
            entry["latest"] = (end, row["to_minutes"])
    result = [
        Candidate(
            person_id=person,
            can_fulfil=not data["conflicts"],
            conflicts=sorted(data["conflicts"]),
            travel_minutes=data["latest"][1] if data["latest"] else None,
        )
        for person, data in people.items()
    ]
    return sorted(result, key=lambda c: (not c.can_fulfil, c.person_id))[:50]
