# Setup & coordination — Doel Exchange

Who does what, what's already done, and what has to be clicked in a browser
by a human. Split so B1 and B2 don't block each other.

## What already runs

```bash
cd api
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/Scripts/python -m pytest -q          # 8 passed, 3 skipped
.venv/Scripts/python -m uvicorn app.main:app --reload
```

`MOCK_MODE=true` is the default, so the API boots with **no Supabase and no
API keys**. All 7 contract endpoints are routed; the ones with no logic yet
return `501`, which is the signal to Team A that the shape is frozen but the
body isn't filled in.

- `GET /v1/health` → works
- `GET /v1/regions/{country}` → works (IN, DE)
- `GET /v1/taxonomy?country=XX` → works, country-filtered attributes
- `/v1/requirements:batch`, `/v1/requirements/{id}/matches`,
  `/v1/matches/{id}/reserve`, `/v1/changes` → routed, `501`
- Interactive docs at `http://localhost:8000/docs`

## Tooling gaps on this machine

Python 3.15, `uv`, and Docker are installed. These are **missing** and someone
has to install them:

| Tool | Needed for | Install |
| ---- | ---------- | ------- |
| Node.js ≥20 | the whole web app (B1) | nodejs.org, or `winget install OpenJS.NodeJS.LTS` |
| Supabase CLI | local DB, migrations, type gen | `npm i -g supabase` (needs Node first) |
| `gh` | PRs from the terminal | `winget install GitHub.cli` |

Node is the critical path for B1 — nothing on the web side starts without it.

## Decisions that need a human in a browser

Neither of us can do these from the terminal. They're the first things to
settle because everything else waits on the keys.

### 1. Supabase project (B1, ~10 min)

1. supabase.com → New project. Region: **Mumbai (ap-south-1)** — the demo is
   Mumbai-based and PostGIS distance queries want to be near the data.
2. Database → Extensions → enable **postgis**.
3. SQL Editor → paste `supabase/migrations/0001_init.sql` → Run.
4. Settings → API → copy into `api/.env` (from `.env.example`):
   - `SUPABASE_URL`
   - `SUPABASE_ANON_KEY`
   - `SUPABASE_SERVICE_ROLE_KEY` — server-only, bypasses row-level security,
     never goes in a browser bundle
   - `SUPABASE_JWT_SECRET` (Settings → API → JWT settings)
5. Seed ~30 offers around Mumbai (B1 task 8).

**The one thing to get right:** `org_id` and `role` must land in the JWT's
`app_metadata`, not `user_metadata` — users can edit their own
`user_metadata`, so a tenant could rewrite their own `org_id` and read another
org's rows. `app.auth.Principal` reads `app_metadata` only.

### 2. Anthropic API key (B2, ~2 min)

console.anthropic.com → API keys → `ANTHROPIC_API_KEY` in `api/.env`. Only the
intake parser needs it; everything else runs without.

### 3. Deployment target

My recommendation: **Supabase (managed Postgres) + Railway or Fly.io for the
API + Vercel for the web app.** Reasoning:

- Supabase gives us Postgres + PostGIS + auth + row-level security in one
  click. Rolling that ourselves on AWS costs hours we don't have.
- The API is one stateless container with a Dockerfile already written.
  Railway and Fly both deploy it from the repo in a couple of minutes.
- Vercel for the frontend is a git-push deploy.

**Don't use raw AWS for this.** ECS/Fargate + RDS + ALB is 1–2 hours of IAM,
VPC, and security-group work before the first request serves, and there is no
prize for it in a hackathon. If a sponsor requires AWS, the cheapest escape is
**AWS App Runner** pointed at the container image — one service, no VPC — with
the database still on Supabase.

Everything we've built stays portable either way: the API is a stateless
container reading config from env vars.

| Piece | Platform | Why |
| ----- | -------- | --- |
| Postgres + auth + RLS | Supabase (Mumbai) | PostGIS + row-level security out of the box |
| API container | Railway / Fly.io | Dockerfile ready, deploys from the repo |
| Web app | Vercel | git-push deploy |
| Fallback if AWS is required | App Runner + Supabase | avoids VPC/IAM work |

## Division of labour

### B1 — web, data, API

| # | Task | Blocked on |
| - | ---- | ---------- |
| 1 | Supabase project + run `0001_init.sql` | nothing — **do this first** |
| 2 | Verify RLS: two orgs, confirm neither reads the other's requirements | 1 |
| 3 | `SupabaseRepository` in `api/app/repository.py` — the stubs are there | 1 |
| 4 | Node + web app scaffold | Node install |
| 5 | Dealer pages: new listing, my listings, confirm reservation | 4 |
| 6 | Charity pages: requirements, ranked matches, reserve | 4 |
| 7 | Seed ~30 Mumbai offers | 1 |

The mock server Team A needs **already exists** — `MOCK_MODE=true` serves the
frozen contract. Fill `MockRepository` from `contract/fixtures/` and B1's
17:30 deliverable is done without a database.

### B2 — intake + matching

| # | Task | Blocked on |
| - | ---- | ---------- |
| 1 | `contract/taxonomy/taxonomy.v1.json` — 8 categories seeded, extend | nothing |
| 2 | `app/intake/parser.py` — prompt + structured output written; fill `validate_against_taxonomy` | API key |
| 3 | `app/normalise.py` — conversion tables written, 3 functions to fill | nothing |
| 4 | `app/matching/scoring.py` — haversine works and is tested; fill the 3 stubs | nothing |
| 5 | Fixtures + unit tests (3 skipped tests are waiting) | 4 |
| 6 | `MockRepository` — wire the matcher into it | 4 |

B2 is almost entirely unblocked. Only the parser needs a key, and task 4 (the
matcher, the actual demo centrepiece) needs nothing at all.

## Contract rules

`contract/openapi.yaml` is frozen at **16:30**. `api/app/schemas.py` is its
Pydantic mirror — **change both or neither**, and tell Team A.

Four conventions the schema enforces so they can't drift:

- **Money** is `{amount_minor: int, currency: "INR"}`. A float anywhere in a
  price is a bug. Postgres uses `bigint`, not `numeric`.
- **Quantities** are SI only (`m2 m3 kg m pcs l`). `normalise.to_si` converts
  on the way in; display conversion is the frontend's job.
- **Match reasons** are `{code, params}`, never a sentence. The apps render
  `match.reason.<code>` with params, so ranking explanations translate without
  the API knowing a locale. This is what keeps the English-first i18n plan
  from leaking server-side.
- **IDs** are client-generated UUIDs, and `/v1/requirements:batch` is
  idempotent on them — Team A replays its offline outbox, so the same id must
  not create a second row.

## Fastest path to the 06:00 end-to-end gate

The demo loop is: plan house offline → shortfall → go online → matched →
reserved → BOM turns green.

The critical path is **matcher → mock repository → reserve**, and none of it
needs Supabase. If the database slips, point `MockRepository` at fixtures and
the full loop still demos. Treat Supabase as the thing that makes it real, not
the thing that makes it work.
