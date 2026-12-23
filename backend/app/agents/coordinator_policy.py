"""The coordinator's graph-driven procedure, one step at a time.

Each step reads only the tool results so far (match, cascade, the public requirement graph,
candidates, agents' replies, sandboxed plans) and names the next tool calls. It holds no family
names or scenario outcomes. Live runs use it by default (``COORDINATOR=guided``) so a model
cannot wander between tools; the per-person agents, disruption parsing and chat still use the
model. ``COORDINATOR=llm`` hands these steps to the model instead.
"""

import json
from datetime import datetime

SUPPORTS_QUERY = (
    "MATCH (t:Commitment {id: $trigger})-[:DEPENDS_ON]->(s:Commitment) "
    "MATCH (p:Person {id: s.owner_id}) "
    "RETURN s.id AS id, s.owner_id AS owner, p.has_agent AS has_agent, "
    "t.start AS trigger_start, s.start AS start, s.end AS end LIMIT 50"
)


def _follow(row: dict, trigger: dict) -> dict:
    """A support goes with the trigger: dropped with it, or moved by the same time."""
    if trigger["kind"] == "drop":
        return {"kind": "drop", "commitment_id": row["id"]}
    delta = datetime.fromisoformat(trigger["new_start"]) - datetime.fromisoformat(
        row["trigger_start"]
    )
    return {
        "kind": "move",
        "commitment_id": row["id"],
        "new_start": (datetime.fromisoformat(row["start"]) + delta).isoformat(),
        "new_end": (datetime.fromisoformat(row["end"]) + delta).isoformat(),
    }


LAST_RESORT_QUESTION = (
    "You have helped a lot lately, and everyone else was tried first. "
    "Could you, just this once? It is okay to say no."
)


def _follow_question(change: dict, trigger: dict) -> str:
    """Why a support changes, in fixed words without names or titles."""
    if change["kind"] == "drop":
        return (
            "The event this belongs to was cancelled, so it is no longer needed. Is that all right?"
        )
    event = datetime.fromisoformat(trigger["new_start"])
    support = datetime.fromisoformat(change["new_start"])
    return (
        f"The event this belongs to moved to {event:%H:%M}. "
        f"Can this move with it, to {support:%H:%M}?"
    )


def guided_step(user: str) -> dict:
    data = json.loads(user)
    history = data["history"]
    calls = [call for step in history for call in step["calls"]]

    def results(name):
        return [call for call in calls if call["tool"] == name and call["ok"]]

    def step(thought, actions):
        return {
            "thought": thought,
            "calls": [{"tool": name, "args": args} for name, args in actions],
        }

    if not results("match_disruption"):
        return step("Match the disruption.", [("match_disruption", {"text": data["disruption"]})])
    match = results("match_disruption")[0]["result"]
    change = match["change"]
    trigger = {
        "kind": "drop" if change["kind"] == "cancel" else change["kind"],
        "commitment_id": match["commitment_id"],
        "new_start": change["new_start"],
        "new_end": change["new_end"],
    }
    if not results("find_cascade"):
        return step("Trace the disruption.", [("find_cascade", {"changes": [trigger]})])
    if not results("read_graph"):
        query = "MATCH (c:Commitment)-[r:REQUIRES]->(p:Person) OPTIONAL MATCH (c)-[:DEPENDS_ON]->(d:Commitment) RETURN c.id AS id, c.owner_id AS owner, r.capability AS capability, p.id AS required, d.id AS dependency, d.owner_id AS dependency_owner LIMIT 50"
        return step(
            "Inspect public requirements and dependencies.",
            [("read_graph", {"cypher": query, "params": {}})],
        )
    relationships = results("read_graph")[0]["result"]
    breaks = results("find_cascade")[0]["result"]
    supported = {b["commitment_id"] for b in breaks if b["reason"] == "support"}
    if supported and len(results("read_graph")) < 2:
        query = {"cypher": SUPPORTS_QUERY, "params": {"trigger": match["commitment_id"]}}
        return step("See what goes with it.", [("read_graph", query)])
    supports = [
        r for call in results("read_graph")[1:] for r in call["result"] if r["id"] in supported
    ]
    follow = [_follow(row, trigger) for row in supports]
    broken = {b["commitment_id"] for b in breaks if b["reason"] != "support"}
    requirements = [r for r in relationships if r["id"] in broken]
    handover = next((b for b in breaks if b["reason"] == "needs_cover"), None)
    if handover:
        cid = handover["commitment_id"]
        own = next((r for r in relationships if r["id"] == cid), None)
        # A drive carries no requirement of its own: the event that hangs on it says what it takes.
        carried = own or next((r for r in relationships if r["dependency"] == cid), None)
        dropped = match.get("dropped_person") or handover["person_id"]
        capability = carried["capability"] if carried else "companion"
        requirements = [{"id": cid, "owner": dropped, "capability": capability}]
    if not requirements and not follow:
        return step(
            "There are no broken requirements to repair.",
            [("finish", {"plan_ids": [], "explanation": "No broken requirement."})],
        )
    requirement = requirements[0] if requirements else None
    target = requirement["id"] if requirement else follow[0]["commitment_id"]
    capability = requirement["capability"] if requirement else "support"
    if requirement and not results("find_candidates"):
        return step(
            "Find capable people.",
            [
                (
                    "find_candidates",
                    {"commitment_id": target, "capability": capability},
                )
            ],
        )
    candidates = results("find_candidates")[0]["result"] if requirement else []
    if requirement and not results("ask"):
        actions = []
        for candidate in candidates:
            person = candidate["person_id"]
            if person == requirement["owner"]:
                continue
            request = {
                "run_id": data["run_id"],
                "round": 1,
                "commitment_id": target,
                "capability": capability,
                "ask": "Can you cover this commitment?",
                "context": {"conflicts": json.dumps(candidate["conflicts"])},
            }
            actions.append(("ask", {"person_id": person, "request": request}))
            actions.append(("ledger", {"person_id": person}))
        return step("Ask candidates and inspect fairness.", actions)
    asks = [r for r in results("ask") if r["args"].get("plan_id") is None]
    asked_downstream = any(a["args"]["request"].get("round") == 2 for a in asks)
    if not results("propose_plan") and not asked_downstream:
        proposals = []
        for ask in (a for a in asks if a["args"]["request"].get("round", 1) == 1):
            reply = ask["result"]["reply"]
            # A "no" is sandboxed by the ask itself (a declined plan); its breaks are read below.
            if reply["decision"] == "REJECT":
                continue
            cover = {
                "kind": "reassign",
                "commitment_id": target,
                "to_person_id": ask["args"]["person_id"],
            }
            # The plain cover is tried too, first: what it breaks is asked about in round 2
            # even when the candidate's counter offer turns out to break a rule.
            offers = [[], reply["counter_changes"]] if reply["counter_changes"] else [[]]
            for counter in offers:
                proposals.append(
                    (
                        "propose_plan",
                        {
                            "changes": [cover, *counter, *follow],
                            "rationale": "Candidate's public response.",
                        },
                    )
                )
        if not requirement:
            proposals = [
                ("propose_plan", {"changes": follow, "rationale": "What goes with it follows."})
            ]
        # When every candidate said no there is nothing to propose yet; go on to their blockers.
        if proposals:
            return step("Evaluate candidate plans.", proposals)
    proposals = results("propose_plan")
    # A declined cover (the candidate said no as things stand) still shows whose plan is in the
    # way; it is asked about and countered like any proposal.
    declined = [
        {
            "args": {
                "changes": [
                    {
                        "kind": "reassign",
                        "commitment_id": target,
                        "to_person_id": a["args"]["person_id"],
                    },
                    *follow,
                ]
            },
            "result": {
                "breaks": a["result"].get("declined_breaks", []),
                "plan": {"plan_id": a["result"]["declined_plan_id"]},
            },
        }
        for a in asks
        if a["result"].get("declined_plan_id")
    ]
    if not any(
        a["args"]["request"].get("round") == 2 and a["args"].get("plan_id") is None for a in asks
    ):
        actions = []
        seen = set()
        # A declined cover still shows whose plan is in the way: ask them too.
        for proposal in [*proposals, *declined]:
            for br in proposal["result"]["breaks"]:
                if br["reason"] != "unfulfilled_requirement" or br["person_id"] in seen:
                    continue
                seen.add(br["person_id"])
                request = {
                    "run_id": data["run_id"],
                    "round": 2,
                    "commitment_id": br["commitment_id"],
                    "capability": capability,
                    "ask": "Can you adjust this affected commitment?",
                    "context": {
                        "conflicts": json.dumps([br["commitment_id"]]),
                        "source_plan": proposal["result"]["plan"]["plan_id"],
                    },
                }
                actions.append(("ask", {"person_id": br["person_id"], "request": request}))
        if actions:
            return step("Ask about downstream breaks.", actions)
    counters = [
        a
        for a in asks
        if a["args"]["request"]["round"] == 2 and a["result"]["reply"]["counter_changes"]
    ]
    proposed_counter = any(p["args"].get("rationale") == "Downstream counter." for p in proposals)
    if counters and not proposed_counter:
        actions = []
        by_id = {p["result"]["plan"]["plan_id"]: p for p in [*proposals, *declined]}
        for ask in counters:
            source = by_id.get(ask["args"]["request"]["context"]["source_plan"])
            if not source:
                continue
            changes = list(source["args"]["changes"])
            for counter in ask["result"]["reply"]["counter_changes"]:
                changes.append(counter)
                for rel in relationships:
                    if rel["id"] == counter["commitment_id"] and rel["dependency"]:
                        changes.append(
                            {
                                "kind": "move",
                                "commitment_id": rel["dependency"],
                                "new_start": counter["new_start"],
                                "new_end": counter["new_end"],
                            }
                        )
            actions.append(
                ("propose_plan", {"changes": changes, "rationale": "Downstream counter."})
            )
        if actions:
            return step("Evaluate downstream counters.", actions)
    refused = {a["args"]["plan_id"] for a in results("ask") if a["result"].get("declined")}
    valid = [
        p
        for p in proposals
        if p["result"]["plan"]["rejected_for"] is None
        and p["result"]["plan"]["plan_id"] not in refused
    ]
    last_resort = False
    if not valid:
        if not any(c["tool"] == "last_resort" for c in calls):
            return step("Nobody can take it fairly.", [("last_resort", {})])
        offered = [r["result"]["plan_id"] for r in results("last_resort")]
        valid = [
            p
            for p in proposals
            if p["result"]["plan"]["plan_id"] in offered
            and p["result"]["plan"]["plan_id"] not in refused
        ]
        last_resort = bool(valid)
    if not valid:
        return step(
            "No valid repair is available.",
            [("finish", {"plan_ids": [], "explanation": "No valid plan."})],
        )
    winner = min(valid, key=lambda p: p["result"]["plan"]["score"]["total"])
    pid = winner["result"]["plan"]["plan_id"]
    acknowledged = {
        a["args"]["person_id"]
        for a in results("ask")
        if a["args"].get("plan_id") == pid and a["result"]["reply"]["decision"] == "ACCEPT"
    }
    followers = {r["owner"] for r in supports if r["has_agent"]}
    # The person a last resort leans on is asked in so many words; only those with a helper.
    helpers = set()
    if last_resort:
        takers = {c.get("to_person_id") for c in winner["args"]["changes"]}
        helpers = takers & {a["args"]["person_id"] for a in results("ask")}
    missing = (set(winner["result"]["affected_agents"]) | followers | helpers) - acknowledged
    if missing:
        actions = []
        owners = {r["id"]: r["owner"] for r in relationships}
        owners.update(
            {r["dependency"]: r["dependency_owner"] for r in relationships if r["dependency"]}
        )
        owners.update({r["id"]: r["owner"] for r in supports})
        changed = [c["commitment_id"] for c in winner["args"]["changes"]]
        following = {c["commitment_id"]: c for c in follow}
        for person in sorted(missing):
            own = next(
                (cid for cid in changed if cid in following and owners.get(cid) == person),
                next((cid for cid in changed if owners.get(cid) == person), target),
            )
            ask = "Do you accept this plan?"
            if own in following:
                ask = _follow_question(following[own], trigger)
            if person in helpers:
                own, ask = target, LAST_RESORT_QUESTION
            request = {
                "run_id": data["run_id"],
                "round": 3,
                "commitment_id": own,
                "capability": capability,
                "ask": ask,
                "context": {"conflicts": "[]"},
            }
            actions.append(("ask", {"person_id": person, "request": request, "plan_id": pid}))
        return step("Confirm the plan with affected agents.", actions)
    return step(
        "Finish with the scored plan.",
        [("finish", {"plan_ids": [pid], "explanation": "Lowest valid score."})],
    )
