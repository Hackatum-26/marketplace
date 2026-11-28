# Doel Exchange — Marketplace

Marketplace side of **Doel**: a web app where dealers list surplus/offcut
building material and charities/builders get matched to it. Pairs with the
offline site app (Team A) via the shared `/v1` contract below.

**Setup, task split, and deployment decisions: [SETUP.md](SETUP.md).**

Status and design: B1 [status](docs/04-b1-status.md) ·
[architecture](docs/05-b1-architecture.md) · B2
[status](docs/02-b2-implementation-status.md) ·
[decisions](docs/03-decision-log.md) · [system overview](docs/01-architecture-overview.md).

## Quick start

```bash
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m uvicorn app.main:app --reload   # :8000/docs
```

For the API and the page together with live reload, run
`backend/.venv/Scripts/python dev.py` from the repo root (see
[SETUP.md](SETUP.md#seeing-changes-before-production)).

Defaults to `MOCK_MODE=true` — boots with no Supabase and no API keys. Routed
endpoints with no logic yet return `501`.

## Layout

```
contract/          frozen API contract — change only with Team A's knowledge
  openapi.yaml     the /v1 spec
  taxonomy/        versioned categories + per-country attributes
  regions/         one config per country (IN, DE)
main.py            Vercel entrypoint — imports the app from backend/
requirements.txt   Vercel's install list — keep in sync with backend/pyproject.toml
public/            static status page, served by Vercel's CDN at /
backend/app/
  schemas.py       Pydantic mirror of openapi.yaml
  auth.py          Supabase JWT -> Principal (org_id, role)
  repository.py    Protocol, MockRepository, shared reservation rules
  supabase_repository.py  Postgres implementation (DATA_BACKEND=supabase)
  contract_store.py  loads taxonomy + region config
  normalise.py     unit + currency conversion into SI/minor units
  intake/parser.py   listing text -> ItemSpec (B2); photos attached, not parsed
  intake/llm.py      AI provider boundary — dummy until a provider is chosen
  matching/scoring.py  hard constraints + weighted score (B2)
  routers/         one module per contract endpoint
backend/scripts/generate_seed.py  builds supabase/seed.sql from the fixtures
supabase/migrations/  schema, RLS policies, PostGIS indexes
supabase/seed.sql     demo data, generated; never edit by hand
supabase/config.jsonc local Supabase stack (`supabase db start`)
```

## Team

- **B1 — web, data, API**: Supabase schema, auth, row-level security, REST
  API, dealer + charity web pages, seed data.
- **B2 — intake + matching**: taxonomy, intake parser (text → ItemSpec),
  normaliser, matching engine, fixtures + unit tests.

## Scaling rules (apply everywhere)

- **Multi-tenant**: `org_id` on every table, enforced via Supabase row-level
  security.
- **Country is first-class**: `country_code` on orgs, projects, offers,
  requirements.
- **Region config, not if-statements**: one config per country (currency,
  units, languages, timezone, standards provider, house templates, receipt
  template, match radius).
- **Money**: integer minor units + ISO currency code, never floats.
- **Units**: store SI (m2, kg, m, pcs), convert only for display.
- **Time**: store UTC, show local time.
- **Language**: no hardcoded UI strings — i18n keys only, content translated
  per locale.

  > **Important — i18n build order**: build the entire site in English
  > first. Every string still goes through i18n keys from day one (per the
  > rule above) — we are not hardcoding text — but only the English
  > resource file gets populated/updated as pages change. Translations for
  > other locales are added together in one pass once the UI has settled,
  > instead of keeping every locale in sync on every page edit. This lets
  > us iterate on the English copy freely without breaking translations,
  > then backfill them all at once.
- **Standards as plugins**: DIN/EN for Germany, BIS for India, more later.
  Cite and summarise, never copy.
- **Taxonomy versioned**: global categories, country-specific attributes.
- **IDs**: client-generated UUIDs.
- **API versioned** (`/v1`) so we can change later without breaking the apps.

## Shared contract

Objects: `ItemSpec`, `MaterialRequirement`, `Offer`, `Match`

Endpoints:

- `POST /v1/requirements:batch`
- `GET /v1/requirements/{id}/matches`
- `POST /v1/matches/{id}/reserve`
- `GET /v1/changes?since=cursor`
- `GET /v1/taxonomy?country=XX`
- `GET /v1/regions/{country}`

Contract is frozen at **16:30** — no changes after that without telling
Team A. Team A builds against mocks/fixtures until integration at **03:00**.

## Roadmap

### B1 — web, data, API

1. Supabase schema: orgs, users, offers, requirements, matches, regions
   (PostGIS location)
2. Row-level security by `org_id`, roles: dealer, charity, admin
3. Mock server from OpenAPI file for Team A (by 17:30)
4. Region table + `GET /v1/regions/{country}`
5. Dealer pages: new listing, my listings, confirm reservation
6. Charity pages: requirements, ranked matches with reasons, reserve
7. Real contract endpoints incl. changes cursor
8. Seed data: ~30 offers around Mumbai

### B2 — intake + matching

1. Taxonomy JSON (versioned, per-country attributes) in `contract/` folder
2. Intake parser: listing text in, `ItemSpec` out, validated against taxonomy.
   An LLM parses the text only; photos are just photos, attached to the
   listing (`photo_urls`) and never analysed. **No AI provider is chosen yet**:
   the parser runs on a deterministic dummy behind `LLMClient`
3. Normaliser: unit + currency conversion, attribute cleanup, embeddings
4. Matcher v1: hard constraints, score (distance, price, expiry, batch),
   plain-language reasons; radius from region config
5. Unit tests on fixtures (mandatory)
6. Matcher v2: fair allocation, lot combining — done (`GET /v1/requirements/{id}/plan`)

## Gates

| Time  | Milestone                        |
| ----- | --------------------------------- |
| 16:30 | Contract frozen                   |
| 03:00 | Each product demos on its own     |
| 06:00 | Full loop works end to end        |
| 10:00 | Submit                            |

## Demo loop

Plan house offline → shortfall → go online → matched → reserved → BOM turns
green.
