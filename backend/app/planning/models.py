"""Shared planning models."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CommitmentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # cover: the event stays, but the person doing it cannot; someone else has to.
    kind: Literal["extend", "move", "cancel", "cover"]
    new_start: datetime | None = None
    new_end: datetime | None = None

    @field_validator("new_start", "new_end")
    @classmethod
    def aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("datetime must include a timezone")
        return value


class DisruptionMatch(BaseModel):
    commitment_id: str
    title: str
    owner_id: str
    score: float
    change: CommitmentChange
    # The event's own day, when it was read from the message.
    day: date | None = None
    # For a cover: who cannot do it.
    dropped_person: str | None = None


class PlanChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["extend", "move", "reassign", "drop", "cover"]
    commitment_id: str = Field(min_length=1)
    new_start: datetime | None = None
    new_end: datetime | None = None
    to_person_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_change(self):
        for value in (self.new_start, self.new_end):
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError("times must be timezone-aware")
        if self.kind == "reassign" and not self.to_person_id:
            raise ValueError("reassign requires to_person_id")
        if self.kind == "move" and (self.new_start is None or self.new_end is None):
            raise ValueError("move requires new_start and new_end")
        if self.kind == "extend" and self.new_end is None:
            raise ValueError("extend requires new_end")
        if self.new_start and self.new_end and self.new_start >= self.new_end:
            raise ValueError("new_start must precede new_end")
        return self


class Subgraph(BaseModel):
    day: date
    people: list[dict]
    commitments: list[dict]
    locations: list[dict]
    travel: list[dict]
    edges: list[dict]


class Violation(BaseModel):
    rule: str
    message: str


class SandboxResult(BaseModel):
    valid: bool
    violations: list[Violation]


class Break(BaseModel):
    commitment_id: str
    person_id: str
    hop: int
    reason: str


class ScoreBreakdown(BaseModel):
    total: float
    terms: dict[str, float]
    fairness_label: str | None
    valid: bool


class RankedPlan(BaseModel):
    plan_id: str
    changes: list[PlanChange]
    sandbox: SandboxResult
    score: ScoreBreakdown
    rejected_for: Literal["fairness", "invalid", "declined"] | None = None
    # Unfair on purpose: nobody else can, and someone would be left without help (ADR-035).
    last_resort: bool = False


class RunResult(BaseModel):
    run_id: str
    mode: str
    match: DisruptionMatch
    breaks: list[Break]
    plans: list[RankedPlan]
