"""The coordinator's graph-driven procedure, one step at a time.

Each step reads only the tool results so far (match, cascade, the public requirement graph,
candidates, agents' replies, sandboxed plans) and names the next tool calls. It holds no family
names or scenario outcomes. Live runs use it by default (``COORDINATOR=guided``) so a model
cannot wander between tools; the per-person agents, disruption parsing and chat still use the
model. ``COORDINATOR=llm`` hands these steps to the model instead.
"""

import json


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
    broken = {b["commitment_id"] for b in results("find_cascade")[0]["result"]}
    requirements = [r for r in relationships if r["id"] in broken]
    if not requirements:
        return step(
            "There are no broken requirements to repair.",
            [("finish", {"plan_ids": [], "explanation": "No broken requirement."})],
        )
    requirement = requirements[0]
    target = requirement["id"]
    if not results("find_candidates"):
        return step(
            "Find capable people.",
            [
                (
                    "find_candidates",
                    {"commitment_id": target, "capability": requirement["capability"]},
                )
            ],
        )
    candidates = results("find_candidates")[0]["result"]
    if not results("ask"):
        actions = []
        for candidate in candidates:
            person = candidate["person_id"]
            if person == requirement["owner"]:
                continue
            request = {
                "run_id": data["run_id"],
                "round": 1,
                "commitment_id": target,
                "capability": requirement["capability"],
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
            changes = [
                {
                    "kind": "reassign",
                    "commitment_id": target,
                    "to_person_id": ask["args"]["person_id"],
                },
                *reply["counter_changes"],
            ]
            proposals.append(
                ("propose_plan", {"changes": changes, "rationale": "Candidate's public response."})
            )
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
                    }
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
                    "capability": requirement["capability"],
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
    valid = [p for p in proposals if p["result"]["plan"]["rejected_for"] is None]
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
    missing = set(winner["result"]["affected_agents"]) - acknowledged
    if missing:
        actions = []
        owners = {r["id"]: r["owner"] for r in relationships}
        owners.update(
            {r["dependency"]: r["dependency_owner"] for r in relationships if r["dependency"]}
        )
        changed = [c["commitment_id"] for c in winner["args"]["changes"]]
        for person in sorted(missing):
            own = next((cid for cid in changed if owners.get(cid) == person), target)
            request = {
                "run_id": data["run_id"],
                "round": 3,
                "commitment_id": own,
                "capability": requirement["capability"],
                "ask": "Do you accept this plan?",
                "context": {"conflicts": "[]"},
            }
            actions.append(("ask", {"person_id": person, "request": request, "plan_id": pid}))
        return step("Confirm the plan with affected agents.", actions)
    return step(
        "Finish with the scored plan.",
        [("finish", {"plan_ids": [pid], "explanation": "Lowest valid score."})],
    )
