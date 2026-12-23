"""Dependent advocacy from the validation rules alone: no private context, so no model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from ..planning.sandbox import snapshot_subgraph, validate_plan_async
from .person import AgentReply

if TYPE_CHECKING:
    from ..graph.actor import StoreActor
    from ..planning.models import PlanChange


class DependentAdvocate:
    """Review dependent safety without access to any private store."""

    def __init__(self, dependent_id: str, household: StoreActor) -> None:
        self.dependent_id = dependent_id
        self.household = household

    async def review(self, plan_changes: list[PlanChange]) -> AgentReply:
        people = await self.household.read(
            "MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.is_dependent AS is_dependent"
        )
        if not any(p["id"] == self.dependent_id and p["is_dependent"] for p in people):
            raise ValueError(f"unknown dependent: {self.dependent_id}")
        names = {p["id"]: p["name"] for p in people}
        commitments = await self.household.read(
            "MATCH (c:Commitment) RETURN c.id AS id, c.start AS start"
        )
        days_by_id = {
            item["id"]: datetime.fromisoformat(str(item["start"])).date() for item in commitments
        }
        for change in plan_changes:
            if change.commitment_id not in days_by_id:
                raise KeyError(change.commitment_id)
        days = sorted({days_by_id[change.commitment_id] for change in plan_changes})
        violations = []
        for day in days:
            graph = await snapshot_subgraph(self.household, day, [p["id"] for p in people])
            day_changes = [c for c in plan_changes if days_by_id[c.commitment_id] == day]
            sandbox = await validate_plan_async(graph, day_changes, {})
            dependent_ids = {
                edge["from_id"]
                for edge in graph.edges
                if edge["type"] == "FOR" and edge["to_id"] == self.dependent_id
            }
            titles = {c["title"] for c in graph.commitments if c["id"] in dependent_ids}
            violations.extend(
                violation.message
                for violation in sandbox.violations
                if violation.rule
                in {"double_booking", "unattended_dependent", "capability_missing"}
                and any(title in violation.message for title in titles)
            )
        if violations:
            return AgentReply(decision="REJECT", public_text=violations[0])
        return AgentReply(
            decision="ACCEPT", public_text=f"That works for {names[self.dependent_id]}."
        )
