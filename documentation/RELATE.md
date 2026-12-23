# Relate in wegotchu

wegotchu was built for the Relate by Neo4j Hackathon 2026 (theme "Context, Connected"). It uses [Relate](https://relatedb.ai) as its only database. Neo4j has not endorsed the project, and the Relate logo and mascot are not used or altered.

## Why Relate

The questions this app asks are about relationships: who is required by what, who a commitment is for, how far apart two places are, what depends on what, who covered for whom. Those are traversals, and the answers need to be explainable afterwards. A graph database also lets the decision trail live in the same place as the data it is about, so "why not William?" is a query and not a log search.

Relate fits the shape of the project in specific ways. It is embedded, so there is no server to run. A store can be a directory with a readable JSON snapshot that stays in the repo. Opening a store in memory costs almost nothing, which makes one throwaway graph per candidate plan practical. And `classify` tells you whether a Cypher statement reads or writes without running it, which is how agent tools are kept read-only.

## Storage modes

| Store | Mode | Why |
|---|---|---|
| [`relate-data/household/`](../relate-data/household/) | Directory store, JSON snapshot | Persistent and diffable. A read-only connection can open it beside the app's writer (it sees the graph as of when it opened); the MCP server's `--read-only=live` flag streams new commits |
| `relate-data/private/<person>/` | Directory store, one per person | Each person's constraints in their own graph, opened only by that person's agent |
| Plan sandboxes | `:memory:` | One throwaway graph per candidate plan |
| `exports/household-snapshot.rl` | Single file | Portable copy made by `tasks.py export` |

`RELATE_SNAPSHOT_FORMAT=json` must be set before a directory store is first created; the codec is fixed in `manifest.json` at that point. A store must be closed or flushed before its files are committed (`tasks.py checkpoint`).

## Graph schema

Constraints make `Person`, `Commitment`, `Location`, `Run`, `Plan`, `Household` and `ChatMessage` ids unique. The household store holds:

- Nodes: `Person` (role, `can_drive`, `is_dependent`, `has_agent`), `Commitment` (start, end, owner, kind, visibility, source, `version`, embedding), `Location`, `Disruption`, `Run`, `Message`, `Plan`, `Change`, `Violation`, `Approval`.
- Nodes that keep history or state: `RemovedCommitment` and `FormerPerson` (relabelled, so live queries skip them and old decisions still resolve), `PendingRun` (a message whose run is not written yet) and `Meta` (the version of the stored data).
- An imported `Commitment` also has `calendar_owner`, `src_start` and `src_end`, which let a calendar sync keep what an approved plan changed.
- Plan structure: `(Person)-[:ATTENDS]->(Commitment)`, `(Commitment)-[:FOR]->(Person)` for a dependent, `(Commitment)-[:REQUIRES {capability}]->(Person)` for the driver, supervisor or companion, `(Commitment)-[:AT]->(Location)`, `(Location)-[:TRAVEL {minutes}]->(Location)` in both directions, `(Commitment)-[:DEPENDS_ON]->(Commitment)`, `(Person)-[:CARES_FOR]->(Person)`.
- Fairness: `(Person)-[:COVERED_FOR {date, cost, run_id}]->(Person)`.
- Provenance: `(Run)-[:TRIGGERED_BY]->(Disruption)`, `(Disruption)-[:AFFECTS]->(Commitment)`, `(Run)-[:BROKE {hop, reason}]->(Commitment)`, `(Run)-[:HAS_MESSAGE]->(Message)`, `(Message)-[:ABOUT]->(Commitment)`, `(Run)-[:PROPOSED]->(Plan)`, `(Plan)-[:HAS_CHANGE]->(Change)`, `(Plan)-[:VIOLATES]->(Violation)`, `(Plan)-[:REJECTED_FOR {reason}]->(Person)`, `(Plan)-[:CHOSEN_OVER]->(Plan)`, `(Plan)-[:APPROVED_BY]->(Approval)`.

Each private store holds `Constraint` (flexibility, alternatives, private text), `Preference`, `Limit` and `Memory` nodes. Their text fields are encrypted with a per-person key. The full list of labels in a given store is one query away: `tasks.py query Q=queries/explore/schema.cypher`.

## Dependency traversal

The cascade query ([`queries/cascade.cypher`](../queries/cascade.cypher)) finds commitments of the same person that clash with a changed one, either by overlapping or by not leaving enough time to travel between the two places:

```cypher
UNWIND $changed AS a
UNWIND $effective AS b
MATCH (ca:Commitment {id: a.id})-[:AT]->(la:Location)
MATCH (cb:Commitment {id: b.id})-[:AT]->(lb:Location)
OPTIONAL MATCH (la)-[ab:TRAVEL]->(lb)
OPTIONAL MATCH (lb)-[ba:TRAVEL]->(la)
WITH a, b, coalesce(ab.minutes, 0) AS ab_minutes, coalesce(ba.minutes, 0) AS ba_minutes
WHERE a.id <> b.id AND a.owner_id = b.owner_id
  AND ((datetime(a.start) < datetime(b.end) AND datetime(b.start) < datetime(a.end))
    OR (datetime(a.end) <= datetime(b.start) AND duration.between(datetime(a.end), datetime(b.start)).minutes < ab_minutes)
    OR (datetime(b.end) <= datetime(a.start) AND duration.between(datetime(b.end), datetime(a.start)).minutes < ba_minutes))
RETURN DISTINCT b.id AS commitment_id, b.owner_id AS person_id
```

`$changed` and `$effective` are the changed commitments and the household's commitments with the plan so far applied, passed in as parameters. The next hop ([`queries/cascade_next.cypher`](../queries/cascade_next.cypher)) follows `REQUIRES` and `DEPENDS_ON`:

```cypher
UNWIND $broken AS broken
UNWIND $effective AS target
MATCH (b:Commitment {id: broken.commitment_id}), (c:Commitment {id: target.id})
MATCH (c)-[:REQUIRES]->(p:Person {id: broken.person_id})
WHERE c.id <> b.id AND datetime(target.start) < datetime(broken.end) AND datetime(broken.start) < datetime(target.end)
RETURN DISTINCT c.id AS commitment_id, target.owner_id AS person_id, 'unfulfilled_requirement' AS reason
UNION
UNWIND $broken AS broken
UNWIND $effective AS target
MATCH (b:Commitment {id: broken.commitment_id})<-[:DEPENDS_ON]-(c:Commitment {id: target.id})
RETURN DISTINCT c.id AS commitment_id, target.owner_id AS person_id, 'dependency_broken' AS reason
```

## In-memory simulations

[`backend/app/planning/sandbox.py`](../backend/app/planning/sandbox.py) opens `relate.connect(":memory:")`, loads the affected subgraph, applies the plan, and runs each rule file in [`queries/validate/`](../queries/validate/). For example [`queries/validate/capability_missing.cypher`](../queries/validate/capability_missing.cypher):

```cypher
MATCH (c:Commitment)-[r:REQUIRES]->(p:Person)
WHERE (r.capability = 'driver' AND p.can_drive = false)
   OR (r.capability IN ['supervisor', 'companion'] AND p.is_dependent = true)
RETURN 'capability_missing' AS rule, p.name + ' cannot fulfil ' + r.capability + ' for ' + c.title AS message
```

The other rules are `double_booking`, `unattended_dependent`, `fixed_moved` and `dependency_order`. They are plain files, so you can read exactly what a plan is held to.

## Vector search

The index is created with the household schema:

```cypher
CREATE VECTOR INDEX commitment_title IF NOT EXISTS FOR (c:Commitment) ON (c.emb)
WITH [c.owner_id] OPTIONS {indexConfig: {`vector.dimensions`: 384, `vector.similarity_function`: 'cosine'}}
```

A disruption is matched from [`backend/app/agents/disruption.py`](../backend/app/agents/disruption.py), then the match is joined to its place and owner, so the search feeds straight into traversal:

```cypher
MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title FOR $q LIMIT 50) SCORE AS score
MATCH (c)-[:AT]->(l:Location)
MATCH (p:Person {id: c.owner_id})
RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id,
       c.start AS start, c.end AS end, p.name AS person, l.name AS location, score
ORDER BY score DESC
```

When a person is named, the query adds `WHERE c.owner_id = $owner` inside `SEARCH`, which works because `owner_id` is in the index's `WITH` list.

## Fairness ledger

Each applied reassignment writes a `COVERED_FOR` edge from the person who covered to the person they covered for, with a date and a cost. Load decays with a 14-day half-life ([`queries/ledger.cypher`](../queries/ledger.cypher)):

```cypher
MATCH (p:Person {id: $pid})-[c:COVERED_FOR]->()
WHERE c.date <= date($today)
RETURN coalesce(sum(c.cost * 2.0 ^ (-duration.inDays(c.date, date($today)).days / $half_life)), 0.0) AS load
```

The scorer multiplies that load by 1.5 and adds it to the plan's score. The half-life and the weight are settings in `backend/app/config.py`, chosen for the seed household, not measured. The Explore preset [`queries/explore/ledger.cypher`](../queries/explore/ledger.cypher) shows covers and decayed load per person.

## Decision provenance

A run stores what it did. The "why was a plan turned down" preset ([`queries/explore/why_rejected.cypher`](../queries/explore/why_rejected.cypher)) reads it back:

```cypher
MATCH (r:Run)
WHERE $run_id IS NULL OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[:PROPOSED]->(p:Plan)
OPTIONAL MATCH (p)-[rejection:REJECTED_FOR]->(person:Person)
OPTIONAL MATCH (p)-[:VIOLATES]->(v:Violation)
WITH p, rejection, person, v
WHERE rejection IS NOT NULL OR v IS NOT NULL
RETURN p.id AS plan_id, rejection.reason AS reason, v.rule AS rule,
       v.message AS message, person.name AS person
ORDER BY plan_id, person, rule
```

`GET /runs/{id}/why/{person_id}` returns the same kind of answer for one person.

## Graph versus no graph

Every run also records a baseline: the same model is given the visible calendars as flat text and asked who should cover. Its answer is parsed, then run through the same sandbox and the same rule files. Violations are stored as `VIOLATES` edges on the baseline's plan, under a `Run {mode: 'baseline'}`. Because both runs live in the graph, the comparison is a query over stored data and not a claim in a README. The compare screen at `/app/compare` is where the two runs are shown. The baseline answers with one person to cover (`covered_by`), so it cannot move or drop a commitment or combine changes; the comparison is against a simple calendar assistant, not a controlled test of the graph alone.

## Inspecting the stored graph

Shown for bash. On Windows, use `backend\.venv\Scripts\python.exe` in place of `backend/.venv/bin/python`.

```bash
backend/.venv/bin/python tasks.py query Q=queries/explore/schema.cypher        # labels and counts
backend/.venv/bin/python tasks.py query Q=queries/explore/ledger.cypher
backend/.venv/bin/python tasks.py query Q=queries/explore/last_run_cascade.cypher
backend/.venv/bin/python tasks.py query Q=queries/explore/run_messages.cypher
backend/.venv/bin/python tasks.py query Q=queries/explore/why_rejected.cypher
backend/.venv/bin/python tasks.py query Q=queries/explore/dependents.cypher
backend/.venv/bin/python tasks.py viz                                          # writes assets/household.html
backend/.venv/bin/python tasks.py export                                       # writes exports/household-snapshot.rl
```

`query` accepts `RUN_ID=<id>` for the run-based presets and `DIR=<store parent>` to point at another data directory. [`relate-data/household/graph.json`](../relate-data/household/graph.json) is readable as text. [`queries/explore/household_graph.cypher`](../queries/explore/household_graph.cypher) returns nodes and edges for the Explore page's graph view, which `relate.viz` draws.

![The Explore page showing the household graph drawn by relate.viz](../assets/screenshots/explore-graph.png)

## Relate CLI and MCP

With the Relate CLI installed:

```bash
relate query "MATCH (p:Person)-[c:COVERED_FOR]->() RETURN p.name, count(c)" --database relate-data/household --mode table
relate serve --mcp stdio --database relate-data/household --read-only=live
```

The repo's [`.mcp.json`](../.mcp.json) registers the second command as `wegotchu-household`, so Claude Code or Claude Desktop opened in this folder can ask questions of the live household graph. The server exposes `read_cypher` and `get_schema` and is read-only. The private stores are not part of that configuration.

Tested on 2026-12-12 with Relate CLI v1.6.0: Claude (Haiku) answered "who covered most" and "why not William" through `get_schema` and `read_cypher` only, and a `CREATE` sent through `read_cypher` was refused with "Only MATCH queries are allowed for read-query". The `relate` command must be on your path; otherwise put the full path to the program in [`.mcp.json`](../.mcp.json).

## Relate features used

| Feature | Where |
|---|---|
| Directory store with JSON snapshot | household store |
| Per-person directory stores | private stores |
| `:memory:` stores | plan sandboxes (`planning/sandbox.py`) |
| Single-file `.rl` store | `tasks.py export` |
| Transactions with guard checks, optimistic `version` | apply (`planning/apply.py`) |
| Uniqueness constraints | `graph/schema.py` |
| Temporal Cypher (`datetime`, `duration.between`, `duration.inDays`) | cascade, validation, ledger |
| Vector index and `SEARCH` | disruption match |
| `classify` | read-only agent tools and explore console (`graph/actor.py`) |
| Statement timeouts | every store actor |
| `relate.viz` | Explore graph view, `tasks.py viz` |
| MCP server and CLI | [`.mcp.json`](../.mcp.json), queries from a coding agent |
