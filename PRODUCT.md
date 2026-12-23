# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

React, Vite and TypeScript with Tailwind and shadcn/ui, in `frontend/`. The landing page lives at `/` and the app at `/app`, sharing one set of tokens. All logic stays in the Python backend (FastAPI); the UI renders state and sends actions. Phone use is through the responsive web UI. A native-feeling mobile layout (Apple-style patterns, notifications for approval requests) is wanted later and is undecided for now.

## Users

Primary: an adult in a busy household (a parent, a grandparent, an aunt) who shares pickups, rides, appointments and caregiving with the others. They use it when a plan breaks, often on a phone, often in a hurry: a meeting runs late and someone still has to collect a child.

Second: people evaluating the project, who install it locally and want to see the graph, the agents and the decision trail working.

## Product Purpose

When one family commitment breaks, wegotchu repairs the plan instead of only flagging the clash. It traces the knock-on effects across people, lets each adult's agent negotiate using context only that person holds, tests every candidate plan in a throwaway copy of the household graph, and applies a plan only after everyone affected approves. Success is a fixed day that does not land on the same reliable person again.

## Positioning

Family calendar apps flag a conflict and stop. wegotchu repairs it, and it tracks who has covered for whom over time, so the fix is fair. Every decision is stored as a graph path, so anyone can ask why a plan was chosen ("why not William?").

## Operating Context

Each person's real `.ics` calendar is imported. A disruption is typed in plain words ("Sarah's meeting is running till 18:30"). Agents exchange requests, accepts, rejects and counters. Each affected person approves on their own device with a member token, then the updated calendar is exported as `.ics`. Runs work with no API keys (mock mode); live LLM providers are optional.

## Capabilities and Constraints

- Household graph and per-person private graphs in Relate; private fields are encrypted at rest with a key per person; the coordinator never reads private stores.
- Cascade tracing, plan sandboxes, a fairness ledger with time decay, and a side-by-side comparison with a flat-calendar AI.
- Live run stream over SSE; a read-only Cypher explorer.
- Not built: passwords and login accounts, sending messages or emails, a chatbot interface, multi-household.

## Brand Commitments

- Name: wegotchu (lower case).
- Tagline and hook line: see the approved lines in the project memory; the core promise is that one disruption should not become someone else's problem.
- The words are warm, the way relatives talk to each other: kind when someone can't help, and thankful when they do ("William can't this time", "Thank you for taking the pickup, Emma").
- Agent activity reads like a terminal log, not chat bubbles.
- Monochrome base with one muted eucalyptus accent that appears only when the household is fixed. No navy, no purple, no colour pops.
- The Relate logo and mascot are not modified, and nothing implies Neo4j endorses the project.
- Type is Vercel's Geist (text) and Geist Mono (agent log and Cypher), chosen by tropicalbee. Figures such as times and scores use Geist with tabular numbers (the `.num` class). Components come from shadcn/ui. Cards aim for the finish of Vercel's and Linear's product cards.
- Everything borrowed or used as inspiration is credited in the README: Geist (SIL Open Font License), shadcn/ui (MIT), and Vercel, Linear and Neo4j as design references.

## Evidence on Hand

- The fictional seed household (Sarah, William, Sophie, Ellie, Emma) and one completed demo run in `relate-data/`.
- Real run output from the backend: cascade hops, agent messages, plan scores, sandbox violations, approvals.
- No customers, testimonials, usage numbers or logos exist. Never invent them.

## Product Principles

1. Fix the plan, do not just report the clash.
2. Private context stays private; agents ask, they do not read.
3. Fairness over time beats the cheapest fix today.
4. Every decision can be explained by a path in the graph.
5. Works with no keys; nothing is claimed that is not built.
