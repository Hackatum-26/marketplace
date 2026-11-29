# B2 — what is implemented right now

Why things are the way they are: [03-decision-log.md](03-decision-log.md).

Status: ✅ done and tested · 🟡 partial · ⬜ not started

Test run: `cd backend && .venv/Scripts/python -m pytest -q` → **271 passed** (42 Postgres tests skip without `TEST_DATABASE_URL`), no
API key or database needed. `ruff check app tests` is clean.

## 0. B2 roadmap (README) — scorecard

| # | README requirement | State |
|---|---|---|
| 1 | Taxonomy JSON, versioned, per-country attributes | ✅ |
| 2 | Intake parser: listing text → `ItemSpec`, validated against taxonomy. **Redefined:** the LLM parses text only; photos are attached to the listing as they are, never analysed | ✅ runs end to end on the **dummy provider**; no AI provider is chosen yet, so no real model has been run |
| 3 | Normaliser: unit + currency conversion, attribute cleanup, embeddings | ✅ (embeddings are lexical, see 3.7) |
| 4 | Matcher v1: hard constraints, score, plain-language reasons, radius from region | ✅ (English strings in `web/src/i18n/en.json`, decision D9) |
| 5 | Unit tests on fixtures (mandatory) | ✅ |
| 6 | Matcher v2: fair allocation, lot combining (optional) | ✅ (3.12, decision D15) |

## 1. Module map

```mermaid
flowchart TB
    subgraph done["✅ done and tested"]
        N["normalise.py<br/>units · money · FX · attribute cleanup"]
        E["intake/embeddings.py<br/>trigram vectors · suggest_categories"]
        HC["scoring.passes_hard_constraints<br/>9 checks"]
        S["scoring.score_offer<br/>distance · price · expiry · batch"]
        R["scoring.match_requirement<br/>rank · build_match"]
        MR["MockRepository<br/>upsert · matches · reserve · changes"]
        V["parser.validate_against_taxonomy"]
        PV["parser.parse_text_validated<br/>extract → clean → validate → retry"]
        D["intake/llm.py DummyLLM<br/>default provider"]
        I18N["web/src/i18n/en.json<br/>reason strings"]
        EP["POST /v1/intake:parse<br/>web-only, not in the Team A contract"]
        FX["contract/fixtures/offers.json"]
    end

    subgraph partial["🟡 partial"]
        LLM["Real AI provider<br/>(not chosen)"]
    end

    subgraph todo["⬜ not started"]
        M2["(nothing B2-side)"]
    end

    HC --> R
    S --> R
    R --> MR
    FX --> MR
    N --> PV
    E --> V
    V --> PV
    D --> PV
    LLM -. "plugs in via LLMClient" .-> PV
    PV -- "exposed by" --> EP
    S -. "codes rendered via" .-> I18N
```

## 2. The request path that works today (MOCK_MODE=true)

```mermaid
sequenceDiagram
    participant C as Client (Team A / web)
    participant API as Router
    participant Repo as MockRepository
    participant M as match_requirement
    C->>API: GET /v1/changes (no cursor)
    API->>Repo: get_changes
    Repo-->>C: snapshot of offers + next_cursor
    C->>API: POST /v1/requirements:batch
    API->>Repo: upsert_requirements
    Repo-->>C: created / updated / unchanged / rejected
    C->>API: GET /v1/requirements/{id}/matches
    API->>Repo: list_matches
    Repo->>M: requirement, offers, region
    M-->>Repo: [Match] with score, reasons, quantity_matched
    Repo-->>C: ranked matches
    C->>API: POST /v1/matches/{id}/reserve
    API->>Repo: reserve_match
    Repo-->>C: reserved Match (or 404 / 409)
    C->>API: GET /v1/changes?since=cursor
    Repo-->>C: offer, requirement, match updates
```

All 7 contract endpoints now answer in mock mode; none return `501`.

## 3. State of every algorithm

### 3.1 Units and money — `normalise.py` ✅

| Function | Algorithm |
|---|---|
| `to_si(value, unit, bag_kg=None)` | Lowercase → already SI: unchanged → `bag` with `bag_kg`: `value × bag_kg` → else `TO_SI` lookup and multiply → unknown raises |
| `to_minor_units(amount, currency)` | `Decimal(str(amount)) × 10^exponent`, round half up, `int` |
| `convert_quantity(q, target)` | Same unit unchanged; only m³ ↔ l; other pairs raise |
| `convert_money(money, target, rates=None)` | minor → major (`Decimal`) → × rate(src) / rate(dst) → minor, round half up. **Default rates are static demo values**, not live. The matcher does not use it (matching is within one country) |

### 3.2 Attribute cleanup — `normalise.clean_attributes` ✅

Runs before validation (so messy values do not cost a model retry) and in
`to_item_spec`:

- keys trimmed, lowercased, spaces/hyphens → `_` (`"Diameter MM"` → `diameter_mm`)
- empty values dropped
- number: first number in the text (`"12 mm"` → 12, `"12,5"` → 12.5)
- boolean: `yes/haan/ja` → true, `no/nahi/nein` → false
- enum: matched case-insensitively to the listed spelling (`fe500` → `Fe500`, `53.0` → `"53"`)
- anything that cannot be coerced is left as is, so validation still reports it

### 3.3 Hard constraints — `passes_hard_constraints` ✅

Dropped if **any** fails: category · country · attributes (numbers within 2 %,
text case-insensitive, an attribute the offer does not mention is not a
conflict) · status `active` · not expired · `available_from` ≤ `needed_by` ·
quantity left > 0 in a compatible unit · within `region.match_radius_m` ·
budget (same currency, price per unit ≤ budget per unit; donations pass).

**Distance** (decision D11) is road distance from OpenRouteService when
`ORS_API_KEY` is set, otherwise straight line:

1. Filter by straight line first. It is never longer than the road, so this
   is a safe pre-filter.
2. One ORS matrix request for the survivors.
3. Radius check and score again with the road value.

Unroutable pairs, ORS errors and quota responses fall back to straight line.
The results are cached (`app/matching/routing.py`).

**Map (web).** `GET /v1/route?from_lat&from_lon&to_lat&to_lon` (web addition)
returns the road path for one pair from the ORS directions API, thinned to
≤ 400 points and cached, with the same cooldown; no key, no route, an ORS
failure or a pair over 300 km gives a straight line with `source: "straight"`.
The charity page draws the site and the plan's offers on a Leaflet/OSM map:
solid lines follow the road, dashed are straight. Dealers get no map, since
the other side's site location is private.

**Price assumption** (contract is silent): `Offer.price` is for the whole
`quantity_available`, `max_price` for the whole `quantity_required`; compared
per SI unit. `price = null` is a donation (this part is in the contract).

### 3.4 Scoring — `score_offer` ✅

| Signal | Weight | Value | Reason code (params) |
|---|---|---|---|
| distance | 0.40 | `1 − d / radius` (road `d` when known) | `within_radius` (`distance_km`, `by_road`, `drive_min`) |
| price | 0.25 | donation 1 · `1 − offer_unit / budget_unit` · no budget 0.5 | `donation` · `price_under_budget` (`percent_below_budget`) · `price` (`amount_minor`, `currency`) |
| expiry | 0.20 | `1 − days_left / 30` | `expires_soon` (`days`, `date`) |
| batch | 0.15 | `min(1, remaining / outstanding)` | `covers_requirement` (`percent`) |

`score = Σ(weight × value) / Σ(weights present)`; missing data never lowers a
score. Reasons sorted by weight, weights sum to 1, never empty (fallback
`exact_category`). `REASON_PARAMS` in `scoring.py` lists every code and its
params; a test checks it against the emitted reasons and `en.json`.

### 3.5 Ranking and matches — `match_requirement` ✅

Region must be the requirement's country · closed or fully-met requirement →
`[]` · filter → score → sort `(−score, offer id)` → limit → `build_match`:
`id = uuid5(requirement:offer)` (deterministic), `quantity_matched =
min(outstanding, remaining)`, `expires_at = available_until`.

### 3.6 Mock repository — `repository.py` ✅

| Method | Behaviour |
|---|---|
| `upsert_requirements` | Idempotent on id → `created` / `unchanged` / `updated`; other org's `org_id` → `rejected` (`org_mismatch`) |
| `list_offers` | Fixture offers for the country |
| `list_matches` | `match_requirement`; another org's requirement → 404 |
| `reserve_match` | Must be `proposed`, quantity > 0, same dimension, ≤ offer remaining, ≤ still needed → else 409. Updates offer, requirement (`partially_matched` / `fulfilled`) and match |
| `get_changes` | Append-only log. No cursor = full snapshot (fixture offers are seeded as `create` events). Offers are public; requirement and match events only for their org. Cursor is opaque (log sequence); bad cursor → 400; `limit` clamped 1–500 |

In-memory, thread-locked, injectable clock. State resets on restart.

**Candidate pre-filter (both stores).** The matcher no longer loads every offer
in the country. `candidate_offers(requirement, radius_m)` returns only
same-category, active, unexpired offers with stock left and a straight line
within the radius × `RADIUS_SLACK` (1.02); on Postgres that is
`offers_lookup_idx` plus PostGIS `ST_DWithin` on the GiST index. Reverse
matching narrows requirements the same way (`open_requirements(category,
near, radius_m)`; no location = kept), and `/plan` loads only the
requirement's category on both sides, which is exact since category is a
hard constraint. A superset on purpose: the matcher still applies every
constraint, and a test checks on both stores that matching over the narrowed
set equals matching over everything.

### 3.7 Embeddings — `intake/embeddings.py` ✅ (lexical)

1. `embed(text)`: lowercase, strip punctuation, pad each word with spaces,
   count character trigrams, L2-normalise.
2. Each category = its key words + synonyms (English, Indian trade terms,
   Hindi transliterations such as `sariya`, `eent`, `reti`, a few German).
3. `suggest_categories(text)`: per category, best cosine over its phrases,
   comparing the whole text and each word; keep ≥ 0.2; top 3, ties by key.

Used in `validate_against_taxonomy`: an unknown category now reports
`closest: steel.rebar, …`, which goes into the retry prompt. The web app can
use it for search-as-you-type.

**Why lexical, not semantic:** no AI provider is chosen, and a semantic
embedding service or local model would add a dependency and a key. Trigrams handle typos, plurals and
transliteration, and are deterministic and testable. They do not handle
synonyms that share no letters ("masonry unit" ≠ "brick") — those go in the
synonym list. Upgrading means replacing `embed`. Synonyms stay B2-internal
because adding a field to `taxonomy.v1.json` would change the frozen contract.

### 3.8 Intake parser — `intake/parser.py` + `intake/llm.py` ✅ (dummy)

**Scope: text only.** An LLM is used for parsing the listing text. Photos are
just photos: `to_item_spec(..., photo_urls=[...])` attaches them to the
`ItemSpec` unchanged, and they are never sent to the model (a test checks the
provider only ever receives a string). The contract's `SpecSource.photo_parse`
value is left in place but unused, since removing it would change the frozen
contract.

**Provider: not chosen.** The parser calls an `LLMClient`:

```python
class LLMClient(Protocol):
    def extract(self, text, *, country, system_prompt, problems) -> ParsedItem: ...
```

`get_llm()` returns `DummyLLM`, so the pipeline runs with no key, network or
vendor. Plugging in a real provider = implement `extract` (send
`system_prompt` + text, use `problems` on a retry) and return it from
`get_llm()`. `system_prompt(country)` and `retry_note(problems)` are ready for
it.

`DummyLLM` algorithm (deterministic):

| Field | Rule |
|---|---|
| category | best lexical match (`suggest_categories`, similarity ≥ 0.4), else `unknown` |
| quantity | first `<number> <unit>` whose SI unit is the category's → else first one found → else a bare number not next to "grade/class/opc/zone/fe" → converted with `to_si` |
| attributes | enum values named in the text (`Fe500`, `OPC 53`, `zone II`) · `230x110x75` → length/width/height · one `<n> mm` if the category has one free mm attribute · `washed` / `untreated` booleans |
| condition | salvage / used / new keywords, else surplus |
| confidence | similarity, halved without a quantity, **capped at 0.79** so a human always confirms |

The dummy gets no retry (it would return the same answer).

`parse_text_validated`: extract → **clean attributes** → validate → if
problems and the provider is not the dummy, retry once with them (including
category suggestions) → `ParseResult(parsed, problems, attempts)`.
`needs_review` if problems remain or confidence < 0.8.

`validate_against_taxonomy`: category exists (else suggestions) → unit matches
→ no unknown attributes → required present → types and enum values.

Try it from `backend/`:
`.venv/Scripts/python -c "from app.intake.parser import parse_text_validated as p; print(p('800 kg TMT sariya 12mm Fe500', country='IN'))"`

### 3.9 Validation — `app/validation.py` ✅ (decision D12)

One rule set for intake, `POST /v1/requirements:batch` and `POST /v1/offers`:
category exists for the country · unit is the category's unit · no unknown
attribute keys · types and enum values · item country = record country.
Missing required attributes never reject: a requirement can ask for "any
brick", and the dealer form can list a hand-picked category with no attributes
(`offer_warnings` reports them for the form to prompt). Attributes are cleaned
first ("fe500" → "Fe500") and stored cleaned.
A bad requirement comes back `rejected` with `invalid_item_spec` and its
problems; a bad offer is a 422 listing every problem.

### 3.10 Delivery cost and drive time — `matching/delivery.py` ✅ (decision D13)

Config per country in `contract/delivery/{IN,DE}.json` (diesel price, vehicle
ladder, max drive time, detour factor) and `contract/delivery/kg_per_unit.json`.

- **Estimate:** load = quantity × kg/unit → smallest vehicle that carries it
  (or trips of the largest) → km by road (or straight line × detour) × 2 →
  base fee + km × (fuel use × diesel price + other cost/km).
- **Drive time:** hard limit (`max_drive_min`: DE 75, IN 90) and, when the
  road route is known, the distance signal is `1 − minutes / max`.
- **Delivery signal (weight 0.15):** cost per unit relative to the other
  candidates (cheapest 1, dearest 0); reason `delivery_estimate`.
- **Budget stays on the goods price** (`max_price` is a price for material).

**Live diesel** (`matching/fuel.py`): with `COLLECTAPI_KEY`, the fuel price
comes from CollectAPI (`europeanCountries` for DE, `otherCountriesDiesel` for
IN, set under `fuel.live` in the config), cached 12 h per list, 10 min
cooldown after an error, last good value kept on a failed refresh, and
ignored if outside 0.5–2× the static price. Otherwise the static price.

Weights now: distance 0.30 · price 0.25 · expiry 0.18 · delivery 0.15 · batch 0.12.

### 3.11 Reverse matching — `scoring.match_offer` ✅ (decision D14)

Offer → the open requirements it could serve. Same constraints and signals,
same match ids as the forward direction, ranked by score, then priority, then
earliest `needed_by`; skips the dealer's own org. Endpoint for dealers:
`GET /v1/offers/{id}/matches`. The web dealer page shows it under each
active listing (how much each request could take, distance, pickup estimate,
fit), never the other org's requirement itself.

### 3.12 Matcher v2 — `matching/allocation.py` ✅ (decision D15)

Priority-weighted max-min fair allocation over every open requirement in the
country:

1. Serve the least-covered requirement (coverage ÷ (1 + priority)).
2. Pick its offer: among options within 0.1 of its best score, the least
   contested.
3. Grant the fair share (the offer's remainder split by weight among those
   competing), at least 2 % of the need and a whole piece.

With one requirement this is lot combining. Endpoint:
`GET /v1/requirements/{id}/plan` returns `matches` (`quantity_matched` = planned share,
reason `planned_share`), `quantity_covered`, `quantity_outstanding`,
`complete`; each match is reservable as usual. Pairs already reserved or
confirmed (any org) are excluded before allocating, so a plan never proposes a
match that would 409 and a reserved pair claims no share. 100 × 100 ≈ 1.5 s.

## 4. Tests

| File | Tests | Covers |
|---|---|---|
| `test_normalise.py` | 17 | units, bag size, money, FX, attribute cleanup |
| `test_embeddings.py` | 31 | vectors, suggestions incl. all 1.1.0 categories, synonyms + labels for every category |
| `test_matching.py` | 39 | every constraint and signal, ranking, match ids, reason codes ↔ `en.json` |
| `test_routing.py` | 25 | ORS client, cache, cooldown, road distance in the matcher |
| `test_delivery.py` | 16 |
| `test_fuel.py` | 15 | live diesel: both list formats, FX, cache, cooldown, stale value, plausibility, estimate | estimate formula, vehicle choice, drive-time limit and signal, delivery signal |
| `test_validation.py` | 15 | every rule, cleaning, batch rejection in order, offer 422 |
| `test_allocation.py` | 19 | reverse matching, lot combining, fairness, priority, no over-allocation, plan + reserve over HTTP |
| `test_parser.py` | 32 | parsing, cleanup, retry, review flag, photos attached not parsed |
| `test_repository.py` (B1 + B2) | 51 | mock and Postgres stores |
| B1 tests | 35 | contract shape, auth, web endpoints, intake endpoint, sign-up |

## 5. Still open

| Item | Who | Note |
|---|---|---|
| Choose an AI provider | team | Then implement `LLMClient` for it; nothing else in B2 changes. Leftover `ANTHROPIC_API_KEY` in `config.py`, `docker-compose.yml` and the `anthropic` dependency in `pyproject.toml` are unused until then |
| Agree price semantics | B1 + B2 + Team A | Then note it in `openapi.yaml` |
| Grade substitution (`Fe550` for `Fe500`) | B2 | Needs an "ordered" flag on enum attributes (contract change) |
| Fixture dates | B2 | Offers expire Dec 2026 – Feb 2027; tests pin the clock, the live mock does not |
| Weights untuned | B2 | 0.30 / 0.25 / 0.18 / 0.15 / 0.12 are reasoned, not fitted to data |
| Delivery rates static; fuel is national | B2 | Diesel is live from CollectAPI with `COLLECTAPI_KEY` (one national price per country, India's converted from USD at the static demo FX rates); vehicle fees and per-km costs in `contract/delivery/*.json` are still estimates |
| `/v1/matches` (v1) still lists full quantities | B2 | The web charity page now shows `/plan` by default (v1 list behind "Show all"); Team A's app still uses v1 |
| `/v1/matches` re-proposes a pair already reserved | B2 + Team A | After a partial reservation v1 returns that requirement × offer again as `proposed`, but the match id is per pair, so reserving it is a 409. `/plan` skips reserved pairs (`repo.reserved_pairs` → `allocate(exclude=…)`); v1 is frozen, so the web hides them. Team A's app should treat a 409 there as "already reserved" |
| Translations other than English | later | Per the README, all locales are filled in one pass at the end |
