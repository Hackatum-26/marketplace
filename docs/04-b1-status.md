# B1 — status update

**As of 2026-11-28 19:45 (local time).** B1 = web app, database, auth, API.
How it's built: [05-b1-architecture.md](05-b1-architecture.md). B2's side:
[02-b2-implementation-status.md](02-b2-implementation-status.md).

Status: ✅ done and verified · 🟡 done, not yet verified in production ·
⬜ not started · 👤 needs a human in a dashboard

## Gates

| Gate | Time | State |
|---|---|---|
| Contract frozen | 16:30 | ✅ `contract/openapi.yaml` + `backend/app/schemas.py`, unchanged since |
| Mock server for Team A | 17:30 | 🟡 all 7 endpoints answer with real data, but production is still behind Vercel Authentication, so Team A can't reach it yet |
| Each product demos on its own | 03:00 | ⬜ API ready; the dealer and charity pages are the missing piece |
| Full loop end to end | 06:00 | ⬜ needs Team A against production, plus the charity page to show it |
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
- **Deploys work.** One Vercel project serves the API and the status page
  using Vercel's zero-config FastAPI layout. `git push` to `main` deploys.
  CI fails if the Vercel entrypoint breaks or `seed.sql` falls out of sync
  with the fixtures.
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
| 1 | Turn off **Vercel Authentication** for production | 👤 | Joseph | nothing. Until it's off, Team A's app gets a login redirect on every call. |
| 2 | Set Vercel production env: `DATA_BACKEND=supabase`, `SUPABASE_DB_URL` (transaction pooler, port 6543) | 🟡 | Joseph | Not confirmed: protection stops me reading `/v1/health`. It should report `"data_backend": "supabase"`. |
| 3 | Round-trip check on production: requirement → matches → reserve, persisted | ⬜ | Claude | 1, 2 |
| 4 | **Charity page**: my requirements → ranked matches with reasons → reserve | ⬜ | B1 | needs `GET /v1/requirements` (repository side exists: `list_requirements`) |
| 5 | **Dealer page**: new listing, my listings, confirm reservation | ⬜ | B1 | needs `GET`/`POST /v1/offers` and `POST /v1/matches/{id}/confirm` |
| 6 | Tell Team A about the new endpoints | ⬜ | Joseph | 4, 5. They only add to the frozen contract, but the rule is to announce changes. |
| 7 | Login in the browser (Supabase Auth), then `MOCK_MODE=false` | ⬜ | B1 | 4, 5. Users need an `org_members` row and `org_id`/`role` in `app_metadata`. |
| 8 | Verify RLS with two real orgs signed in | ⬜ | B1 | 7 |

The pages stay plain HTML/JS in `public/` with no build step, so the deploy
setup doesn't change.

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
