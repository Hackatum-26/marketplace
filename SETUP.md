# Setup & coordination — Doel Exchange

Who does what, what's already done, and what has to be clicked in a browser
by a human. Split so B1 and B2 don't block each other.

## What already runs

```bash
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/Scripts/python -m pytest -q          # all pass, no keys or DB needed
.venv/Scripts/python -m uvicorn app.main:app --reload
```

The defaults (`MOCK_MODE=true`, `DATA_BACKEND=mock`) boot the API with **no
Supabase and no API keys**. All 7 contract endpoints answer, served by B2's
`MockRepository` from `contract/fixtures/`. Interactive docs at
`http://localhost:8000/docs`.

Two independent switches:

| Variable | Values | Controls |
| -------- | ------ | -------- |
| `MOCK_MODE` | `true` / `false` | `true` skips login: every request acts as the demo charity org (`auth.MOCK_PRINCIPAL`). `false` requires a Supabase bearer token. |
| `DATA_BACKEND` | `mock` / `supabase` | `mock` keeps data in process memory. It resets on restart and **isn't shared between Vercel instances**, so a reservation can vanish on the next request. `supabase` persists in Postgres via `SUPABASE_DB_URL` (`app/supabase_repository.py`). |

**Running against a real database locally** (needs Docker):

```bash
supabase db start          # from the repo root: Postgres on :54322, migrations + seed.sql
cd backend
TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres \
  .venv/Scripts/python -m pytest -q   # repository tests run on mock AND Postgres
```

Without `TEST_DATABASE_URL`, the Postgres variants are skipped. CI runs them in
the `api-postgres` job, so `SupabaseRepository` can't drift from the mock.

## Seeing changes before production

**Live on your machine.** From the repo root:

```bash
supabase db start                       # once; local Postgres with migrations + seed
backend/.venv/Scripts/python dev.py --db
```

Open <http://127.0.0.1:8000>. `dev.py` serves the API and the `public/` page
together, the way Vercel does. It restarts within a second of any change
under `backend/app/` or `contract/`; for `public/` changes just refresh the
browser. That includes edits Claude makes in this working tree, so you can
watch them land. `--db` uses the **local** database, never production; drop
it to use in-memory mock data. `PORT=8010` picks another port.

To start the local data over: `supabase db reset --local` (migrations +
seed).

**Then production.** Work is pushed straight to `main`, which deploys.
There's no preview step. CI (lint, tests on mock and Postgres, contract
checks) runs on every push, so a red run is the signal to fix forward
quickly.

If a branch does get pushed, Vercel builds a preview for it. Give the
**Preview** environment `DATA_BACKEND=mock` and no `SUPABASE_DB_URL`, so a
preview can never write to the production database.

## Tooling

Python 3.15, `uv`, Docker, Node, the Supabase CLI, and `gh` are all installed.
Nothing left to set up locally — what's left is the external accounts below.

## Decisions that need a human in a browser

Neither of us can do these from the terminal. They're the first things to
settle because everything else waits on the keys.

### 1. Supabase project (B1, ~10 min)

The dashboard is still where the project itself gets created and where keys
live, but the schema is applied from the repo with the CLI — that way
`supabase/migrations/` (already tracked in git) stays the one source of
truth, both of you can re-apply the same migrations without re-pasting SQL
by hand, and a future schema change is a new migration file + `db push`
instead of another trip to the SQL Editor.

1. supabase.com → New project in an **EU region**. Habitat for Humanity
   handles beneficiary/partner data, so EU hosting is the default-correct
   call. The live project `vfognurnxbzikgekolsb` is in **Ireland
   (eu-west-1)**. That satisfies EU residency, and there's no reason to move
   it to Frankfurt.
2. Data API settings → turn **off** "Automatically expose new tables". This
   project was created with it on, which grants every new `public` table to
   `anon` and `authenticated` with full read/write. Our migrations grant
   exactly what each RLS policy needs; with the toggle on, every future table
   gets the blanket grant again.
3. The CLI is already installed. From the repo root:

   ```bash
   supabase login                         # opens a browser to generate a token
   supabase link --project-ref <ref>      # <ref> is in the project URL / Settings > General
   supabase db push --remote --dry-run    # lists what would be applied, changes nothing
   supabase db push --remote --yes        # applies supabase/migrations/*.sql in order
   ```

   - `--remote` targets the linked project. Without it the CLI targets a
     local Docker stack. `--linked` still works but is deprecated in CLI v3.
   - `--yes` is required for any change to a hosted project. Supabase only
     accepts it on the command line or as `SUPABASE_YES` exported in your
     shell, never from a `.env` file.
   - PostGIS is created by `0001_init.sql` in the `extensions` schema, so
     there's no dashboard step for it. Always write the type as
     `extensions.geography`, because the migration role's search path doesn't
     include `extensions`.

   Both of you run `supabase link` once against the same project — it just
   points your local CLI at it, it doesn't create a second project. Whoever
   adds a migration later runs `db push` again; nobody edits the schema
   through the SQL Editor from this point on. **Never edit a migration that
   has already been pushed.** Add the next numbered file instead.

   **Applied so far** (project `vfognurnxbzikgekolsb`):
   - `0001_init.sql`: tables, enums, PostGIS, RLS
   - `0002_tighten_api_access.sql`: RLS helpers moved to a non-exposed
     `private` schema, policies scoped to named roles, grants reset to only
     what policies allow. Signed-out visitors can read `regions` and nothing
     else.
   - `0003_repository_state.sql`: the verbatim `item_spec`, nullable
     reserved/fulfilled quantities, and public (`org_id` null) offer events
     that `SupabaseRepository` needs
   - `seed.sql`: 2 regions, 7 demo orgs, 16 demo offers

   **Every new table needs its own grants** in the same migration that creates
   it. Grant per role and per action, matching its policies. Never use
   `grant ... on all tables in schema public`: that re-exposes everything.
   After a push, `supabase db advisors --remote` should report no security
   findings.
4. Settings → **API Keys** (Supabase retired the old anon/service_role names
   — new projects show **publishable** and **secret** keys instead) → copy
   into `backend/.env` (from `.env.example`):
   - `SUPABASE_URL`
   - `SUPABASE_PUBLISHABLE_KEY` — starts `sb_publishable_`. Client-safe,
     same role the anon key used to have: RLS still applies to it.
   - `SUPABASE_SECRET_KEY` — starts `sb_secret_`. Server-only, bypasses
     row-level security, never goes in a browser bundle. Same role the
     service_role key used to have.
   - No JWT secret to copy — see the auth note below.
5. Demo data lives in `supabase/seed.sql`, **generated** from B2's
   `contract/fixtures/offers.json` and `contract/regions/*.json`, so the mock
   and the database hold the same 16 offers. After changing a fixture:

   ```bash
   cd backend && .venv/Scripts/python scripts/generate_seed.py   # CI fails if you forget
   ```

   Apply it to the hosted project with `supabase db push --remote
   --include-seed --yes`. The seed is idempotent, so a second run adds
   nothing.

**The one thing to get right:** `org_id` and `role` must land in the JWT's
`app_metadata`, not `user_metadata` — users can edit their own
`user_metadata`, so a tenant could rewrite their own `org_id` and read another
org's rows. `app.auth.Principal` reads `app_metadata` only.

**If a project predates this rename**, the dashboard may still show
`anon`/`service_role` — those work identically to
`publishable`/`secret` and don't need rotating; just map them to the same
two env vars.

**Auth: no shared JWT secret.** Settings → API → JWT settings is now marked
*Legacy* in the dashboard, and a fresh project doesn't give you a usable
shared secret — it signs user tokens with a rotatable ES256 key instead.
`backend/app/auth.py` verifies against the project's public JWKS (fetched from
`SUPABASE_URL` automatically, cached, re-fetched on key rotation), so there's
nothing to copy here. Only set `SUPABASE_JWKS_URL` /
`SUPABASE_JWT_ISSUER` if a project is old enough to still be HS256.

**Self-service sign-up (`/start`).** The browser calls Supabase's `signUp`
with `signup_role`, `org_name` and `country_code` in user metadata. Migration
`0004_self_signup.sql` turns that into a new org, its `org_members` row and the
`app_metadata` claims. It always generates the org id, allows only `dealer` or
`charity`, and only accepts a configured region. No secret key is involved. To
switch it on:

1. Apply the migration: `supabase db push --remote --yes`.
2. Authentication → Sign In / Providers: turn on **Allow new users to sign
   up**, and under Email turn off **Confirm email**. Otherwise `signUp` returns
   no session and the page asks people to confirm their address first.

Turning **Allow new users to sign up** off again closes sign-up. Existing
accounts, the demo accounts and tokenless demo access keep working either way.

### 2. AI provider (B2) — not chosen yet, nothing to do

B2 decision (see [docs/03-decision-log.md](docs/03-decision-log.md)): **no AI
provider is chosen, so no key is needed.** The intake parser calls an
`LLMClient` (`backend/app/intake/llm.py`) whose default is `DummyLLM`, a
deterministic rule-based stand-in. **Only listing text is parsed; photos are
just photos** — attached to the listing as `photo_urls` and never sent to a
model.

When a provider is chosen, B2 implements `LLMClient.extract`, returns it from
`get_llm()`, and adds its key here and to the Vercel table below.
`ANTHROPIC_API_KEY` in `config.py`, `.env.example` and `docker-compose.yml` is
a scaffold leftover and currently unused.

### 3. Deployment target — Vercel, one project (~5 min)

Decided: **one Vercel project serving both the static page and the FastAPI
service**, backed by Supabase. Fastest path to a shippable, iterable URL,
git-push deploy, and a preview URL per branch for free. No AWS, no VPC, no
IAM — there's no prize for infra work in a hackathon.

The repo uses Vercel's [zero-config FastAPI layout](https://vercel.com/docs/frameworks/backend/fastapi),
so there's no `vercel.json`:

- `main.py` at the root is the entrypoint Vercel auto-detects. It imports the
  app from `backend/`, and the app serves `/v1/*`, `/docs` and
  `/openapi.json`.
- `requirements.txt` at the root is what Vercel installs. It also uses the
  `fastapi` entry to detect the framework. Keep it in sync with
  `backend/pyproject.toml`.
- `public/` is served straight from Vercel's CDN at `/`, without going through
  the function.
- The service lives in `backend/`, not `api/`, because Vercel treats a
  top-level `api/` folder as file-based functions, which clashes with the app.

1. vercel.com → sign up with GitHub.
2. **Add New → Project** → import `Hackatum-26/marketplace`.
3. **Framework Preset: FastAPI**, and **Root Directory empty** (the repo
   root). Leave build/output settings empty. Both live under Settings → Build
   and Deployment. A root directory of `api` (what the import screen first
   picked) builds only that folder and fails with "The specified Root
   Directory "api" does not exist".
4. Settings → **Deployment Protection** → turn off **Vercel Authentication**
   for production. While it's on, every request, `/v1/*` included, redirects
   to a Vercel login page. Your browser gets through because you're logged
   in; Team A's app does not.
5. Deploy.
6. **Settings → Environment Variables.** Set each variable only for the
   environments listed. Anything not listed here isn't read by the code, so
   don't add it.

   | Variable | Production | Preview |
   | -------- | ---------- | ------- |
   | `MOCK_MODE` | `true` | `true` |
   | `DATA_BACKEND` | `supabase` | `mock` |
   | `SUPABASE_DB_URL` | Transaction pooler URL (below) | — |
   | `SUPABASE_URL` | `https://<ref>.supabase.co` | same |
   | `SUPABASE_PUBLISHABLE_KEY` | `sb_publishable_…` | same |
   | `ORS_API_KEY` | OpenRouteService key (optional) | same |
   | `COLLECTAPI_KEY` | `apikey <token>` from CollectAPI (optional) | same |

   - `ORS_API_KEY` (B2, decision D11) switches matching from straight-line
     to **road distance and drive time** via OpenRouteService. Free key at
     openrouteservice.org/dev/#/signup. Without it, or if ORS is down or out
     of quota, matching uses straight-line distance — nothing breaks.
   - `COLLECTAPI_KEY` turns on the **live diesel price** in pickup estimates
     (CollectAPI gasPrice; paste the whole value, `apikey ` prefix included).
     Fetched at most twice a day per instance; without it, or on any failure,
     estimates use the static price in `contract/delivery/{CC}.json`.
   - `MOCK_MODE=true` keeps requests **without** a token working as the demo
     charity, which is how Team A's app calls the API. Requests **with** a
     token are always verified and act as that user's org.
   - `SUPABASE_DB_URL`: Supabase → **Connect** → **Transaction pooler**, port
     **6543**, password filled in and URL-encoded (`@` → `%40`), plus
     `?sslmode=require`. Not the direct connection: that one is IPv6-only and
     unreachable from Vercel.
   - `SUPABASE_URL` + `SUPABASE_PUBLISHABLE_KEY` turn on sign-in. The browser
     gets both from `GET /v1/config`, and the API uses the URL to find the
     keys that verify login tokens. Without them, the web app only offers
     "continue as demo charity". The publishable key is public by design.
   - Previews get `DATA_BACKEND=mock` and no database URL, so they can never
     write to the production database.
   - **Never** add `SUPABASE_SECRET_KEY` to Vercel: the server doesn't read it,
     and it bypasses row-level security. It's only needed locally, to create
     the demo accounts (below).

7. **Demo accounts.** In Supabase → Authentication → Sign In / Providers, turn
   off **Allow new users to sign up**, so only these accounts exist. Then, with
   `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `SUPABASE_DB_URL` and
   `DEMO_PASSWORD` in `backend/.env` (gitignored):

   ```bash
   cd backend && .venv/Scripts/python scripts/create_demo_users.py
   ```

   This creates `doel-charity@example.org` (the demo charity's org, so it
   sees Team A's requirements) and `doel-dealer1…6@example.org` (one per
   seeded dealer; 1–3 Mumbai area, 4–6 Munich area), all with
   `DEMO_PASSWORD`. Rerunning updates them instead of duplicating.

**You don't need GitHub Actions secrets or a deploy workflow for this** —
Vercel's GitHub app deploys on push on its own. `.github/workflows/ci.yml` is
CI only (lint, tests, contract validation), separate from the deploy.

**Request duration:** on the Hobby plan Vercel's Python functions get up to
300 s per request. Today nothing calls a model (the parser runs on the dummy),
and once an AI provider is chosen only the listing **text** is parsed —
photos never are — so 300 s is plenty. If it ever isn't, the Dockerfile under
`backend/` runs the same app as a long-lived container — moving just that
service to Fly.io or Railway is a ~10-minute change that doesn't touch the
frontend or the contract.

| Piece | Platform | Why |
| ----- | -------- | --- |
| Postgres + auth + RLS | Supabase (Ireland, eu-west-1) | PostGIS + row-level security out of the box, EU data residency |
| API + static web | Vercel (one project) | git-push deploy, preview URL per branch, fastest to iterate |
| Escape hatch for the API only | Fly.io / Railway, from the existing Dockerfile | if serverless timeouts bite on LLM text parsing, once a provider is chosen |

## Division of labour

### B1 — web, data, API

| # | Task | Blocked on |
| - | ---- | ---------- |
| 1 | Supabase project + schema | **done**: `0001` + `0002` applied; flip the auto-expose toggle |
| 2 | Verify RLS: two orgs, confirm neither reads the other's requirements | 1 |
| 3 | `SupabaseRepository` | **done**: `backend/app/supabase_repository.py`, passes B2's repository tests on Postgres |
| 4 | Web app build | nothing |
| 5 | Dealer pages: new listing, my listings, confirm reservation | 4 |
| 6 | Charity pages: requirements, ranked matches, reserve | 4 |
| 7 | Seed data | **done**: `supabase/seed.sql`, generated from the fixtures |

Team A's integration target is the deployed API with `MOCK_MODE=true` (no
token needed) and `DATA_BACKEND=supabase`. Their requirements and
reservations persist, and the dealer and charity pages will read the same
rows.

### B2 — intake + matching

| # | Task | Blocked on |
| - | ---- | ---------- |
| 1 | `contract/taxonomy/taxonomy.v1.json` — 8 categories seeded, extend | nothing |
| 2 | `app/intake/parser.py` — text only; validation, cleanup, retry done; runs on the dummy provider | AI provider choice (for a real model) |
| 3 | `app/normalise.py` — units, money, currency, attribute cleanup done | nothing |
| 4 | `app/matching/scoring.py` — matcher v1 done | nothing |
| 5 | Fixtures + unit tests — done | nothing |
| 6 | `MockRepository` — matcher, reserve and change feed wired | nothing |

Current state per algorithm: [docs/02-b2-implementation-status.md](docs/02-b2-implementation-status.md).
B2 decisions: [docs/03-decision-log.md](docs/03-decision-log.md).
Nothing in B2 needs a key or a database.

## Contract rules

`contract/openapi.yaml` is frozen at **16:30**. `backend/app/schemas.py` is its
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
