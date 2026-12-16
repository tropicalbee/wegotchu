"""Propose household links and confirm private constraints at an explicit boundary."""

import json
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..graph.actor import StoreActor
from ..graph.private import PrivateStore
from ..llm.client import LLM, load_prompt


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["FOR", "REQUIRES", "AT", "DEPENDS_ON", "flexibility"]
    from_id: str = Field(min_length=1)
    to_id: str | None = None
    props: dict[str, str] = Field(default_factory=dict)
    confidence: float = Field(ge=0, le=1)
    reason: str

    @field_validator("props", mode="before")
    @classmethod
    def parse_props(cls, value):
        if isinstance(value, str):
            value = json.loads(value)
            if not isinstance(value, dict):
                # Pydantic converts ValueError to validation errors for the repair retry.
                raise ValueError("props must be an object")  # noqa: TRY004
        return value

    @model_validator(mode="after")
    def check_properties(self):
        if self.kind == "flexibility":
            if self.to_id is not None or set(self.props) != {"flexibility"}:
                raise ValueError("flexibility requires only a flexibility property and no target")
            if self.props["flexibility"] not in {"fixed", "movable", "droppable"}:
                raise ValueError("invalid flexibility")
        elif self.kind == "REQUIRES":
            if not self.to_id or set(self.props) != {"capability"}:
                raise ValueError("REQUIRES needs a target and capability")
            if self.props["capability"] not in {"driver", "supervisor", "companion"}:
                raise ValueError("invalid capability")
        elif not self.to_id or self.props:
            raise ValueError("relationship needs a target and no properties")
        return self


class ProposalSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposals: list[Proposal]


class PendingStore:
    def __init__(self, clock=time.monotonic, ttl_s=3600, max_proposals=200):
        self._people: dict[str, dict[str, Proposal]] = {}
        self._set_at = {}
        self.clock = clock
        self.ttl_s = ttl_s
        self.max_proposals = max_proposals

    def _prune(self):
        now = self.clock()
        for person, stamp in list(self._set_at.items()):
            if now - stamp >= self.ttl_s:
                self._people.pop(person, None)
                self._set_at.pop(person, None)

    def set(self, person_id: str, proposals: list[Proposal]) -> None:
        self._prune()
        self._people.pop(person_id, None)
        self._people[person_id] = {
            f"p{i}": p for i, p in enumerate(proposals[: self.max_proposals])
        }
        self._set_at[person_id] = self.clock()
        while sum(len(rows) for rows in self._people.values()) > self.max_proposals:
            oldest = min(self._set_at, key=self._set_at.get)
            self._people.pop(oldest)
            self._set_at.pop(oldest)

    def get(self, person_id: str) -> list[Proposal]:
        self._prune()
        return list(self._people.get(person_id, {}).values())

    def selected(self, person_id: str, ids: list[str]) -> list[Proposal]:
        self._prune()
        if person_id not in self._people:
            raise KeyError("unknown proposal id")
        pending = self._people[person_id]
        if len(set(ids)) != len(ids) or any(key not in pending for key in ids):
            raise KeyError("unknown proposal id")
        return [pending[key] for key in ids]

    def pop(self, person_id: str, ids: list[str]) -> list[Proposal]:
        result = self.selected(person_id, ids)
        for key in ids:
            self._people[person_id].pop(key)
        return result

    def as_dict(self) -> dict[str, list[dict]]:
        self._prune()
        return {
            person: [{"id": key, **value.model_dump()} for key, value in proposals.items()]
            for person, proposals in self._people.items()
        }

    def for_person(self, person_id: str) -> list[dict]:
        self._prune()
        return [
            {"id": key, **value.model_dump()}
            for key, value in self._people.get(person_id, {}).items()
        ]


async def _context(household: StoreActor, person_id: str) -> dict:
    people = await household.read(
        "MATCH (p:Person) RETURN p.id AS id, p.name AS name, "
        "p.is_dependent AS is_dependent, p.can_drive AS can_drive, p.has_agent AS has_agent"
    )
    if not any(p["id"] == person_id for p in people):
        raise ValueError("unknown person")
    commitments = await household.read(
        "MATCH (c:Commitment) RETURN c.id AS id, c.uid AS uid, c.title AS title, "
        "c.owner_id AS owner_id, c.start AS start, c.end AS end"
    )
    locations = await household.read("MATCH (l:Location) RETURN l.id AS id, l.name AS name")
    cares_for = await household.read(
        "MATCH (a:Person)-[:CARES_FOR]->(b:Person) RETURN a.id AS from_id, b.id AS to_id"
    )
    return {
        "person_id": person_id,
        "people": people,
        "commitments": commitments,
        "locations": locations,
        "cares_for": cares_for,
    }


class ForeignTarget(Exception):
    pass


def _check_targets(proposals, context):
    people = {context["person_id"]} | {p["id"] for p in context["people"] if p["is_dependent"]}
    commitments = {c["id"] for c in context["commitments"] if c["owner_id"] in people}
    for proposal in proposals:
        if proposal.kind == "FOR" and proposal.to_id not in people:
            raise ForeignTarget("person scope denied")
        if proposal.kind == "DEPENDS_ON" and proposal.to_id not in people | commitments:
            raise ForeignTarget("person scope denied")


def _valid(proposal: Proposal, context: dict) -> bool:
    owned = {c["id"] for c in context["commitments"] if c["owner_id"] == context["person_id"]}
    if proposal.from_id not in owned:
        return False
    if proposal.kind == "flexibility":
        return True
    label = (
        "locations"
        if proposal.kind == "AT"
        else ("commitments" if proposal.kind == "DEPENDS_ON" else "people")
    )
    return proposal.to_id in {node["id"] for node in context[label]}


async def propose(household: StoreActor, llm: LLM, person_id: str) -> list[Proposal]:
    context = await _context(household, person_id)
    prompt_context = {
        "person_id": person_id,
        "people": context["people"][:50],
        "locations": context["locations"][:50],
        "cares_for": context["cares_for"][:50],
        "commitments": [c for c in context["commitments"] if c["owner_id"] == person_id][:50],
    }
    # Targets may be other household commitments, but only this person's events are sources.
    prompt_context["dependency_targets"] = [{"id": c["id"]} for c in context["commitments"][:50]]
    response = await llm.complete_json(
        purpose="graph_builder",
        agent="graph_builder",
        schema=ProposalSet,
        system=load_prompt("graph_builder"),
        user=json.dumps(prompt_context, default=str),
    )
    result = ProposalSet.model_validate(response)
    return [p for p in result.proposals if _valid(p, context)]


async def confirm(
    household: StoreActor,
    private: PrivateStore | None,
    proposals: list[Proposal],
    person_id: str,
    *,
    flexibility: dict[str, str] | None = None,
) -> dict[str, int]:
    if private is None and (flexibility or any(p.kind == "flexibility" for p in proposals)):
        raise ValueError("person has no private agent for flexibility")
    context = await _context(household, person_id)
    if any(not _valid(p, context) for p in proposals):
        raise ValueError("proposal references an unknown or foreign commitment or target")
    _check_targets(proposals, context)
    household_statements, private_statements = [], []
    by_id = {c["id"]: c for c in context["commitments"]}
    for commitment_id, value in (flexibility or {}).items():
        if commitment_id not in by_id or by_id[commitment_id]["owner_id"] != person_id:
            raise ValueError("flexibility references an unknown or foreign commitment")
        if value not in ("fixed", "movable", "droppable"):
            raise ValueError("invalid flexibility")
    for p in proposals:
        params = {"from_id": p.from_id, "to_id": p.to_id, "owner": person_id}
        if p.kind == "flexibility":
            uid = by_id[p.from_id]["uid"] or p.from_id.split("|")[0]
            private_statements.append(
                (
                    (
                        "MERGE (c:Constraint {id: $id}) SET c.commitment_uid=$uid, "
                        "c.flexibility=$flexibility, c.alternatives_json='[]', c.private_text=$reason"
                    ),
                    {
                        "id": f"{person_id}:{uid}",
                        "uid": uid,
                        "flexibility": p.props["flexibility"],
                        "reason": private.seal(p.reason),
                    },
                )
            )
            continue
        target_label = (
            "Location" if p.kind == "AT" else ("Commitment" if p.kind == "DEPENDS_ON" else "Person")
        )
        relation = p.kind
        if p.kind == "REQUIRES":
            relation += " {capability: $capability}"
            params["capability"] = p.props["capability"]
        household_statements.append(
            (
                (
                    "MATCH (a:Commitment {id: $from_id, owner_id: $owner}), "
                    f"(b:{target_label} {{id: $to_id}}) MERGE (a)-[:{relation}]->(b)"
                ),
                params,
            )
        )
    for commitment_id, value in (flexibility or {}).items():
        uid = by_id[commitment_id]["uid"] or commitment_id.split("|")[0]
        private_statements.append(
            (
                (
                    "MERGE (c:Constraint {id: $id}) "
                    "ON CREATE SET c.commitment_uid = $uid, c.alternatives_json = $alternatives, c.private_text = $text "
                    "SET c.flexibility = $flexibility"
                ),
                {
                    "id": f"{person_id}:{uid}",
                    "uid": uid,
                    "alternatives": private.seal("[]"),
                    "text": private.seal(""),
                    "flexibility": value,
                },
            )
        )
    if household_statements:
        await household.transaction(household_statements)
    if private_statements:
        await private.transaction(private_statements)
    return {"household": len(household_statements), "private": len(private_statements)}
