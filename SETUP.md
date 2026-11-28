# Setup & coordination — Doel Exchange

Who does what, what's already done, and what has to be clicked in a browser
by a human. Split so B1 and B2 don't block each other.

## What already runs

```bash
cd api
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/Scripts/python -m pytest -q          # all pass, no keys or DB needed
.venv/Scripts/python -m uvicorn app.main:app --reload
```

`MOCK_MODE=true` is the default, so the API boots with **no Supabase and no
API keys**. All 7 contract endpoints answer in mock mode, served by
`MockRepository` from `contract/fixtures/` (B2).

- `GET /v1/health` → works
- `GET /v1/regions/{country}` → works (IN, DE)
- `GET /v1/taxonomy?country=XX` → works, country-filtered attributes
- `/v1/requirements:batch`, `/v1/requirements/{id}/matches`,
  `/v1/matches/{id}/reserve`, `/v1/changes` → work in mock mode;
  `SupabaseRepository` still returns `501`
- Interactive docs at `http://localhost:8000/docs`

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

   **Every new table needs its own grants** in the same migration that creates
   it. Grant per role and per action, matching its policies. Never use
   `grant ... on all tables in schema public`: that re-exposes everything.
   After a push, `supabase db advisors --remote` should report no security
   findings.
4. Settings → **API Keys** (Supabase retired the old anon/service_role names
   — new projects show **publishable** and **secret** keys instead) → copy
   into `api/.env` (from `.env.example`):
   - `SUPABASE_URL`
   - `SUPABASE_PUBLISHABLE_KEY` — starts `sb_publishable_`. Client-safe,
     same role the anon key used to have: RLS still applies to it.
   - `SUPABASE_SECRET_KEY` — starts `sb_secret_`. Server-only, bypasses
     row-level security, never goes in a browser bundle. Same role the
     service_role key used to have.
   - No JWT secret to copy — see the auth note below.
5. Seed ~30 offers around a German city (confirm which with the team —
   Munich was the placeholder, pick wherever Habitat Germany actually has a
   presence). Write this as `supabase/migrations/0003_seed_de.sql` rather
   than pasting it into the dashboard, so it stays reproducible.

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
`api/app/auth.py` verifies against the project's public JWKS (fetched from
`SUPABASE_URL` automatically, cached, re-fetched on key rotation), so there's
nothing to copy here. Only set `SUPABASE_JWKS_URL` /
`SUPABASE_JWT_ISSUER` if a project is old enough to still be HS256.

### 2. AI provider (B2) — not chosen yet, nothing to do

B2 decision (see [docs/03-decision-log.md](docs/03-decision-log.md)): **no AI
provider is chosen, so no key is needed.** The intake parser calls an
`LLMClient` (`api/app/intake/llm.py`) whose default is `DummyLLM`, a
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

`vercel.json` already routes `/v1/*`, `/docs`, and `/openapi.json` to the
Python function and everything else to the static `web/` page — nothing to
configure on that side.

1. vercel.com → sign up with GitHub.
2. **Add New → Project** → import `Hackatum-26/marketplace`.
3. **Framework Preset: Other.** Leave build/output settings empty.
4. Deploy.
5. **Settings → Environment Variables** — add these (tick Production +
   Preview for each):

   | Variable | Value |
   | -------- | ----- |
   | `MOCK_MODE` | `true` (keep this until `SupabaseRepository` is actually implemented) |
   | `SUPABASE_URL` | from step 1 above |
   | `SUPABASE_PUBLISHABLE_KEY` | from step 1 above |
   | `SUPABASE_SECRET_KEY` | from step 1 above |

   Nothing to add for auth — the API derives the JWKS URL from
   `SUPABASE_URL`. Add `SUPABASE_JWKS_URL` / `SUPABASE_JWT_ISSUER` only if
   the Supabase project turns out to be on legacy HS256.

**You don't need GitHub Actions secrets or a deploy workflow for this** —
Vercel's GitHub app deploys on push on its own. `.github/workflows/ci.yml` is
CI only (lint, tests, contract validation), separate from the deploy.

**Known risk:** Vercel's Python functions have a request-duration cap. Today
nothing calls a model (the parser runs on the dummy), so nothing is at risk.
Once an AI provider is chosen, the LLM **text** parse (`app/intake/parser.py`)
is the one call that could approach it — photos are never parsed. If it trips,
the Dockerfile under `api/` already runs the same app as a long-lived container — moving just that service to
Fly.io or Railway is a ~10-minute change that doesn't touch the frontend or
the contract.

| Piece | Platform | Why |
| ----- | -------- | --- |
| Postgres + auth + RLS | Supabase (Frankfurt) | PostGIS + row-level security out of the box, EU data residency |
| API + static web | Vercel (one project) | git-push deploy, preview URL per branch, fastest to iterate |
| Escape hatch for the API only | Fly.io / Railway, from the existing Dockerfile | if serverless timeouts bite on LLM text parsing, once a provider is chosen |

## Division of labour

### B1 — web, data, API

| # | Task | Blocked on |
| - | ---- | ---------- |
| 1 | Supabase project + schema | **done**: `0001` + `0002` applied; flip the auto-expose toggle |
| 2 | Verify RLS: two orgs, confirm neither reads the other's requirements | 1 |
| 3 | `SupabaseRepository` in `api/app/repository.py` — the stubs are there | 1 |
| 4 | Web app build | nothing |
| 5 | Dealer pages: new listing, my listings, confirm reservation | 4 |
| 6 | Charity pages: requirements, ranked matches, reserve | 4 |
| 7 | Seed offers as a migration (`0003_seed_de.sql`) | 1 |

The mock server Team A needs **already exists** — `MOCK_MODE=true` serves the
frozen contract. Fill `MockRepository` from `contract/fixtures/` and B1's
17:30 deliverable is done without a database.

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
