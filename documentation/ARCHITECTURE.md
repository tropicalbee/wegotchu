# Architecture

wegotchu is a FastAPI backend that owns every Relate store, a React web app that renders state and sends actions, and a set of agents that read the graph through narrow tools. All logic is in Python; the web app holds none.

![How wegotchu works: a chat message is matched to a plan, traced for knock-on problems, negotiated with each person's helper, tried on in-memory copies, scored, approved and applied](../assets/architecture.svg)

## System overview

```mermaid
flowchart LR
    ICS[".ics files, links, manual plans"] --> Ingest
    Ingest --> GB["GraphBuilder agent (proposes edges)"]
    GB -->|person confirms| HS[("Household store<br/>relate-data/household")]
    Text["Disruption text"] --> Match["Embed + vector SEARCH"]
    Match --> HS
    HS --> Cascade["Cascade (Cypher)"]
    Cascade --> Coord["Coordinator"]
    Coord -->|ask| PA["Person agents"]
    PA --> PS[("Private stores<br/>relate-data/private/person")]
    Coord -->|review| Adv["Dependent advocate"]
    Coord --> Sbx["Sandbox (:memory:) + validation rules"]
    Sbx --> Score["Scorer: cost + fairness ledger"]
    Score --> Appr["Approvals"]
    Appr --> Apply["Apply: one transaction"]
    Apply --> HS
    Apply --> Out[".ics export / feed"]
    Text --> Base["Baseline: flat calendar text + same model"]
    Base --> Sbx
    HS -.read-only.-> Tools["CLI, MCP, explore, viz"]
```

## Stores and the actor pattern

There are three kinds of persistent store: the household store ([`relate-data/household/`](../relate-data/household/)), one private store per adult with an agent (`relate-data/private/<person>/`), and an auth store (`relate-data/auth/`, never committed) for invites, tokens and feed tokens.

Relate connections are bound to the thread that opened them, and a store allows one writable open at a time. The backend handles both with a store actor ([`backend/app/graph/actor.py`](../backend/app/graph/actor.py)): one dedicated thread per store opens the connection and owns it for life, and async callers send commands to a queue.

- `read()` refuses anything that `classify` does not report as read-only, and agent-facing reads must end in a `LIMIT` of 50 or less.
- `write()` and `transaction()` run with autocommit off, retry up to three times when Relate marks a conflict retryable, and return the commit bookmark. A transaction can carry guard statements whose row count must match, or the whole transaction fails.
- Every connection has a statement timeout (5 seconds by default).
- Stores flush and close on shutdown, so `graph.json` is checkpointed.

Nothing outside the actor opens a persistent store. Sandboxes are separate: they are `:memory:` graphs created and closed inside one call.

## Disruption detection

A disruption arrives as text from the family thread (`POST /chat`) or `POST /runs`. A message that names wegotchu is sorted as a change, a question or other. Other messages stay family chat and are not sent to an AI provider; a household question is still answered from the graph, and one that looks like a change gets an offer that only the sender sees. A question is answered from the household graph only, with the Cypher shown; a change starts a run. The text is embedded (`fastembed` with `BAAI/bge-small-en-v1.5` by default, 384 dimensions, or a deterministic mock embedding) and matched with a `SEARCH` over the `commitment_title` vector index, optionally filtered by owner. The parser turns the match into a change to that commitment: `extend`, `move` or `cancel`. The matched commitment, its score and the traversal that follows are all shown in the app.

With a live model, `agents/understand.py` reads a message in one call. The model sees who wrote it, the family's roles and the shared events of the next seven days (never private ones), and names the event and the change: longer, moved, cancelled, or `cover` when the event stays but somebody else has to do it. Rules in code check the answer. An event that somebody else needs is cancelled only when the message says so; otherwise the app asks. The practice model uses the word matching above.

The message also gives the day, by fixed rules in `agents/dayword.py` and without the model. A named day in the next seven wins. With no day, it is today, unless only a later day has a plan that matches. A message is stored as `PendingRun` before the run starts, so a restart shows it as interrupted and does not lose it.

## Calendars and approved plans

Each imported commitment stores whose calendar it came from (`calendar_owner`) and the times that calendar last gave (`src_start`, `src_end`). A sync compares the outside times with those. If they are the same, whatever an approved plan changed stays. If the event was moved in the outside calendar, the new time wins and the person who took it over keeps it. Only the calendar an event came from can remove it. An invitation that is in two people's calendars gives each of them a copy.

New occurrences of a weekly event copy who it is for, who has to drive and what it depends on from the occurrence before. The duty goes back to the calendar's owner, not to the person who covered once.

## Cascade

The cascade is Cypher, not a model. It starts from the changed commitment and finds, hop by hop:

- commitments of the same person that now overlap or no longer leave enough travel time ([`queries/cascade.cypher`](../queries/cascade.cypher));
- commitments that required the person whose commitment broke, where the times overlap, plus commitments that `DEPENDS_ON` a broken one ([`queries/cascade_next.cypher`](../queries/cascade_next.cypher));
- dependents whose commitment lost its driver or supervisor ([`queries/cascade_dependents.cypher`](../queries/cascade_dependents.cypher)).

Each broken commitment is written as `(Run)-[:BROKE {hop, reason}]->(Commitment)`.

## Coordinator and personal agents

The coordinator is an agent with a small tool set ([`backend/app/agents/tools.py`](../backend/app/agents/tools.py)): `match_disruption`, `find_cascade`, `find_candidates`, `ledger`, `read_graph`, `ask`, `propose_plan` and `finish`. `read_graph` is read-only and capped. By default (`COORDINATOR=guided`) the next tool call comes from a fixed procedure in `coordinator_policy.py` that looks only at earlier tool results: match, cascade, read public requirements, find candidates, ask them, ask about downstream breaks, propose and sandbox plans, confirm. With `COORDINATOR=llm` the model picks the steps. In mock mode the procedure runs against recorded replies.

A person agent (`agents/person.py`) exists for each adult with `has_agent`. It reads its own private store (constraints with flexibility and alternative times, preferences, limits, recent memories) plus the public household graph, and replies with `ACCEPT`, `REJECT` or `COUNTER` and a public sentence. The reply schema has no field for private data.

## Overrule

A person can overrule only their own agent (`POST /runs/{id}/overrule`). The old plans are declined, the run is repeated with that person's reply forced to `REJECT`, and the new run links back with `RETRY_OF`.

## Negotiation

The coordinator sends each candidate an `ask` with the commitment, the capability needed and the known conflicts. The first round asks who can cover. When a cover would break something of their own (William driving Ellie), the downstream person is asked in a second round, and an accepted counter, such as Ellie moving to 16:30, is re-traced by the cascade. Every request and reply is stored as a `Message` linked to the run, with only its public text. Limits are `LLM_MAX_CALLS_PER_RUN` calls per run and `LLM_DAILY_CALLS` per household per day.

## Dependent advocate

A dependent such as Sophie has no agent of her own. [`backend/app/agents/advocate.py`](../backend/app/agents/advocate.py) reviews a plan on her behalf using only shared household facts, never a private store. It builds the affected subgraph, runs the plan through the sandbox, and keeps the `double_booking`, `unattended_dependent` and `capability_missing` violations that mention the dependent's commitments. If there is one, it rejects the plan with that violation's text. Otherwise it accepts. It makes no model call.

## Sandbox validation

For each candidate plan, `planning/sandbox.py` reads the affected subgraph from the household store (people, locations, commitments, travel, and the `ATTENDS`, `FOR`, `REQUIRES`, `DEPENDS_ON` and `AT` edges), creates a fresh `relate.connect(":memory:")` graph, applies the plan's changes (reassign, move, drop), and runs every `.cypher` file in [`queries/validate/`](../queries/validate/):

| Rule | Catches |
|---|---|
| `double_booking.cypher` | overlaps, and gaps shorter than the travel time between places |
| `unattended_dependent.cypher` | a dependent with no free person to supervise, including a dropped commitment with no replacement |
| `fixed_moved.cypher` | a fixed commitment moved, or a non-droppable one dropped |
| `capability_missing.cypher` | a non-driver assigned to drive, or a dependent assigned to supervise |
| `dependency_order.cypher` | a commitment placed before the one it depends on, or its dependency dropped |

The sandbox is closed after the call. The household store is untouched.

## Fairness scoring

`planning/score.py` adds up change costs and a fairness term. The constants are in [`backend/app/config.py`](../backend/app/config.py).

- Reassign 2, move a movable commitment 3, drop a droppable one 4. Moving a fixed commitment, or dropping a non-droppable one, makes the plan invalid.
- 0.1 per extra travel minute, and 1 per extra person affected.
- Fairness: for each absorber, the sum of `cost x 2^(-age_days / 14)` over their `COVERED_FOR` edges ([`queries/ledger.cypher`](../queries/ledger.cypher)), times 1.5.
- A plan is labelled overloaded when an absorber has covered 3 or more times in the last 28 days.

These constants are engineering choices, tuned so the seed household gives the expected result. They are not a validated measure of household fairness. The score breakdown is stored on the plan and shown in the app. A plan rejected for fairness gets a `REJECTED_FOR {reason: 'fairness'}` edge to the person it would have overloaded.

When no other valid plan is left, `queries/` decides whether someone would be stranded: the event is for a dependent or for a person who cannot drive. Only then is the best plan that failed on fairness alone offered, marked `last_resort`. The `COVERED_FOR` edge it writes carries the mark too, and until someone else has covered, that person counts as overloaded.

## Approval and apply

Every affected person approves or declines their own part (`POST /plans/{id}/approve`, with a member token). Apply (`POST /plans/{id}/apply`) runs one transaction:

1. a guard checks that every touched commitment still has the version the plan was built on;
2. a guard checks the plan was not already applied;
3. the disruption and the plan's changes are written;
4. each touched commitment's `version` is incremented;
5. `COVERED_FOR` edges are written for reassigned work.

If a guard fails, nothing is written and the response is that the household changed and the run should be repeated. After the commit the store is flushed, and each person's private store records what they agreed to. Calendars are exported from the updated graph.

## Privacy and trust boundaries

- Members authenticate with a token from an invite link. There are no passwords. A member acts for themselves; an admin manages the family.
- Private fields (constraint text, alternatives, preferences, limits, and the title of a `busy_only` commitment) are sealed with a Fernet key per person (`relate-data/keys/`, git-ignored). The coordinator and the explore console read the household store only.
- Read results are stripped of embeddings and sealed titles before they leave the API.
- A person agent's reply is checked for overlap with the words of its own private text before it is sent. Tests assert that coordinator prompts never contain private text.
- The explore console (`POST /query`) accepts read-only Cypher with a row cap and a timeout, and is rate limited.
- Calendar link fetches have timeouts, a size limit and a redirect limit.

## Alerts, removal, backup and upgrades

- `push.py` sends Web Push alerts with fixed sentences and the app's address. Addresses are sealed in the auth store, belong to one sign-in and end with it. Only the push services of Google, Mozilla, Apple and Microsoft are accepted.
- A removed person's node becomes `FormerPerson`, so live queries no longer find it and the history keeps the name. Their encryption key is overwritten. Events they had only taken over go back to the calendar's owner.
- `tasks.py backup` needs the server stopped, because a store has one writer. The zip includes the keys. `restore` opens every store once to prove that it reads.
- `graph/migrate.py` keeps a version in the household store and runs numbered migrations when it opens. An older app refuses data from a newer one.

## Known limitations

- Isolation of private context is by architecture and guardrails. It has not had an independent security audit.
- The disclosure check compares words. It catches copying, not a paraphrase that leaks the same fact.
- The baseline (`agents/baseline.py`) can answer only `covered_by`, one reassignment. It cannot move or drop commitments or combine changes, so the comparison is against a simple calendar assistant, not a controlled test of the graph alone.
- With a live provider, a person agent sends the decrypted private context its request needs to that provider. Only `LLM_PROVIDER=mock` keeps private context on the machine.
- When the disclosure check fires, only `public_text` is replaced; the other reply fields are kept as they are.
- In guided mode the coordinator repairs the first broken requirement (`requirements[0]` in `coordinator_policy.py`, from a requirements read capped at 50 rows). A disruption that breaks several independent requirements can end with no valid plan.
- Before a plan is applied, the validation rules run again on the current calendars of the people it affects. A change in the calendar of someone the plan does not affect is not looked at. Approvals are read before the write transaction starts.
- `affected_people` goes one `DEPENDS_ON` step out from the changed commitments.
- One household per server, and one writer per store, so the backend runs as a single process.
- Cascade depth and plan search are bounded by the coordinator's steps (`COORDINATOR_MAX_STEPS` is 12) and the call caps. A hard scenario can end with no valid plan.
- With a live model, negotiation quality varies by model and from run to run.
- Approvals and notifications are in the app (`GET /me/inbox`, `GET /me/events`). Members can also turn on Web Push alerts for each device, with fixed words and no plan details. No texts or emails are sent.
