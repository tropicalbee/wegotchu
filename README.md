<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <img src="assets/logo-light.svg" alt="wegotchu logo" width="72" height="72">
</picture>

# wegotchu

**Plans break. Your family's agents fix them fairly.**

One late meeting shouldn't become someone else's bad day.

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)
![Node.js](https://img.shields.io/badge/Node.js-20.19%2B%20or%2022.12%2B-5FA04E)
![Relate 1.6.0](https://img.shields.io/badge/Relate-1.6.0-black)
![MCP server](https://img.shields.io/badge/MCP-server-black)

<img src="assets/screenshots/landing.png" alt="The wegotchu home page: Sarah's late meeting, the knock-on problems, the helpers' messages and the approved fix" width="85%">

[How it works](#how-it-works) · [Graph vs no graph](#graph-vs-no-graph) · [Quickstart](#quickstart) · [Why Relate](#why-relate) · [Privacy](#privacy)

</div>

When a family plan breaks, wegotchu finds what else breaks, asks each person's helper what they can do, and changes the calendars only after everyone affected says yes. It is built on [Relate](https://relatedb.ai) and runs with no API key for the example family. A real family needs a Groq or Gemini key (both have free tiers); see [Using a real AI model](#using-a-real-ai-model).

Try it live at [wegotchu-frontend.onrender.com](https://wegotchu-frontend.onrender.com/): choose "No invitation? Try as a new member" to join the example family. The hosted version uses the built-in practice model, not a live AI provider, so it needs no key and gives the same result every run. To try a live model, run it locally with your own key (see [Using a real AI model](#using-a-real-ai-model)). It runs on Render's free plan, so the first load can take up to a minute, and a restart resets the family.

## The problem

Families run on plans that depend on each other. One parent picks up a child. The other drives a grandparent to the clinic. An aunt fills in when both are stuck. When one plan slips, someone starts a round of texts and calls to work out who can go, usually while they are still stuck in the thing that ran late. A quick guess often breaks something else. And the answer tends to be the person who always says yes, until nobody asks them any more and everyone just assumes.

A calendar app can show that two things clash. It doesn't know that grandma can't drive, that the clinic offered her an earlier slot, or that the aunt has already given up three evenings this month. wegotchu keeps track of those things and uses them to find a fix that nobody has to feel bad about.

It is for three people in particular:

- The one who ends up coordinating. They say what went wrong in one sentence and get a checked plan back, without working out every knock-on effect in their head.
- The one who ends up covering. Their past favours count when the next fix is chosen, so being reliable stops meaning being picked every time.
- The ones who can't fix it themselves, like a child waiting at the school gate or a grandparent who can't drive. A plan that leaves a child with nobody, or takes away a ride someone needs by double-booking their driver, fails the checks and can't be applied.

Here is the example household on Tuesday 15 December 2026. Every person in it is made up.

1. Sarah's meeting runs until 18:30, so she can't pick up Sophie from school at 17:30.
2. William is free, but he is driving his mother Ellie, who can't drive, to her 17:00 appointment. If he picks up Sophie, Ellie misses it.
3. Emma could go, but she has already covered three of the last four times.

The fix that works: the clinic had quietly offered Ellie a 16:30 slot. Ellie moves to it, William drives her, then goes from the clinic to the school (10 minutes) and picks up Sophie at 17:30. Sophie is collected on time, Ellie keeps her appointment, and Emma isn't asked again.

## How it works

![How wegotchu works: a chat message is matched to a plan, traced for knock-on problems, negotiated with each person's helper, tried on in-memory copies, scored, approved and applied](assets/architecture.svg)

In short:

1. You say what happened in plain words. It works out which plan you mean and follows the knock-on problems from person to person.
2. Each person's helper, which knows only that person's private notes, says yes, no or "how about this instead". A separate helper speaks up for children.
3. Every possible plan is tried on a throwaway copy of the day and checked against the rules. Plans are scored for small changes and for fairness: a record of who covered for whom, where older favours count for less. The numbers in that score are my own settings, not a measure of fairness tested with real families (see [How fairness is scored](#how-fairness-is-scored)).
4. The people the plan touches approve it: whoever gains, loses or moves a plan, the people those plans are for, and the owners of plans that depend on a changed one (one step out). Then it is applied in one go or not at all, and each person can download an updated calendar.
5. Every choice is saved, so you can ask "why not William?" and follow the answer.

Which steps run, and in what order, is fixed in code by default (`COORDINATOR=guided`). The AI reads your message and writes each helper's reply, but the coordinating helper follows a set procedure: find the plan, trace what breaks, ask the people who could help, try the plans, score them. With `COORDINATOR=llm` the model chooses its own steps instead. Either way, the same rules check every plan.

A family can also:

- report a change for any of the next seven days ("Friday's pickup is cancelled") and ask about any of them.
- link a calendar or upload one. An approved plan stays when the calendar syncs again, and weekly pickups keep who drives.
- get a phone alert when someone needs an answer. The alert never says a name, a plan or a time. It needs an https address.
- have more than one admin, and remove someone who leaves. Their private notes can then never be read again.
- back up everything into one file and restore it.

![A fix after everyone approved it: the chosen plan, two plans that failed their checks, and the messages that led there](assets/screenshots/plan-applied.png)

## Graph vs no graph

Every time, wegotchu also asks an ordinary AI the same question, giving it only the flat calendar text a normal calendar app would show. It uses the same model, and its plan is checked by the same rules in the same throwaway copy. Both runs are saved in the graph, and `/app/compare` shows them side by side: which rules each plan broke and why.

In the example household, the flat-calendar answer is "William picks up Sophie". The checks reject it: William is already driving Ellie, who can't drive, so it double-books him and leaves Sophie with nobody at 17:30. wegotchu's plan moves Ellie to the 16:30 slot only her helper knew about, passes every check, and does not ask Emma again.

On fourteen situations with a real model (Gemini, 25 December 2026, one run each), wegotchu left a day that works in 12, and the plain assistant in 8. When somebody else had to take over a job, wegotchu solved four of six and the assistant none. These situations were also used to find faults, so take it as a check, not a benchmark.

How well it understands a message depends on the model. On 131 messages kept aside for the test, Gemini's `gemini-3.5-flash-lite` read 83% correctly and a small NVIDIA model 68%. When it is unsure, wegotchu usually asks. The tables, the misses and the limits are in [documentation/EVALUATION.md](documentation/EVALUATION.md).

What this comparison is, and what it isn't: the baseline stands in for a simple calendar assistant. It sees what a shared calendar shows and may hand over, move or drop up to three events. It cannot ask anyone, and it does not know travel times, who depends on whom, or private alternatives. So it shows what a family gets from a calendar app plus a chatbot today. It is not a controlled test of the graph alone, because wegotchu also has more ways to fix things.

## Quickstart

You need Python 3.11 or newer and Node.js 20.19+ or 22.12+. You do not need an API key for this first run. That first run plans only for the example family.

**Windows (PowerShell)**

```powershell
git clone https://github.com/tropicalbee/wegotchu.git
cd wegotchu
py tasks.py setup                     # creates backend\.venv and installs the backend
cd frontend; npm install; cd ..       # installs the web app
```

**macOS / Linux (bash)**

```bash
git clone https://github.com/tropicalbee/wegotchu.git && cd wegotchu
python3 tasks.py setup                # creates backend/.venv and installs the backend
cd frontend && npm install && cd ..   # installs the web app
```

Run it with the built-in practice model, which needs no key and plans only for the example family. Use two terminals.

**Windows (PowerShell)**

```powershell
backend\.venv\Scripts\python.exe tasks.py demo                      # terminal 1: backend on http://localhost:8000, prints one join link per person
cd frontend; npm run dev              # terminal 2: web app on http://localhost:5173
```

**macOS / Linux (bash)**

```bash
backend/.venv/bin/python tasks.py demo                 # terminal 1: backend on http://localhost:8000, prints one join link per person
cd frontend && npm run dev            # terminal 2: web app on http://localhost:5173
```

Open one of the join links printed in the first terminal (they look like `http://localhost:5173/app/join#code=...`). Sarah's is a good start. In the family chat, type "@wegotchu My weekly sync is running till 18:30". You will see the knock-on problems, the helpers' messages, the plans with their scores and checks, and buttons to approve and apply. After the plan is applied, each person can download their updated calendar from the app. Messages that don't name wegotchu are normal family chat and are not sent to an AI provider. If one looks like a change, only you see an offer to find a fix, and it goes to the AI only if you tap it.

After `setup`, run every other `tasks.py` command with the project's own Python, not the global one: `backend\.venv\Scripts\python.exe tasks.py ...` on Windows, `backend/.venv/bin/python tasks.py ...` on macOS and Linux. The global Python does not have the backend packages. If `py` is missing on Windows, use `python` for `setup`.

### Using a real AI model

A family that sets up its own household (`START_EMPTY=true`) needs this step: the practice model only knows the example family. Groq and Gemini both have free tiers; `groq` and `gemini` are in the table below.

Copy [`.env.example`](.env.example) to `.env` in the main folder. Put your key in that file and nowhere else. `.env` is never committed.

**Windows (PowerShell)**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux (bash)**

```bash
cp .env.example .env
```

Then edit `.env`:

```
LLM_PROVIDER=nvidia
NVIDIA_API_KEY=your-key
LLM_MODEL=                 # empty means the default model below
```

| Provider | Key variable | Default model |
|---|---|---|
| `nvidia` (recommended) | `NVIDIA_API_KEY` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` |
| `groq` | `GROQ_API_KEY` | `openai/gpt-oss-120b` |
| `gemini` | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` |

Then start with the settings from `.env`:

**Windows (PowerShell)**

```powershell
backend\.venv\Scripts\python.exe tasks.py demo LIVE=1
```

**macOS / Linux (bash)**

```bash
backend/.venv/bin/python tasks.py demo LIVE=1
```

A real model writes the helpers' replies, reads your message and answers questions in the chat. The order of steps is fixed by default (`COORDINATOR=guided`). Set `COORDINATOR=llm` to let the model choose its own steps.

The rules check every plan the same way whichever model you use, so a weak model can't get a broken plan applied. It can fail to find a good one, though. If a run looks wrong, run it again or try a stronger model. There are limits on how many model calls one run (`LLM_MAX_CALLS_PER_RUN`, 40) and one household per day (`LLM_DAILY_CALLS`, 400) can make. The practice model never counts.

More detail, including Docker, Linux and macOS notes, and what to do when something goes wrong, is in [documentation/SETUP.md](documentation/SETUP.md).

## Why Relate

Relate is the only database in wegotchu, and it is used because the problem is about connections: who drives whom, who looks after whom, what depends on what, who covered for whom. Relate stores those connections directly and lets you ask questions that follow them. It runs inside the app, so there is nothing to install or host separately.

wegotchu is a submission to the Relate by Neo4j Hackathon 2026 (theme "Context, Connected"). Neo4j has not endorsed it.

It is used in four ways, each chosen for a reason:

| What | How it is stored | Why |
|---|---|---|
| The family's shared plans: [`relate-data/household/`](relate-data/household/) | A folder on disk with a readable `graph.json` | It stays on disk, you can open the file and see the data, and other tools can read it while the app runs |
| What each adult keeps private: `relate-data/private/<person>/` | One folder per person | Each person's helper opens only its own folder. The coordinating helper has no way into them |
| Trying out a plan | In memory only | Each possible plan gets its own throwaway copy of the day, is checked, and is thrown away. Nothing is written to disk |
| A single shareable file: `exports/household-snapshot.rl` | One file | `tasks.py export` writes the whole household to one file you can hand to someone |

The stored connections cover people, their plans, places and travel times, who each plan is for, who has to drive or supervise, what depends on what, who covered for whom, and a record of every run: what broke, what each helper said, which plans were tried and why they passed or failed.

Other Relate features it relies on: it checks a plan is still up to date before applying it, it matches your words to the right plan by meaning, it refuses to let the AI's tools change anything, it can draw the graph, and it can be explored from Claude Code or Claude Desktop through Relate's own read-only connector. How these work, with the actual queries, is in [documentation/RELATE.md](documentation/RELATE.md).

## Ask Claude about your family graph (MCP)

Claude Code or Claude Desktop can read the household graph while you ask questions in plain words. Relate ships a read-only server for this: it can look at the graph but can't change it, and with `--read-only=live` it picks up new commits while the app runs. The repo already has the setup in [`.mcp.json`](.mcp.json):

```json
{
  "mcpServers": {
    "wegotchu-household": {
      "command": "relate",
      "args": ["serve", "--mcp", "stdio", "--database", "relate-data/household", "--read-only=live"]
    }
  }
}
```

It needs the Relate command-line tool on your path. This is separate from the Python package that `setup` installs.

**Windows (PowerShell)**

```powershell
irm https://relatedb.ai/install.ps1 | iex
```

**macOS / Linux (bash)**

```bash
curl -sSfL https://relatedb.ai/install.sh | bash
```

Open the repo folder in Claude Code (or add the same entry to Claude Desktop's MCP settings) and approve the `wegotchu-household` server. Then try:

- "Who covered for whom most often?"
- "Why wasn't William asked to do the pickup?"

Here is a real answer from Claude (Haiku) using only this server. It looked up the graph's layout first, then ran two read queries. A request to write is refused with "Only MATCH queries are allowed for read-query".

![Claude answering who covered most and why William's plan was turned down, using the wegotchu-household server](assets/screenshots/claude-mcp.png)

If Claude says the server failed to start, the `relate` command is not on your path. Open a new terminal after installing, or put the full path to the `relate` program in `"command"`.

This server reads the shared household graph only. Private notes are in separate stores that it doesn't open.

## Where the data lives

- [`relate-data/household/`](relate-data/household/): the shared household. `graph.json` is the readable copy. It ships filled in with the made-up family and some finished runs, so you can look around before running anything.
- `relate-data/private/<person>/`: one folder per adult. Private notes are scrambled with a key for each person. The keys are in `relate-data/keys/`, which is not committed; `tasks.py demo` makes new ones for the made-up family.
- [`seed/`](seed/): the made-up family and their calendars.

To look inside (on Windows, use `backend\.venv\Scripts\python.exe` in place of `backend/.venv/bin/python`):

```bash
backend/.venv/bin/python tasks.py query Q=queries/explore/ledger.cypher        # who has covered the most
backend/.venv/bin/python tasks.py query Q=queries/explore/why_rejected.cypher  # why plans were turned down
backend/.venv/bin/python tasks.py viz                                          # writes assets/household.html
```

The Explore page in the app runs the same kind of questions, read-only, and draws the answer:

![The Explore page showing the family as a graph](assets/screenshots/explore-graph.png)

The "Who covered" page shows the record of who covered for whom. Older favours count for less, so one busy week does not follow someone around:

![The Who covered page: Emma has covered 3 of the last 4 times](assets/screenshots/fairness-ledger.png)

### How fairness is scored

A plan's score is the cost of its changes plus a fairness term. Taking over someone's plan costs 2, moving a plan that can move costs 3, and dropping one that can be dropped costs 4. Extra travel adds 0.1 a minute and each extra person involved adds 1. The fairness term is the covering person's past favours, each one halving in weight every 14 days, times 1.5. Anyone who has covered 3 or more times in the last 28 days is marked as overloaded.

Someone who is overloaded is not asked while a fair plan exists. If there is none, they are asked last, and only when a child or someone who can't drive would be left without help. They are told why, and they can say no without a reason. Afterwards they get a break until someone else has covered. Work rosters follow a similar order: [cover is usually a hard rule and an even share a soft one](https://en.wikipedia.org/wiki/Nurse_scheduling_problem), and [extra work often goes first to whoever has done the least](https://lawinsider.com/clause/equalization-of-overtime/_2). The load matters too: in [a 2026 survey of siblings caring for a parent with dementia](https://journals.sagepub.com/doi/10.1177/01640275261450640), those who felt they gave more care than the others reported more depressive symptoms. The break afterwards is my own idea and has not been tested with real families.

I picked these numbers so that the example family comes out the way a person would expect. They are not drawn from research, and nobody has checked them against how real families judge what is fair. A family that sees it differently can change them in [`backend/app/config.py`](backend/app/config.py). Every plan shows its score broken down term by term, so you can see what pushed a plan up or down.

## Bringing your own calendar

In the app, a family member can upload an `.ics` file, paste a calendar link (it re-reads it every hour), or add plans by hand. wegotchu suggests how the new plans connect (who each is for, who has to drive, where it happens) and the person confirms before anything is saved. Private notes go only in that person's own folder. Uploaded files are kept in `imports/` (inside the data folder for a real family), which is not committed.

To start a real family instead of the made-up one, set `START_EMPTY=true` in `.env`. The backend prints a one-time setup link for the first adult, and your family's data goes to `relate-data-family/`, which git ignores. See [documentation/SETUP.md](documentation/SETUP.md) for calendar feeds and the optional Google Calendar link.

## More documentation

- [documentation/SETUP.md](documentation/SETUP.md): requirements, install, settings, families who live in different places, phone alerts, backups, calendars, tests, fixing problems.
- [documentation/ARCHITECTURE.md](documentation/ARCHITECTURE.md): how the parts fit together, for developers.
- [documentation/EVALUATION.md](documentation/EVALUATION.md): what was measured, how, and what it does not show.
- [documentation/RELATE.md](documentation/RELATE.md): the stored graph, the queries, and how to inspect it.

## Privacy

Each person's helper reads only that person's private folder. The coordinating helper never opens those folders, and a test checks that its prompts never contain private text. Private notes are encrypted on disk with a key for each person.

Be aware of what this does not cover:

- With a real AI model, each person's helper sends the private notes it needs for that request, decrypted, to the AI provider you chose. Only the practice model keeps everything on your machine.
- Before a helper's reply is shared, a check compares it with that person's private notes and swaps the wording for a neutral sentence if it repeats them. It catches copied words, not a reworded version of the same fact.
- It has not been independently security audited, and it is not end-to-end encrypted.

What it can't do yet: by default the helper that runs the negotiation repairs one broken requirement per run, so a disruption that breaks several unrelated things at once may end with no valid plan; when a plan is applied, the rules run again on the current calendars of the people it affects, and nobody else's; it handles one family per server; it reads calendars a week at a time; approvals happen in the app, with optional phone alerts, and it sends no texts or emails; with a real AI model the quality of the result depends on the model; and the Google Calendar link needs your own Google settings and a server reachable from the internet. The family in the examples is made up, and the repo holds no real personal data.

## Tools and AI disclosure

| Area | What I used |
|---|---|
| Database | Relate (`relate-db` 1.6.0), the only database |
| Backend | FastAPI, Pydantic, `icalendar`, `recurring-ical-events`, `cryptography`, `httpx`; `http-ece` and `py-vapid` for phone alerts |
| Embeddings | `fastembed` with `BAAI/bge-small-en-v1.5`, running on your machine |
| AI providers | NVIDIA, Groq or Gemini through the `openai` client, or the built-in practice model |
| Web app | React, Vite, TypeScript, Tailwind, shadcn/ui, lucide-react icons, Geist fonts (SIL Open Font License) |
| Design references | Vercel, Linear, Neo4j |
| AI coding tools | Claude Code (Anthropic) and Codex (OpenAI) |

> I built wegotchu with Claude Code and Codex as my coding partners. The idea, the product and design decisions, and the final say on every change were mine.
>
> *tropicalbee*

The Relate logo and mascot are not used or changed.

## License

Apache-2.0. Copyright tropicalbee. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
