# Setup

## Requirements

- Python 3.11 or newer (the Docker image uses 3.13)
- Node.js 20.19+ or 22.12+ (Vite 8 needs one of these), with npm
- Internet on first run with `EMBEDDINGS=local`: the embedding model downloads once
- Optional: the Relate CLI, for `relate query` and the MCP server

### Hardware

The one measurement is a peak of about 273 MB for the seed household with local embeddings, on x86 Windows and not under load. Plan for at least 1 GB of RAM free on the host. Building the Docker image needs more memory than that, because `npm ci`, the TypeScript check and the Vite build run there. A Raspberry Pi and Apple Silicon are untested. A package lookup found a `relate-db` 1.6.0 wheel for Linux on aarch64 (the `manylinux2014` tag, Python 3.13). A wheel that exists is not proof that the app runs on that board.

## Install

**Windows (PowerShell 5.1 or newer)**

```powershell
git clone https://github.com/tropicalbee/wegotchu.git
cd wegotchu
py tasks.py setup                 # use python if py is missing
cd frontend; npm install; cd ..
```

**macOS / Linux (bash)**

```bash
git clone https://github.com/tropicalbee/wegotchu.git && cd wegotchu
python3 tasks.py setup
cd frontend && npm install && cd ..
```

`setup` creates `backend/.venv` (if it is missing) and installs the backend with `pip install -e backend[dev]`. Packages go into that venv, not into your global Python.

After `setup`, run every other `tasks.py` command with the project's own Python, not the global one: `backend\.venv\Scripts\python.exe tasks.py ...` on Windows, `backend/.venv/bin/python tasks.py ...` on macOS and Linux. The global Python does not have the backend packages.

`make setup`, `make test`, `make lint` and `make smoke` (macOS and Linux) forward to `python tasks.py`; the Makefile has no other targets.

### Relate CLI (optional)

The Python package `relate-db` is installed by `setup`. The CLI is only needed for the MCP server and `relate query`.

**Windows (PowerShell)**

```powershell
irm https://relatedb.ai/install.ps1 | iex
```

**macOS / Linux (bash)**

```bash
curl -sSfL https://relatedb.ai/install.sh | bash
```

## Configuration

Copy [`.env.example`](../.env.example) to `.env` in the repo root. The backend reads `.env` from there.

```powershell
Copy-Item .env.example .env       # Windows (PowerShell)
```

```bash
cp .env.example .env              # macOS / Linux (bash)
```

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `mock` | `mock`, `nvidia`, `groq` or `gemini`; `mock` only plans for the example family, a real household needs a live provider |
| `NVIDIA_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY` | empty | key for the chosen provider |
| `LLM_MODEL` | empty | empty uses the provider default |
| `EMBEDDINGS` | `local` | `local` (fastembed, no key) or `mock` |
| `LLM_MAX_CALLS_PER_RUN` | `40` | model calls per run |
| `LLM_DAILY_CALLS` | `400` | model calls per household per local day; `0` is unlimited; mock never counts |
| `COORDINATOR` | `guided` | `guided` follows a fixed procedure; `llm` lets the model pick steps |
| `RELATE_SNAPSHOT_FORMAT` | `json` | set before a store is first created |
| `DATA_DIR`, `KEYS_DIR` | `relate-data`, `<DATA_DIR>/keys` | where stores and per-person keys live; with `START_EMPTY=true` and no `DATA_DIR`, the folder is `relate-data-family` |
| `IMPORTS_DIR` | `imports`, or `<DATA_DIR>/imports` for a real household | where uploaded `.ics` files are kept |
| `START_EMPTY` | `false` | start a real household without the seed; refused when `DATA_DIR` is the committed `relate-data` |
| `DEMO_GUESTS` | `false` | public guest admission; leave off for a real family |
| `ALLOW_RESET` | `false` | enables `POST /household/reset` |
| `PUBLIC_BASE_URL`, `FRONTEND_URL`, `PUBLIC_APP_URL` | localhost addresses | used for links, Google redirects and CORS |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | allowed web origins |
| `TRUST_PROXY`, `TRUST_PROXY_HOPS` | `false`, `1` | trust rightmost `X-Forwarded-For` hops behind a proxy |
| `BIND_HOST` | `0.0.0.0` | address the server listens on; `127.0.0.1` when a proxy on the same machine fronts it |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | empty | optional Google Calendar sync |

Keys stay in `.env`. Don't paste them into issues, logs or commits.

### Behind a proxy or tunnel

With `TRUST_PROXY=false` the app sees only the address of the proxy, so every visitor shares one rate-limit key and a few wrong invite codes lock everyone out. Behind a proxy or tunnel, set `TRUST_PROXY=true` and set `TRUST_PROXY_HOPS` to the number of proxies you run: 1 for Caddy, `tailscale serve` or cloudflared. Never expose the app's port directly while `TRUST_PROXY=true`, because then anyone can forge the forwarded address.

### HTTPS for a home server

The app speaks plain http. On a home network, bearer tokens and invite codes cross the LAN unencrypted, so for phones put a TLS proxy in front and set `PUBLIC_BASE_URL` to the https address. Caddy (`reverse_proxy localhost:8000`), `tailscale serve` or a cloudflared tunnel can do this. Then set `BIND_HOST=127.0.0.1`, `TRUST_PROXY=true` and `TRUST_PROXY_HOPS=1`. When `PUBLIC_BASE_URL` starts with `https://`, the app also sends a `Strict-Transport-Security` header. The repo's tests don't cover this setup, since nothing in them starts a proxy.

Signed-in devices stay signed in for 90 days after their last use, and never longer than 365 days from the day they joined. After that the member signs in again with a device link or, for an admin, the recovery code.

### When the family lives apart

One computer runs wegotchu and everyone opens the same address. The address the server prints works only on the home Wi-Fi, so relatives in other places need one of the ways below. The computer has to stay on: while it is off, nobody can open the app. All three ways give an https address, which phones also need for alerts.

These steps follow the providers' own docs (read in December 2026). We have not run them against wegotchu yet. For a short test, forwarding port 8000 in VS Code's Ports tab also gives an https address. It stops when VS Code closes, so it does not suit a family.

**Tailscale, a private network for the family.** Nothing is open to the internet. Everyone installs the Tailscale app and signs in with their own account.

1. Install Tailscale on the computer that runs wegotchu and on each phone. In the admin console, [invite each person](https://tailscale.com/docs/features/sharing/how-to/invite-any-user). The free Personal plan covers [6 users](https://tailscale.com/docs/account/manage-plans/free-plans-discounts.md).
2. On the console's DNS page, turn on MagicDNS and then [HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates). The computer's name then appears in a public certificate log, so don't put your family name in it.
3. On that computer, run [`tailscale serve --bg 8000`](https://tailscale.com/docs/reference/tailscale-cli/serve). It prints an address that ends in `.ts.net`.
4. In `.env`, set `BIND_HOST=127.0.0.1`, `TRUST_PROXY=true`, `TRUST_PROXY_HOPS=1`, and set `PUBLIC_BASE_URL` and `PUBLIC_APP_URL` to the `https://....ts.net` address. Restart wegotchu and send new invite links.

**Cloudflare Tunnel, a public address without opening the router.** You need [a domain on Cloudflare](https://developers.cloudflare.com/tunnel/get-started/). Create a tunnel, point its public hostname at `http://localhost:8000`, and use the same `.env` lines with your own address. Anyone can reach the sign-in page, so keep the app updated and send invite links only to the person they are for.

**A rented server (AWS, or any small VPS).** It keeps running through power cuts at home. Install Docker, copy the project there, and point a domain at the server. Then:

1. Keep port 8000 off the internet. Create `docker-compose.override.yml` next to `docker-compose.yml`:

   ```yaml
   services:
     wegotchu:
       ports: !override
         - "127.0.0.1:8000:8000"
   ```

2. Put [Caddy](https://caddyserver.com/docs/quick-starts/reverse-proxy) in front. It gets the certificate itself. The whole `Caddyfile`:

   ```
   family.example.com {
       reverse_proxy localhost:8000
   }
   ```

3. In `.env`, set `TRUST_PROXY=true`, `TRUST_PROXY_HOPS=1`, and set `PUBLIC_BASE_URL` and `PUBLIC_APP_URL` to `https://family.example.com`. Run `docker compose up -d --build`.
4. In the provider's firewall, open only ports 80 and 443, plus your own way in, such as SSH.

A household has one time zone, the one chosen when the family was set up. Relatives in another time zone see plans in the family's time.

### Opening the app from a phone

The server can serve the built app itself, so a phone needs only one address. Run `npm run build` in `frontend` without `VITE_API_URL`, then start `tasks.py serve`. When a build exists, the server prints `wegotchu on your network: http://<address>:8000/app`. Open that address on a phone on the same Wi-Fi. Give the computer a fixed address in the router (a DHCP reservation) so the link keeps working. Setup links, calendar feeds and the Google redirect follow the address the phone used. An explicit `PUBLIC_BASE_URL`, `PUBLIC_APP_URL` or `FRONTEND_URL` always wins, so set `PUBLIC_BASE_URL` to the https address when a TLS proxy fronts the app. If your `.env` came from an older `.env.example`, delete its `PUBLIC_BASE_URL`, `FRONTEND_URL` and `PUBLIC_APP_URL` lines unless you are behind a proxy, or the links keep pointing at localhost. Plain http means bearer tokens cross the LAN unencrypted; see "HTTPS for a home server" above. `tasks.py demo` and `tasks.py dev` listen on this computer only; add `HOST=0.0.0.0` to let the LAN in. For `demo` that also opens guest admission to the LAN, so use it only on a network you trust.

## Run with Docker

One image holds the API and the built app. You need Docker with Compose 2.24 or newer.

```powershell
Copy-Item .env.example .env       # Windows (PowerShell); use cp on macOS and Linux
docker compose up -d --build
docker compose logs -f
```

Put the provider and key in `.env` first (see "Live providers"). The key is read from `.env` when the container starts and is not in the image. To change it, edit `.env` and run `docker compose up -d` again. The first start prints a one-time setup link in the logs. Open `http://localhost:8000/app`. Phones use `http://<computer address>:8000/app`; give the computer a fixed address in the router. The connection is plain http, so see "HTTPS for a home server".

Compose sets `PUBLIC_APP_URL` to `http://localhost:8000`, which is right on the machine itself. If the family runs the container on a separate server, set `PUBLIC_APP_URL=http://<server address>:8000` in `.env`, or the setup link will not open from other devices. Compose also fixes `START_EMPTY=true`, `DATA_DIR=/data`, `BIND_HOST` and `PORT` whatever `.env` says.

The stores, the encryption keys and the uploaded calendars live in the `wegotchu-data` volume, mounted at `/data`. To back it up, run `docker compose stop`, then `docker compose cp wegotchu:/data ./wegotchu-backup`, then `docker compose start`. Copying a live store can give a broken copy. Deleting the volume deletes the family's data and the keys that unlock it.

`restart: unless-stopped` restarts the app after a crash, and starts it after a reboot when Docker itself starts at boot. The container's health status comes from `/readyz`, which checks that every store answers. Docker marks a failing container `unhealthy` but does not restart it for that. `docker compose stop` sends SIGTERM and waits up to 40 seconds so the stores flush. `docker kill`, or pulling the plug, skips the flush.

## Start at boot

This is for a computer running the app without Docker. The repo never runs any of these commands for you.

**Linux (systemd).** Copy [`deploy/wegotchu.service`](../deploy/wegotchu.service), fix the user and the paths in it, then run:

```bash
sudo cp deploy/wegotchu.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wegotchu
journalctl -u wegotchu -f        # logs
```

The one-time setup link appears in that `journalctl` output on the first start.

**Windows (PowerShell).** Run this once, after changing both paths:

```powershell
$repo = 'C:\wegotchu'
$action = New-ScheduledTaskAction -Execute "$repo\backend\.venv\Scripts\python.exe" -Argument "`"$repo\tasks.py`" serve" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName wegotchu -Action $action -Trigger $trigger -Settings $settings
```

The task starts when that user signs in. Starting before sign-in needs an elevated prompt, which the repo does not script. The settings matter on a home server: Task Scheduler stops a task after 72 hours and does not start it on battery unless you say otherwise, and the lines above turn both off. Ending the task in Task Scheduler is a hard stop, which skips the flush. Before an update, press Ctrl+C in the server's console window instead.

On SIGTERM the app flushes its stores. It first waits at most 20 seconds for open requests to finish.

## Mock mode

Mock mode needs no key and no network once dependencies are installed. It plans only for the made-up example family and is what the tests use.

**Windows (PowerShell)**: two terminals.

```powershell
backend\.venv\Scripts\python.exe tasks.py demo
cd frontend; npm run dev
```

**macOS / Linux (bash)**: two terminals.

```bash
backend/.venv/bin/python tasks.py demo
cd frontend && npm run dev
```

`demo` sets `LLM_PROVIDER=mock`, `EMBEDDINGS=mock` and `DEMO_GUESTS=true`, builds [`relate-data/`](../relate-data/) from [`seed/`](../seed/) if it is missing, prints one join link per adult, and starts the backend on `127.0.0.1:8000`. The web app runs on port 5173 and calls the backend at `http://localhost:8000` (override with `VITE_API_URL`).

Each disruption also runs the flat-calendar baseline with the same model, checked by the same rules.

## Live providers

A real family uses one of these; the table below lists the key variable for each. Set the provider and key in `.env`, then run `backend\.venv\Scripts\python.exe tasks.py demo LIVE=1` (Windows) or `backend/.venv/bin/python tasks.py demo LIVE=1` (macOS and Linux). That keeps the provider, key and embeddings from `.env`.

| Provider | Key variable | Default model | Endpoint |
|---|---|---|---|
| `nvidia` (recommended) | `NVIDIA_API_KEY` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | `https://integrate.api.nvidia.com/v1` |
| `groq` | `GROQ_API_KEY` | `openai/gpt-oss-120b` | `https://api.groq.com/openai/v1` |
| `gemini` | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` | `https://generativelanguage.googleapis.com/v1beta/openai/` |

The model decides how well negotiation goes. Plans are always validated by the same Cypher rules, so a weak model can't get a broken plan applied, but it can accept a request without offering the change that would free them, or reject without a counter. The coordinator then has fewer options and may end with no valid plan. Run it again or use a stronger model.

## Demo walkthrough

1. Run the demo and `npm run dev` as above.
2. Open Sarah's join link from the terminal.
3. In the family thread, type "@wegotchu My weekly sync is running till 18:30". The practice model matches by words, so name the plan as the calendar does; a live model also understands "my meeting". Messages that don't name wegotchu are normal family chat and are not sent to an AI provider. If one looks like a change, only you see an offer to find a fix, and it goes to the AI only if you tap it.
4. Expected result on the seed household:
   - the disruption matches Sarah's meeting;
   - the cascade lists Sophie's pickup at hop 1 and, once a cover is proposed, the downstream break at hop 2 (Ellie's appointment if William takes the pickup);
   - Emma is not chosen, because her recent covers weigh against her in the ledger;
   - the plan that wins moves Ellie's appointment to 16:30, has William drive her, then collect Sophie at 17:30, and passes every sandbox rule.
5. Approve as each affected person (use their join links), then apply.
6. Press Download in the app to get that person's updated `.ics` calendar.
7. Open `/app/compare` to see the baseline run for the same disruption, and `/app/explore` to ask why a plan was rejected.

With a live model the wording and order of messages vary between runs.

## Calendar integration

- `.ics` import: in the app, upload a file. The file is read, the GraphBuilder agent proposes how the commitments connect, and nothing is written until the person confirms. Files are kept in `imports/` (git-ignored). The API is `POST /household/import-ics` and `POST /builder/propose/{person_id}`, `POST /builder/confirm`.
- Calendar link: `PUT /me/calendar-link` takes an HTTPS `.ics` link without sign-in details. It syncs every 60 minutes, or on demand with `POST /me/calendar-link/sync`.
- Calendar feed: `POST /me/calendar-feed` returns a private feed URL, a `webcal://` URL and a Google Calendar subscribe link. The feed is served at `/calendar/<token>.ics`. Revoke it with `DELETE /me/calendar-feed`.
- Google sync (optional): set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REDIRECT_URI` in `.env`. Google must be able to reach `PUBLIC_BASE_URL`, so localhost works only if your OAuth client allows it. The flow starts at `/google/connect`.
- Manual plans: `POST /me/commitments`, up to a week ahead. Weekly and weekday plans keep repeating.
- An approved plan stays when a calendar syncs again. If the event itself is moved in the outside calendar, the new time wins. Google calendars are not changed by the sync, so the event keeps its old time there; use the feed or the export to see the result.

To start a real household instead of the seed, set `START_EMPTY=true`. The backend prints a one-time setup link for the first admin. If that admin loses access, stop the server and run `tasks.py recovery-code`. To invite someone from the command line: `tasks.py invite PERSON=<id>`. A real household also needs a live provider (Groq and Gemini have free tiers): with `START_EMPTY=true` and `LLM_PROVIDER=mock` the server prints a notice at start and the family setup screen shows it.

A real household's data goes to `relate-data-family/` in the project folder, which git ignores, and the backend prints that path at startup. Once that folder holds a household, the server keeps using it even after `START_EMPTY` goes back to false. Uploaded calendar files go in `imports/` inside the data folder, so a Docker `/data` volume keeps them too.

To use another folder, set `DATA_DIR` to one outside the project or to one named `relate-data-<name>`, which git also ignores. The server refuses to start when `DATA_DIR` is the project folder itself (a blank `DATA_DIR=` line means that) or a folder inside the committed `relate-data/`, when `IMPORTS_DIR` is blank, and when `START_EMPTY=true` points at `relate-data/`. It cannot catch a real household that was set up in `relate-data/` with `START_EMPTY` left false, so keep real data out of that folder.

## Testing and validation

Shown for bash. On Windows, use `backend\.venv\Scripts\python.exe` in place of `backend/.venv/bin/python`, and run the `cd frontend` commands as separate lines.

```bash
backend/.venv/bin/python tasks.py test      # backend pytest suite
backend/.venv/bin/python tasks.py lint      # ruff check and format check
backend/.venv/bin/python tasks.py smoke     # re-checks the Relate behaviour the app relies on
cd frontend && npm test    # vitest
cd frontend && npm run typecheck
```

The backend tests cover the store actors, cascade, sandbox rules, scoring, privacy, apply and an end-to-end mock run. Test stores are built under `.scratch/`, not in [`relate-data/`](../relate-data/).

## Backup, restore and upgrades

Stop the server first, then run (on Windows, use `backend\.venv\Scripts\python.exe`):

```bash
backend/.venv/bin/python tasks.py backup
backend/.venv/bin/python tasks.py restore FROM=backups/<file>.zip DIR=relate-data-restored
```

`backup` writes one zip with the stores, the keys and the uploaded calendars to `backups/`, which git ignores. Anyone who has this file can read the private notes, so keep it somewhere safe. `restore` only writes into a new or empty folder. To use the restored data, set `DATA_DIR` to that folder and start the server. With Docker, use the copy commands in "Run with Docker".

Make a backup before you update wegotchu. On start, a newer version upgrades the stored data by itself. An older version refuses to open data that a newer one has already upgraded.

## Alerts on phones

A member can turn on "Alerts when wegotchu is closed" in Settings, for each device. Alerts need an https address (see "When the family lives apart"). On an iPhone, add wegotchu to the home screen first and turn alerts on from there. An alert travels through the push service of Apple, Google, Mozilla or Microsoft. It carries one of three fixed sentences, such as "Someone could use a hand", and never a name, a plan or a time.

## Removing a person

An admin can remove someone from the family page. They are signed out, their own plans leave the calendar, and their private notes can never be read again. This cannot be undone. A pickup they had taken over goes back to the person it came from. Their name stays in "Who covered". A backup made earlier still holds their notes.

## Resetting household data

`tasks.py reset` refuses to run if the stores already exist, so it never overwrites by accident. To rebuild, move or remove [`relate-data/`](../relate-data/) yourself first (this loses every run, approval and key in it), then (on Windows, use `backend\.venv\Scripts\python.exe`):

```bash
backend/.venv/bin/python tasks.py reset                  # seed household
backend/.venv/bin/python tasks.py reset EMPTY=1          # empty household, prints a setup link
backend/.venv/bin/python tasks.py reset --out some/dir   # build somewhere else
```

If you have changed the committed [`relate-data/`](../relate-data/), check what you want to keep before removing it.

`POST /household/reset` does the same inside a running server, but only for an admin and only with `ALLOW_RESET=true`.

## Troubleshooting

- `storage locked`: Relate allows one writer per store. Stop any running backend before `reset`, `setup-code`, `recovery-code` or `invite`, and don't open [`relate-data/household`](../relate-data/household) with a second writer.
- The web app shows "Can't reach wegotchu": the backend is not on port 8000, or `VITE_API_URL` points elsewhere.
- Join link rejected: codes are single use and expire. Run `tasks.py demo` again to print fresh links, or `tasks.py invite PERSON=<id>`.
- Missing key errors for a private store: `relate-data/keys/` is git-ignored. On a fresh clone `tasks.py demo` recreates keys for the fictional seed household only.
- Live run ends with no valid plan: see "Live providers"; retry or change model. A provider error usually means a wrong key variable for the chosen `LLM_PROVIDER`.
- First live run is slow: `EMBEDDINGS=local` downloads the embedding model once. Use `EMBEDDINGS=mock` to skip it.
- Port 5173 busy: the Vite dev server uses `strictPort`, so it fails instead of picking another port. Free the port.
