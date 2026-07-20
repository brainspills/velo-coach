# velo-coach

A personal service that syncs your **Garmin Connect** health data into a database
and exposes it to a **ChatGPT Custom GPT** via **Actions** (OpenAPI). Ask ChatGPT
things like *"How did I sleep this week and what's my training readiness today?"*
and it queries your own data.

Built on [`garmy`](https://github.com/bes-dev/garmy) (unofficial Garmin client),
FastAPI, Supabase (Postgres), Render, and GitHub Actions — all on free tiers.

```
GitHub Actions (cron)                         Render (free web service)
  garmy → Garmin (via stored tokens)            FastAPI  ── reads ──┐
        │ writes                                 + Bearer-key auth  │
        ▼                                                 ▲         ▼
     Supabase (Postgres)  ◀── reads ────────────────────┘     Supabase
        ▲                                                        (Postgres)
  keep-warm pinger ──► Render /health   ChatGPT Custom GPT (Actions) ──┘
```

Credentials never mingle: **Garmin login happens once locally** (MFA handled
there); the resulting OAuth tokens go to GitHub Actions. **Render only ever
reads** the database — it holds no Garmin credentials.

---

## What data is available

All 11 garmy metrics: `sleep`, `hrv`, `heart_rate`, `stress`, `steps`,
`body_battery`, `respiration`, `calories`, `daily_summary`, `training_readiness`,
and `activities`. Dense per-minute arrays are dropped; headline numbers are kept.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness + last sync time (no auth) |
| `GET /overview?date=` | One-day snapshot across all metrics (best single call) |
| `GET /metrics/{metric}?date=&full=` | One metric for one day |
| `GET /metrics/{metric}/range?start=&end=&days=` | One metric over a range (≤31 days) |
| `GET /trends?metric=&days=` | min/avg/max/latest over N days (2–90) |
| `GET /activities?days=&limit=` | Recent workouts (HR, training effect, load) |

All routes except `/health` require `Authorization: Bearer <VELO_API_KEY>`.

---

## Setup

### 0. Prerequisites
- A Garmin Connect account (note if it has MFA enabled — handled below).
- Python 3.10+ locally (`uv` recommended).
- Free accounts: [Supabase](https://supabase.com), [Render](https://render.com),
  GitHub, and ChatGPT (Custom GPTs require a paid ChatGPT plan).

### 1. Supabase (data store)
1. Create a new Supabase project.
2. In the **SQL Editor**, paste and run [`schema.sql`](schema.sql).
3. Get the connection string: **Project Settings → Database → Connection string**.
   Use the **Transaction pooler** (host contains `pooler`, port `6543`). This is
   your `SUPABASE_DB_URL`.

### 2. Local install
```bash
git clone <your repo> velo-coach && cd velo-coach
uv venv && uv pip install -e .
cp .env.example .env      # then fill it in
```
Generate an API key for the service:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"   # -> VELO_API_KEY
```
Fill `.env`: `SUPABASE_DB_URL`, `VELO_API_KEY`, and (for token minting only)
`GARMIN_EMAIL` / `GARMIN_PASSWORD`.

### 3. Mint Garmin tokens (once, locally — handles MFA)
```bash
python scripts/mint_tokens.py > garmy_tokens.txt
```
This logs into Garmin (prompting for an MFA code if needed), saves tokens to
`~/.garmy`, and writes the portable `GARMY_TOKENS` blob to `garmy_tokens.txt`.
Keep that file secret and out of git (it's git-ignored). Re-run when the refresh
token eventually expires.

### 4. Local smoke test
```bash
# one-time backfill (also proves Garmin + Supabase both work)
python -m velo.sync --backfill 7

# run the API and try it
uvicorn velo.api:app --reload
curl "http://localhost:8000/health"
curl -H "Authorization: Bearer $VELO_API_KEY" \
     "http://localhost:8000/overview?date=$(date -v-1d +%F 2>/dev/null || date -d yesterday +%F)"
```
Confirm rows exist in Supabase:
`select metric, count(*) from garmin_metrics group by 1;`

### 5. GitHub Actions (scheduled sync)
1. Push this repo to GitHub.
2. **Settings → Secrets and variables → Actions → Secrets**, add:
   - `GARMY_TOKENS` — paste the single line from `garmy_tokens.txt`.
   - `SUPABASE_DB_URL` — your pooled connection string.
3. Under **Variables**, add `RENDER_URL` (your Render base URL, filled in step 6).
4. **Actions** tab → run **sync-garmin** manually (`Run workflow`), optionally
   with a `backfill_days` value, to verify a green run. It then runs every 3h.

### 6. Deploy the API to Render
Option A — **Blueprint**: point Render at this repo; it reads
[`render.yaml`](render.yaml). Option B — create a Web Service manually:
- Build: `pip install .`  ·  Start: `uvicorn velo.api:app --host 0.0.0.0 --port $PORT`
- Health check path: `/health`  ·  Plan: Free

Set environment variables in the Render dashboard:
- `SUPABASE_DB_URL` — pooled connection string
- `VELO_API_KEY` — the same key you generated
- `PUBLIC_URL` — the service's URL, e.g. `https://velo-coach.onrender.com`

After deploy: `curl https://<your-render-url>/health` should return `{"status":"ok",...}`.

### 7. Keep the free service warm
Render free web services spin down after ~15 min idle (a cold start can exceed
ChatGPT's ~45s timeout). Pick one:
- **External pinger (recommended for private repos):** point
  [UptimeRobot](https://uptimerobot.com) or [cron-job.org](https://cron-job.org)
  at `https://<your-render-url>/health` every ~10 min.
- **GitHub Actions:** the included [`keepwarm.yml`](.github/workflows/keepwarm.yml)
  pings every ~12 min. On a **private** repo this exceeds the 2,000 free
  Actions-minutes/month — use the external pinger instead, or make the repo public.

### 8. Build the ChatGPT Custom GPT
1. ChatGPT → **Explore GPTs → Create → Configure**.
2. **Create new Action → Import from URL:** `https://<your-render-url>/openapi.json`.
   Confirm the `servers` URL shows your Render domain.
3. **Authentication → API Key → Bearer**; paste your `VELO_API_KEY`.
4. Keep the GPT **private** (no Privacy Policy URL required).
5. Paste the instructions below.

<details>
<summary><strong>Suggested GPT instructions</strong></summary>

```
You are a personal health & fitness assistant with access to the user's Garmin
data through actions. Data is by calendar date and refreshes every few hours.

- For "how am I today / this morning" questions, call get_daily_overview first.
- Use get_metric_day for a single metric on a specific day; get_metric_range or
  get_metric_trends for patterns over time (keep ranges ≤31 days, trends ≤90).
- Use get_activities for workouts/rides.
- Pass dates as YYYY-MM-DD. If the user says "last night" or "today", use today's
  date; if data is missing, it may not have synced yet — say so.
- Valid metric names: sleep, hrv, heart_rate, stress, steps, body_battery,
  respiration, calories, daily_summary, training_readiness.
- Interpret numbers helpfully (e.g. HRV status, training readiness score/level,
  resting HR trend) but never give medical advice; suggest seeing a professional
  for health concerns.
```
</details>

---

## Operations

- **Sync cadence:** every 3 hours (`.github/workflows/sync.yml`). Adjust the cron
  as you like; Garmin daily metrics don't change minute-to-minute.
- **Token expiry:** when syncs start failing auth, re-run `scripts/mint_tokens.py`
  locally and update the `GARMY_TOKENS` secret.
- **Backfill:** run the sync workflow with `backfill_days`, or locally
  `python -m velo.sync --backfill 90`.

## Caveats
- **garmy is an unofficial, reverse-engineered Garmin client.** Keep sync
  frequency modest and `GARMY_MAX_WORKERS` low (default 4). Use at your own risk.
- **Free-tier limits:** Supabase projects pause after ~7 days of inactivity
  (regular syncs + keep-warm prevent this); Render free cold-starts (mitigated by
  keep-warm); private-repo Actions minutes are finite.
- **Not medical advice.** This is a personal convenience tool.
- Per-activity **distance/calories** aren't parsed by garmy's `ActivitySummary`;
  training effect, load, duration and HR are.
