# B1 — status update

**As of 2026-11-28 21:30 (local time).** B1 = web app, database, auth, API.
How it's built: [05-b1-architecture.md](05-b1-architecture.md). B2's side:
[02-b2-implementation-status.md](02-b2-implementation-status.md).

Status: ✅ done and verified · 🟡 done, not yet verified in production ·
⬜ not started · 👤 needs a human in a dashboard

## Gates

| Gate | Time | State |
|---|---|---|
| Contract frozen | 16:30 | ✅ `contract/openapi.yaml` + `backend/app/schemas.py`, unchanged since |
| Mock server for Team A | 17:30 | 🟡 production serves the contract from Postgres; Team A can't reach it until Vercel Authentication is off |
| Each product demos on its own | 03:00 | 🟡 both pages work end to end in a browser (locally, through the real login form); production needs the dashboard steps below |
| Full loop end to end | 06:00 | ⬜ needs Team A against production |
| Submit | 10:00 | ⬜ |

## Achieved goals

| # | Goal (README B1 roadmap) | State | Evidence |
|---|---|---|---|
| 1 | Supabase schema: orgs, users, offers, requirements, matches, regions, PostGIS | ✅ | Migrations `0001`–`0003` applied to project `vfognurnxbzikgekolsb` (Ireland, eu-west-1) |
| 2 | Row-level security by `org_id`, roles dealer / charity / admin | ✅ | 9 policies, each scoped to a named role; grants match the policies; `supabase db advisors` reports no security findings |
| 3 | Mock server for Team A | ✅ | B2's `MockRepository` serves the contract from fixtures (`DATA_BACKEND=mock`) |
| 4 | Region table + `GET /v1/regions/{country}` | ✅ | `regions` seeded (DE, IN); endpoint reads `contract/regions/*.json` |
| 7 | Real contract endpoints, incl. the changes cursor | ✅ | `SupabaseRepository` (`DATA_BACKEND=supabase`) passes B2's repository tests on real Postgres |
| 8 | Seed data | ✅ | `supabase/seed.sql` generated from B2's fixtures: 16 offers (10 Mumbai area, 6 Munich area), 7 orgs, 2 regions. Applied to production. |
| 5 | Dealer pages: new listing, my listings, confirm reservation | ✅ | `web/src/pages/Dealer.tsx`. A listing can be pre-filled from free text via B2's `POST /v1/intake:parse` |
| 6 | Charity pages: requirements, ranked matches with reasons, reserve | ✅ | `web/src/pages/Charity.tsx`, including what was reserved from whom and whether the dealer confirmed |

Beyond the roadmap:

- **Reservations can't oversell.** A reservation is one transaction that
  locks the match, the requirement and the offer in a fixed order. A test
  races two 200 kg reservations against a 250 kg donation: one succeeds, the
  other gets 409. With the locks removed, the same test fails because both
  succeed.
- **Mock and database behave identically.** B2's 15 repository tests and
  2 new ones run against both stores: 144 tests locally, and a CI job
  (`api-postgres`) runs the Postgres variants on every push.
- **Auth is ready for current Supabase.** Login tokens are verified against
  the project's public keys (ES256 via JWKS), not the retired shared secret.
  `org_id` and `role` are read from `app_metadata`, which users can't edit
  themselves.
- **Deploys work.** One Vercel project serves the API and the React app
  (Vite build, served by FastAPI's `app.frontend()`). `git push` to `main`
  deploys. CI fails if the Vercel entrypoint breaks, the web app doesn't
  type-check or build, or `seed.sql` falls out of sync with the fixtures.
- **Login, hybrid.** A request with a Supabase token acts as that user's org;
  a request with none acts as the demo charity, so Team A's tokenless app is
  unaffected. A bad token is always 401 and never falls back. Tested with
  genuinely signed ES256 tokens.
- **Verified in a browser.** Headless Edge drove the two-sided loop through
  the real login form: the dealer pre-fills a listing from text and publishes
  it; the charity's 500 kg requirement ranks it first and reserves it; the
  dealer confirms; the charity sees "Confirmed". Zero console errors. Only
  Supabase Auth was a local stand-in, signing tokens the same way.
- **Security fixes along the way:**
  - Signed-out visitors could read every active offer, pickup addresses
    included, because the project auto-grants new tables to the API roles.
    Fixed in `0002`.
  - The RLS helper functions were callable through `/rest/v1/rpc`. They're
    now in a schema the API doesn't expose.
  - An org could overwrite another org's requirement by reusing its id. Both
    repositories now reject that.
- **Local development.** `dev.py` serves the API and the page with live
  reload against a local Supabase database (`supabase db start`), so
  experiments never touch production data.

## Current goals

In priority order. Gates first, then the pages.

| # | Goal | State | Owner | Blocked on |
|---|---|---|---|---|
| 1 | Turn off **Vercel Authentication** for production | 👤 | Joseph | nothing. Until it's off, Team A and the judges get a login redirect on every call. |
| 2 | Vercel production env: add `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` (sign-in) | 👤 | Joseph | nothing. `data_backend: supabase` is already confirmed. |
| 3 | Supabase: turn off "Allow new users to sign up" | 👤 | Joseph | nothing |
| 4 | Create the demo accounts with `backend/scripts/create_demo_users.py` | 👤 | Joseph / Claude | the Supabase secret key in `backend/.env` (never in Vercel) |
| 5 | Production smoke run: `python backend/scripts/smoke.py <url>` | ⬜ | Claude | 1 |
| 6 | Sign in as a real dealer and charity on production; rehearse the demo | ⬜ | Joseph | 1–4 |
| 7 | Tell Team A about the web-only endpoints (they don't need them) | ⬜ | Joseph | nothing. They only add to the frozen contract. |
| 8 | `MOCK_MODE=false` once Team A signs in too | ⬜ | B1 | after the demo, or never for the hackathon |

## Dashboard settings worth checking

These can't be done from the repo, and I can't verify them from here.

| Setting | Where | Why |
|---|---|---|
| "Automatically expose new tables" off | Supabase → Data API settings | Otherwise every new table gets full read/write for `anon` and `authenticated` again |
| Function region Dublin (`dub1`) | Vercel → Settings → Functions | Default is Washington D.C.; the database is in Ireland, so every query would cross the Atlantic |
| Remove `SUPABASE_SECRET_KEY`, `ANTHROPIC_API_KEY` | Vercel → Environment Variables | Nothing reads them; the secret key bypasses row-level security |

## Risks

- **Production demo data is shared.** `MOCK_MODE=true` means every caller
  acts as the same demo charity org, so Team A's test requirements and ours
  land in one org. Fine for the demo; it ends with goal 7.
- **The server's database role bypasses RLS.** Every query filters on the
  caller's org explicitly, as the mock does, and B2's isolation tests cover
  it on both stores. RLS still protects direct browser access.
- **One database connection per request** through the pooler. Fine at demo
  traffic. Under load it would need pooling inside the function.
- **The demo principal's country is `IN`** while the demo now leads with
  Germany. It doesn't affect matching, which uses each requirement's own
  `country_code`.
