"""Validate fictional seed files without opening a graph store."""

from datetime import date, time
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from icalendar import Calendar
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Person(StrictModel):
    id: str
    name: str
    role: str
    has_agent: bool
    can_drive: bool
    is_dependent: bool
    admin: bool = False


class Location(StrictModel):
    id: str
    name: str


class Pair(StrictModel):
    from_id: str = Field(alias="from")
    to: str


class Travel(Pair):
    minutes: int = Field(ge=0)


class Ledger(Pair):
    date: date
    cost: float = Field(ge=0)


class Relationship(StrictModel):
    type: Literal["FOR", "REQUIRES", "DEPENDS_ON"]
    commitment_uid: str
    person_id: str | None = None
    capability: Literal["driver", "supervisor", "companion"] | None = None
    depends_on_uid: str | None = None

    @model_validator(mode="after")
    def check_shape(self):
        if self.type == "FOR" and (not self.person_id or self.capability or self.depends_on_uid):
            raise ValueError("FOR requires person_id only")
        if self.type == "REQUIRES" and (
            not self.person_id or not self.capability or self.depends_on_uid
        ):
            raise ValueError("REQUIRES requires person_id and capability")
        if self.type == "DEPENDS_ON" and (
            not self.depends_on_uid or self.person_id or self.capability
        ):
            raise ValueError("DEPENDS_ON requires depends_on_uid only")
        return self


class HouseholdSeed(StrictModel):
    date: date
    timezone: str
    people: list[Person]
    locations: list[Location]
    travel: list[Travel]
    cares_for: list[Pair]
    ledger: list[Ledger]
    relationships: list[Relationship]
    busy_only: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_references(self):
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"timezone is unknown: {self.timezone}") from exc
        people = {p.id for p in self.people}
        locations = {p.id for p in self.locations}
        if len(people) != len(self.people) or len(locations) != len(self.locations):
            raise ValueError("people and locations must have unique ids")
        if len({loc.name for loc in self.locations}) != len(self.locations):
            raise ValueError("location names must be unique")
        for index, edge in enumerate(self.travel):
            if edge.from_id not in locations or edge.to not in locations:
                raise ValueError(f"travel.{index} references unknown location")
        for field in ("cares_for", "ledger"):
            for index, edge in enumerate(getattr(self, field)):
                if edge.from_id not in people or edge.to not in people:
                    raise ValueError(f"{field}.{index} references unknown person")
        for index, edge in enumerate(self.relationships):
            if edge.person_id and edge.person_id not in people:
                raise ValueError(f"relationships.{index}.person_id references unknown person")
        return self


class Alternative(StrictModel):
    date: date
    start: time
    end: time

    @model_validator(mode="after")
    def check_times(self):
        if self.start.tzinfo is not None or self.end.tzinfo is not None or self.end <= self.start:
            raise ValueError("alternative end must follow start in local time")
        return self


class Constraint(StrictModel):
    commitment_uid: str
    flexibility: Literal["fixed", "movable", "droppable"]
    alternatives: list[Alternative]
    private_text: str


class Preference(StrictModel):
    id: str
    text: str
    weight: float


class Limit(StrictModel):
    id: str
    text: str
    kind: str


class PrivateSeed(StrictModel):
    person_id: str
    constraints: list[Constraint]
    preferences: list[Preference]
    limits: list[Limit]


class Seed(StrictModel):
    household: HouseholdSeed
    private: dict[str, PrivateSeed]


def _load(path: Path, model):
    try:
        return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def load_seed(seed_dir: Path) -> Seed:
    household_path = seed_dir / "household.yaml"
    household = _load(household_path, HouseholdSeed)
    private = {}
    uid_owner = {}
    for person in household.people:
        calendar_path = seed_dir / f"{person.id}.ics"
        try:
            calendar = Calendar.from_ical(calendar_path.read_bytes())
            for event in calendar.walk("VEVENT"):
                uid = str(event["UID"])
                if uid in uid_owner:
                    raise ValueError(f"duplicate UID {uid}")
                uid_owner[uid] = person.id
        except (OSError, ValueError, KeyError) as exc:
            raise ValueError(f"{calendar_path}: {exc}") from exc
        if person.has_agent:
            path = seed_dir / "private" / f"{person.id}.yaml"
            entry = _load(path, PrivateSeed)
            if entry.person_id != person.id:
                raise ValueError(f"{path}: person_id does not match filename")
            private[person.id] = entry
    for index, edge in enumerate(household.relationships):
        for uid in (edge.commitment_uid, edge.depends_on_uid):
            if uid and uid not in uid_owner:
                raise ValueError(f"{household_path}: relationships.{index} unknown UID {uid}")
    for uid in household.busy_only:
        if uid not in uid_owner:
            raise ValueError(f"{household_path}: busy_only unknown UID {uid}")
    for person_id, data in private.items():
        for index, item in enumerate(data.constraints):
            if uid_owner.get(item.commitment_uid) != person_id:
                raise ValueError(
                    f"{seed_dir / 'private' / (person_id + '.yaml')}: constraints.{index}.commitment_uid must belong to person"
                )
    return Seed(household=household, private=private)
