"""Dependent advocacy using only shared household facts."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING

from ..llm.client import load_prompt
from ..planning.sandbox import snapshot_subgraph, validate_plan_async
from .person import AgentReply

if TYPE_CHECKING:
    from ..graph.actor import StoreActor
    from ..llm.client import LLM
    from ..planning.models import PlanChange


class DependentAdvocate:
    """Review dependent safety without access to any private store."""

    def __init__(self, dependent_id: str, household: StoreActor, llm: LLM) -> None:
        self.dependent_id = dependent_id
        self.household = household
        self.llm = llm

    async def review(self, plan_changes: list[PlanChange]) -> AgentReply:
        people = await self.household.read(
            "MATCH (p:Person) RETURN p.id AS id, p.is_dependent AS is_dependent"
        )
        if not any(p["id"] == self.dependent_id and p["is_dependent"] for p in people):
            raise ValueError(f"unknown dependent: {self.dependent_id}")
        carers = await self.household.read(
            "MATCH (p:Person)-[:CARES_FOR]->(d:Person {id: $id}) "
            "RETURN p.id AS id, p.name AS name ORDER BY id",
            {"id": self.dependent_id},
        )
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
        graphs = []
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
                violation.model_dump()
                for violation in sandbox.violations
                if violation.rule
                in {"double_booking", "unattended_dependent", "capability_missing"}
                and any(title in violation.message for title in titles)
            )
            graphs.append(graph.model_dump(mode="json"))
        user = (
            f"DEPENDENT_ID: {self.dependent_id}\n"
            f"## graph\n{json.dumps({'days': graphs, 'carers': carers})}\n"
            f"## changes\n{json.dumps([c.model_dump(mode='json') for c in plan_changes])}\n"
            f"## violations\n{json.dumps(violations)}"
        )
        reply = await self.llm.complete_json(
            purpose="advocate_review",
            system=load_prompt("advocate_review"),
            user=user,
            schema=AgentReply,
            agent=f"advocate:{self.dependent_id}",
        )
        if not isinstance(reply, AgentReply):
            reply = AgentReply.model_validate(reply)
        if violations:
            return AgentReply(decision="REJECT", public_text=violations[0]["message"])
        if reply.decision not in {"ACCEPT", "REJECT"}:
            raise ValueError("advocate must accept or reject")
        return AgentReply(decision=reply.decision, public_text=reply.public_text)
