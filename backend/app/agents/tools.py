"""Public coordinator tools. Private stores belong exclusively to person agents."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..agents.understand import match_for_run
from ..config import QUERY_MAX_LIMIT
from ..graph.redact import strip_vectors
from ..planning.candidates import find_candidates
from ..planning.cascade import find_cascade, followed_flexibility
from ..planning.models import PlanChange, RankedPlan
from ..planning.sandbox import apply_trigger, snapshot_subgraph, validate_plan_async
from ..planning.score import cover_counts, ledger_load, owes_break, score_plan
from .person import AgentRequest


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MatchArgs(Arguments):
    text: str


class CascadeArgs(Arguments):
    changes: list[PlanChange]


class CandidateArgs(Arguments):
    commitment_id: str
    capability: Literal["driver", "supervisor", "companion"]


class LedgerArgs(Arguments):
    person_id: str


class ReadArgs(Arguments):
    cypher: str
    params: dict[str, Any] = Field(default_factory=dict)


class AskArgs(Arguments):
    person_id: str
    request: AgentRequest
    plan_id: str | None = None


class ProposeArgs(Arguments):
    changes: list[PlanChange]
    rationale: str


class LastResortArgs(Arguments):
    pass


class FinishArgs(Arguments):
    plan_ids: list[str]
    explanation: str


SCHEMAS = {
    "match_disruption": MatchArgs,
    "find_cascade": CascadeArgs,
    "find_candidates": CandidateArgs,
    "ledger": LedgerArgs,
    "read_graph": ReadArgs,
    "ask": AskArgs,
    "propose_plan": ProposeArgs,
    "last_resort": LastResortArgs,
    "finish": FinishArgs,
}


STRANDED_QUERY = (Path(__file__).resolve().parents[3] / "queries" / "stranded.cypher").read_text(
    encoding="utf-8"
)


def jsonable(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    return json.loads(json.dumps(value, default=str))


class CoordinatorTools:
    def __init__(
        self,
        household,
        agents,
        advocates,
        embedder,
        llm,
        day: date,
        run_id: str,
        excluded: dict[str, set[str]] | None = None,
    ):
        self.household = household
        self.excluded = excluded or {}
        self.about = None
        self.understood = None
        self.agents = agents
        self.advocates = advocates
        self.embedder = embedder
        self.llm = llm
        self.day = day
        self.run_id = run_id
        self.match = None
        self.trigger = None
        self.breaks = []
        self.plans = []
        self.messages = []
        self._last_ts = None
        self.flexibility = {}
        self.originals = {}
        # Per plan, the changes to what the changed event depends on.
        self.follows = {}
        self.trigger_version = None
        # Who cannot do the changed event, when someone else has to take it.
        self.dropped = None
        self.answered = {}
        self.affected = {}
        self.finished = False
        self.finish_order = []

    def add_message(self, message: dict) -> None:
        """Append a message stamped with a timestamp strictly after the previous one."""
        stamp = datetime.now(UTC)
        if self.messages and stamp <= self._last_ts:
            stamp = self._last_ts + timedelta(microseconds=1)
        self._last_ts = stamp
        self.messages.append({**message, "ts": stamp.isoformat()})

    async def execute(self, name: str, args: dict):
        if name not in SCHEMAS:
            return {"ok": False, "error": f"unknown tool: {name}"}
        try:
            values = SCHEMAS[name].model_validate(args)
            result = await getattr(self, name)(**values.model_dump())
            return {"ok": True, "result": jsonable(result)}
        except Exception as exc:
            from ..llm.client import AILimitReached, CallBudgetExceeded

            if isinstance(exc, CallBudgetExceeded | AILimitReached):
                raise
            return {"ok": False, "error": str(exc)}

    async def match_disruption(self, text):
        match = await match_for_run(
            self.household,
            self.embedder,
            self.llm,
            text,
            day=self.day,
            about=self.about,
            understood=self.understood,
        )
        self.day = match.day or self.day
        change = match.change
        rows = await self.household.read(
            "MATCH (c:Commitment {id: $id}) RETURN c.version AS version",
            {"id": match.commitment_id},
        )
        self.trigger_version = rows[0]["version"] if rows else None
        self.trigger = PlanChange(
            kind="drop" if change.kind == "cancel" else change.kind,
            commitment_id=match.commitment_id,
            new_start=change.new_start,
            new_end=change.new_end,
        )
        self.dropped = match.dropped_person
        # Set last: a run has a match only once its trigger could be built.
        self.match = match
        return match

    async def find_cascade(self, changes):
        changes = [PlanChange.model_validate(c) for c in changes]
        self.breaks = await find_cascade(self.household, changes, self.day)
        for found in self.breaks:
            if found.reason == "needs_cover":
                self.dropped = self.dropped or found.person_id
        return self.breaks[:50]

    async def find_candidates(self, commitment_id, capability):
        found = await find_candidates(self.household, commitment_id, capability)
        # Someone who said no to this commitment and has no agent to say it again is not offered.
        return [
            c
            for c in found
            if commitment_id not in self.excluded.get(c.person_id, ())
            and not (self._is_trigger(commitment_id) and c.person_id == self.dropped)
        ]

    def _is_trigger(self, commitment_id) -> bool:
        return self.trigger is not None and commitment_id == self.trigger.commitment_id

    async def ledger(self, person_id):
        load, counts = await asyncio.gather(
            ledger_load(self.household, person_id, self.day),
            cover_counts(self.household, person_id, self.day),
        )
        return {"person_id": person_id, "load": load, "covered": counts[0], "total": counts[1]}

    async def read_graph(self, cypher, params):
        rows = await self.household.read(cypher, params, limit=50, max_limit=QUERY_MAX_LIMIT)
        return strip_vectors(rows)[0]

    async def ask(self, person_id, request, plan_id=None):
        request = AgentRequest.model_validate(request)
        if person_id not in self.agents:
            raise KeyError(person_id)
        if plan_id is not None:
            request = await self._with_plan_changes(request, person_id, plan_id)
        self.add_message(
            {
                "from_agent": "coordinator",
                "to_agent": person_id,
                "kind": "request",
                "public_text": request.ask,
                "commitment_id": request.commitment_id,
            }
        )
        reply = await self.agents[person_id].handle(request)
        self.add_message(
            {
                "from_agent": person_id,
                "to_agent": "coordinator",
                "kind": reply.decision.lower(),
                "public_text": reply.public_text,
                "commitment_id": request.commitment_id,
            }
        )
        self.flexibility.update(reply.flexibility)
        if plan_id is not None and reply.decision == "ACCEPT":
            self.answered.setdefault(plan_id, set()).add(person_id)
        affected = await self._affected(reply.counter_changes)
        # Flexibility labels come from the private store; they stay in memory for the scorer.
        public_reply = reply.model_dump(mode="json", exclude={"flexibility"})
        result = {"reply": public_reply, "affected_agents": affected}
        held = {
            cid
            for cid in self.follows.get(plan_id, ())
            if self.originals[plan_id].get(cid, {}).get("owner_id") == person_id
        }
        refused_as_helper = reply.decision != "ACCEPT" and any(
            p.plan_id == plan_id
            and p.last_resort
            and any(c.to_person_id == person_id for c in p.changes)
            for p in self.plans
        )
        if refused_as_helper or (
            held
            and (
                reply.decision != "ACCEPT" or any(reply.flexibility.get(c) == "fixed" for c in held)
            )
        ):
            next(p for p in self.plans if p.plan_id == plan_id).rejected_for = "declined"
            result["declined"] = True
        if reply.decision == "REJECT" and plan_id is None:
            cover = PlanChange(
                kind="reassign", commitment_id=request.commitment_id, to_person_id=person_id
            )
            declined = await self.propose_plan(
                [cover], f"{person_id} declined the request", declined=True
            )
            result["declined_plan_id"] = declined["plan"]["plan_id"]
            result["declined_breaks"] = declined["breaks"]
        return result

    async def last_resort(self):
        """Offer the best unfair plan, only when nothing fair exists and someone would be
        stranded. It loses its fairness rejection and still has to be agreed to."""
        sound = [p for p in self.plans if p.sandbox.valid and p.score.valid]
        unfair = []
        for plan in sound:
            if plan.rejected_for != "fairness":
                continue
            for change in plan.changes:
                if change.kind == "reassign" and await self.household.read(
                    STRANDED_QUERY, {"id": change.commitment_id}
                ):
                    unfair.append(plan)
                    break
        if not unfair or any(p.rejected_for is None for p in sound):
            return {"plan_id": None}
        plan = min(unfair, key=lambda p: (p.score.total, p.plan_id))
        plan.rejected_for, plan.last_resort = None, True
        return {"plan_id": plan.plan_id}

    async def _with_plan_changes(self, request, person_id, plan_id):
        """Attach the plan's changes that concern this person, built from stored plans."""
        plan = next((p for p in self.plans if p.plan_id == plan_id), None)
        if plan is None:
            raise ValueError("unknown plan id")
        rows = await self.household.read(
            "UNWIND $ids AS id MATCH (c:Commitment {id: id}) "
            "RETURN c.id AS id, c.owner_id AS owner_id",
            {"ids": [c.commitment_id for c in plan.changes]},
        )
        owners = {row["id"]: row["owner_id"] for row in rows}
        own = [
            c.model_dump(mode="json")
            for c in plan.changes
            if owners.get(c.commitment_id) == person_id or c.to_person_id == person_id
        ]
        context = {**request.context, "plan_changes": json.dumps(own)}
        return request.model_copy(update={"context": context})

    async def _affected(self, changes):
        ids = [
            c.commitment_id if isinstance(c, PlanChange) else c["commitment_id"] for c in changes
        ]
        rows = await self.household.read(
            "UNWIND $ids AS id MATCH (c:Commitment {id: id})<-[:DEPENDS_ON]-(d:Commitment) "
            "MATCH (p:Person {id: d.owner_id}) WHERE p.has_agent = true RETURN DISTINCT p.id AS id",
            {"ids": ids},
        )
        carers = await self.household.read(
            "UNWIND $ids AS id MATCH (c:Commitment {id: id})-[:FOR]->(d:Person {is_dependent: true}) "
            "MATCH (p:Person)-[:CARES_FOR]->(d) WHERE p.has_agent = true RETURN DISTINCT p.id AS id",
            {"ids": ids},
        )
        return sorted({r["id"] for r in rows + carers})[:50]

    async def propose_plan(self, changes, rationale, declined=False):
        if self.trigger is None:
            raise ValueError("match_disruption must run first")
        changes = [PlanChange.model_validate(c) for c in changes]
        takers = {
            c.to_person_id
            for c in changes
            if c.kind == "reassign" and self._is_trigger(c.commitment_id)
        }
        if self.dropped in takers:
            raise ValueError("the person who cannot do it cannot be given it")
        if self.trigger.kind == "cover" and not takers:
            raise ValueError("the event stays, so someone else has to be given it")
        targets = sorted({change.to_person_id for change in changes if change.kind == "reassign"})
        if targets:
            guests = await self.household.read(
                "MATCH (p:Person) WHERE p.id IN $ids AND coalesce(p.guest, false) RETURN p.id AS id",
                {"ids": targets},
            )
            if guests:
                raise ValueError("guests cannot be assigned work")
        plan_id = uuid4().hex
        people = await self.household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
        subgraph = await snapshot_subgraph(self.household, self.day, [p["id"] for p in people])
        baseline = apply_trigger(
            subgraph,
            self.trigger.commitment_id,
            kind=self.trigger.kind,
            new_start=self.trigger.new_start,
            new_end=self.trigger.new_end,
        )
        breaks = await find_cascade(self.household, [self.trigger, *changes], self.day)
        supports = {
            b.commitment_id
            for b in await find_cascade(self.household, [self.trigger], self.day)
            if b.reason == "support"
        }
        flexibility = followed_flexibility(self.flexibility, changes, supports)
        self.follows[plan_id] = supports & {c.commitment_id for c in changes}
        sandbox = await validate_plan_async(baseline, changes, flexibility)
        absorbers = sorted({c.to_person_id for c in changes if c.kind == "reassign"})
        names = {p["id"]: p["name"] for p in people}
        loads = {p: await ledger_load(self.household, p, self.day) for p in absorbers}
        counts = {p: await cover_counts(self.household, p, self.day) for p in absorbers}
        resting = {p for p in absorbers if await owes_break(self.household, p)}
        original = {c["id"]: c for c in subgraph.commitments}
        self.originals[plan_id] = {
            change.commitment_id: {
                key: original[change.commitment_id].get(key)
                for key in ("version", "owner_id", "start", "end")
            }
            for change in changes
            if change.commitment_id in original
        }
        original_owner = original.get(
            next((c.commitment_id for c in changes if c.kind == "reassign"), ""), {}
        ).get("owner_id")
        other_owners = (
            {original[c.commitment_id]["owner_id"] for c in changes if c.commitment_id in original}
            - set(absorbers)
            - {original_owner}
        )
        effective = {key: dict(value) for key, value in original.items()}
        for change in changes:
            if change.kind == "drop":
                effective.pop(change.commitment_id, None)
                continue
            row = effective.get(change.commitment_id)
            if row is None:
                continue
            if change.kind == "reassign":
                row["owner_id"] = change.to_person_id
            if change.new_start:
                row["start"] = change.new_start.isoformat()
            if change.new_end:
                row["end"] = change.new_end.isoformat()
        locations = {
            edge["from_id"]: edge["to_id"] for edge in subgraph.edges if edge["type"] == "AT"
        }
        travel = {(edge["from_id"], edge["to_id"]): edge["minutes"] for edge in subgraph.travel}
        extra_travel = 0
        for change in changes:
            if change.kind != "reassign" or change.commitment_id not in effective:
                continue
            target = effective[change.commitment_id]
            start = datetime.fromisoformat(str(target["start"]))
            earlier = [
                row
                for row in effective.values()
                if row["id"] != target["id"]
                and row["owner_id"] == change.to_person_id
                and datetime.fromisoformat(str(row["end"])) <= start
            ]
            if earlier:
                latest = max(earlier, key=lambda row: datetime.fromisoformat(str(row["end"])))
                extra_travel += travel.get(
                    (locations.get(latest["id"]), locations.get(target["id"])), 0
                )
        score = score_plan(
            changes,
            flexibility,
            extra_travel,
            len(other_owners),
            loads,
            absorbers,
            counts,
            names,
            resting,
        )
        rejected = (
            "invalid"
            if not sandbox.valid or not score.valid
            else ("fairness" if score.fairness_label else None)
        )
        if declined:
            rejected = "declined"
        plan = RankedPlan(
            plan_id=plan_id,
            changes=changes,
            sandbox=sandbox,
            score=score,
            rejected_for=rejected,
        )
        self.plans.append(plan)
        affected = await self._affected(changes)
        self.affected[plan.plan_id] = set(affected)
        self.answered[plan.plan_id] = set()
        dependents = await self.household.read(
            "UNWIND $ids AS id MATCH (:Commitment {id: id})-[:FOR]->(d:Person {is_dependent: true}) RETURN DISTINCT d.id AS id",
            {"ids": [c.commitment_id for c in changes]},
        )
        advocate_replies = []
        for row in dependents:
            dependent_id = row["id"]
            if dependent_id in self.advocates:
                reply = await self.advocates[dependent_id].review([self.trigger, *changes])
                advocate_replies.append(
                    {
                        "dependent_id": dependent_id,
                        "reply": reply.model_dump(mode="json", exclude={"flexibility"}),
                    }
                )
                self.add_message(
                    {
                        "from_agent": f"advocate:{dependent_id}",
                        "to_agent": "coordinator",
                        "kind": reply.decision.lower(),
                        "public_text": reply.public_text,
                        "commitment_id": changes[0].commitment_id,
                    }
                )
                if reply.decision != "ACCEPT" and plan.rejected_for is None:
                    plan.rejected_for = "declined"
        return {
            "plan": plan.model_dump(mode="json"),
            "breaks": jsonable(breaks),
            "affected_agents": affected,
            "advocate_replies": advocate_replies,
            "rationale": rationale,
        }

    async def finish(self, plan_ids, explanation):
        known = {p.plan_id for p in self.plans}
        if not set(plan_ids) <= known:
            raise ValueError("unknown plan id")
        missing = {
            pid: sorted(self.affected.get(pid, set()) - self.answered.get(pid, set()))
            for pid in plan_ids
        }
        missing = {pid: ids for pid, ids in missing.items() if ids}
        if missing:
            raise ValueError(f"affected agents have not approved plans: {missing}")
        self.finished = True
        self.finish_order = plan_ids
        return {"plan_ids": plan_ids, "explanation": explanation}
