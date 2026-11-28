# B2 decision log — intake + matching

B2 owns AI parsing and matching, so on those topics these decisions take
precedence architecturally. Other docs (README, SETUP, status) follow this
log. Newest first. Each entry says what was decided, why, and what it touches.

Status: **Decided** = in force · **Assumed** = in force until the team
confirms or overrides · **Open** = needs a decision.

---

### D15 — Matcher v2: fair allocation and combined plans · Decided · 2026-11-28

- **What:** `app/matching/allocation.py` splits the available offers across
  every open requirement in a country, with priority-weighted max-min
  fairness:
  1. The least-covered requirement, relative to `1 + priority`, is served
     next.
  2. It takes its best offer, preferring the least contested one among
     near-equal scores.
  3. It gets the fair share of that offer: the remainder split by weight
     among the requirements competing for it.
  Each requirement's grants form its **plan**, which combines several offers
  when one isn't enough.
- **Endpoint:** `GET /v1/requirements/{id}/plan` (web addition). The plan's
  matches use the normal match ids, and `quantity_matched` is the planned
  share, so the existing reserve endpoint works.
- **Why:**
  - In v1, two charities could both be shown the same 250 kg and the second
    got a 409.
  - In v1, a need larger than any single offer had no plan.
- **Limits:**
  - Grants are at least 2% of a need, which bounds the work.
  - 100 × 100 takes about 1.5 s, mostly the v1 scoring.
  - Other orgs' requirements are used for the split but never returned.

### D14 — Reverse matching: offer → requirements · Decided · 2026-11-28

- **What:** `match_offer` finds the open requirements an offer could serve.
  It uses the same constraints, signals and match ids as the forward
  direction, and ranks by score, then priority, then the earliest `needed_by`.
- **Endpoint:** `GET /v1/offers/{id}/matches`, dealer-only, own offers.
- **Why:** before this, matching only ran when a charity asked. A dealer
  listing surplus could not see the demand for it.

### D13 — Delivery cost and drive time in scoring · Decided · 2026-11-28

- **What:**
  - Delivery cost is estimated from load weight (vehicle and trips), road km
    (or straight line × detour), diesel price and per-km costs.
  - It becomes a **signal** with weight 0.15, relative to the other offers,
    with the reason `delivery_estimate`.
  - Drive time is a **hard limit** (`max_drive_min`) and the basis of the
    distance signal when the road route is known.
  - Config lives in `contract/delivery/{CC}.json` and `kg_per_unit.json`, new
    files rather than new contract fields.
- **Budget stays on the goods price.** `max_price` is the contract's price
  for material, not transport.
- **Weights:** distance 0.30 · price 0.25 · expiry 0.18 · delivery 0.15 ·
  batch 0.12.
- **Limits:** fuel prices and rates are static demo values. A live diesel
  source only has to replace `price_minor_per_litre`.

### D12 — One validator for requirements, offers and intake · Decided · 2026-11-28

- **What:** `app/validation.py` checks the category, unit, attribute keys,
  types, enum values and item country for every requirement and offer.
  Attributes are cleaned first and stored cleaned.
  - Missing required attributes never reject. A requirement can ask for
    "any brick", and B1's dealer form sends `attributes: {}` when the
    category is picked by hand. For offers they are a warning
    (`offer_warnings`), not an error.
  - A bad requirement is `rejected` (`invalid_item_spec`, with its problems),
    which the contract already allows.
  - A bad offer is a 422 listing every problem. This replaces the partial
    category and unit check in the offers router.
- **Why:** a typo in a requirement or offer used to mean it silently never
  matched.
- **Also, taxonomy 1.1.0:** 13 categories were added (mortar, gravel,
  plywood, beam, mesh, PVC pipe, electrical wire, door, window, clay roof
  tile, insulation, plasterboard, paint), so a basic house bill of materials
  can match. The change is additive: the region configs pin 1.1.0, and items
  stored as 1.0.0 stay valid.

### D11 — Road distance via OpenRouteService, straight line as fallback · Decided · 2026-11-28

- **What:** with `ORS_API_KEY` set, the matcher filters, scores and reports by
  **road distance and drive time** from the OpenRouteService matrix API
  (`app/matching/routing.py`). Without a key, it uses straight-line distance
  as before.
- **How:**
  1. Straight-line distance is never longer than the road, so it is a free
     pre-filter. Only offers already inside the radius in a straight line go
     to ORS.
  2. One matrix request covers the site and all those candidates (chunked at
     49).
  3. Then the radius check, the distance score and `Match.distance_m` use the
     road value.
- **Robustness:**
  - Results are cached per (site, pickup) pair.
  - A pair ORS cannot route uses straight line.
  - Any error, timeout or quota response uses straight line, and ORS is
    skipped for 60 s, so a dead service never slows listings.
  - Tests and CI never call ORS: `conftest.py` clears the key.
- **Contract:** unchanged. `within_radius` gained the params `by_road` and
  `drive_min` (`None` for straight line). Reason params are an open object, and
  the English string `{distance_km} km away` still works.
- **Why:** straight line misjudges detours (rivers, highways, one-way
  systems), and road distance is the basis for delivery cost later. ORS is
  open-source routing on OpenStreetMap data, with a free tier.
- **Limits:**
  - The free tier has a daily quota; the cache keeps repeat listings off it.
  - The profile is `driving-car` by default; set `ORS_PROFILE=driving-hgv` for
    truck routing.

### D9 — Reason strings live in `web/src/i18n/en.json`, params set by the matcher · Decided · 2026-11-28

- **What:** there is one English source for `match.reason.*`:
  `web/src/i18n/en.json` (moved from `public/i18n/` with the React app). The duplicate `contract/i18n/en.json` was removed. The
  matcher (`REASON_PARAMS` in `scoring.py`) defines the codes and their params,
  and the strings follow it.
- **Params now:** `within_radius {distance_km}` (renamed from `km` to match
  the web) · `expires_soon {days, date}` (`date` = UTC ISO date, the app
  formats it) · `price_under_budget {percent_below_budget}` · `price
  {amount_minor, currency}` · `covers_requirement {percent}` · `donation`,
  `exact_category` (none).
- **Why:** two files with different param names rendered raw `{date}`-style
  placeholders. A test now fails if a code has no string or a string uses a
  param the matcher does not send.
- **Touches:** `web/src/i18n/en.json` (three keys added, none changed), test in
  `test_matching.py`.

### D8 — German mock offers around Munich · Assumed · 2026-11-28

- **What:** `contract/fixtures/offers.json` gained 6 DE offers around Munich
  (one in Nuremberg, outside the 75 km radius, to show filtering), next to the
  10 Mumbai ones.
- **Why:** the web app now defaults to DE and B1 plans a German seed city.
  Munich is SETUP.md's placeholder; change the coordinates if the team picks
  another city.

### D7 — No AI provider chosen; parser runs on a dummy · Decided · 2026-11-28

- **What:** the parser talks to an `LLMClient` protocol
  (`app/intake/llm.py`). The default, `DummyLLM`, is deterministic and
  rule-based. No vendor SDK is called, and no key is needed.
- **Why:** the provider is not chosen. The intake flow, validation and tests
  must not depend on one.
- **Consequences:**
  - Dummy confidence is capped at 0.79, so every dummy parse is confirmed by a
    human.
  - The dummy gets no retry.
  - Adding a provider = implement `extract`, return it from `get_llm()`.
  - `ANTHROPIC_API_KEY` (`config.py`, `docker-compose.yml`, `.env.example`)
    and the `anthropic` dependency are scaffold leftovers, unused. They stay
    until a provider is chosen, then get replaced or removed.
  - SETUP.md no longer lists an AI key for Vercel.

### D6 — The LLM parses text only; photos are just photos · Decided · 2026-11-28

- **What:** only the listing text goes to the LLM. Photos are attached
  unchanged as `ItemSpec.photo_urls` and never analysed.
- **Why:** product decision. It also removes the one call SETUP.md expected
  to break Vercel's request-time cap.
- **Consequences:**
  - `parse_photo*` removed.
  - The contract's `SpecSource.photo_parse` value stays but is unused.
    Removing it would change the frozen contract, so it waits for a contract
    update with Team A.

### D5 — Lexical embeddings, not semantic · Decided · 2026-11-28

- **What:** category suggestion uses character-trigram vectors with cosine
  similarity, plus a B2-internal synonym list (English, Indian trade terms,
  Hindi transliterations, German).
- **Why:**
  - No provider is chosen (D7), and a semantic embedding service would add a
    dependency and a key.
  - Trigrams handle typos, plurals and transliteration, and are
    deterministic.
  - Synonyms stay out of `taxonomy.v1.json` so the contract is untouched.
- **Limit:** synonyms that share no letters must be listed by hand.

### D4 — Price is per lot, compared per unit · Assumed · 2026-11-28

- **What:** `Offer.price` is for the whole `quantity_available`, and
  `max_price` for the whole `quantity_required`. Both are compared per SI
  unit. `price = null` is a donation, which the contract states.
- **Why:** the contract does not say. Per-lot is how surplus is usually
  listed.
- **Needs:** confirmation from B1 and Team A, then a note in `openapi.yaml`.

### D3 — No grade substitution in v1 · Decided · 2026-11-28

- **What:** an Fe550 offer does not satisfy an Fe500 request. Attributes must
  agree: numbers within 2 %, text case-insensitive. An attribute the offer
  does not mention is not a conflict.
- **Why:** substitution needs an "ordered" flag on enum attributes, which is a
  taxonomy and contract change.

### D2 — Reserving counts toward fulfilment in the mock · Decided · 2026-11-28

- **What:** `reserve_match` adds to `quantity_fulfilled`. The requirement
  becomes `partially_matched`, then `fulfilled`.
- **Why:** it makes the demo loop's "BOM turns green" visible without a
  separate confirm step.

### D1 — Matching stays within one country; no currency conversion in matching · Decided · 2026-11-28

- **What:** a different country or currency is a hard-constraint drop.
  `convert_money` exists (static demo rates) for reporting only.
- **Why:** radius and standards are per country anyway. Live FX is out of
  scope.

---

## Open

| # | Question | Owner |
|---|---|---|
| O1 | Which AI provider (D7)? | team |
| O2 | Confirm price semantics (D4) | B1, B2, Team A |
| O3 | ~~Intake HTTP endpoint~~ Resolved: `POST /v1/intake:parse` (dealer or charity), a web-only addition outside the Team A contract, so no contract change | B1 |
| O4 | ~~Photo parsing~~ Resolved: there is no photo parsing; photos are just photos, attached as `photo_urls` (D6). `SpecSource.photo_parse` is never produced; it can be dropped in a future contract version | — |
| O6 | Check taxonomy 1.1.0 against Team A's house-template materials | B2, Team A |
| O5 | Real German seed city (D8) | team |
