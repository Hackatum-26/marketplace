# Architecture overview — how B2 connects to the whole project

Diagrams use [Mermaid](https://mermaid.js.org/); GitHub and most Markdown
viewers render them.

Legend: **B2** = intake + matching (this side) · **B1** = web, data, API ·
**Team A** = offline site app.

## 1. The whole system

```mermaid
flowchart LR
    subgraph TeamA["Team A — offline site app"]
        plan["Plan house<br/>BOM + shortfall"]
        outbox["Offline outbox"]
        plan --> outbox
    end

    subgraph Web["B1 — web app (dealer + charity pages)"]
        dealer["Dealer: new listing,<br/>my listings, confirm reservation"]
        charity["Charity: requirements,<br/>ranked matches, reserve"]
    end

    subgraph API["FastAPI service  /v1  (contract frozen 16:30)"]
        routers["routers/<br/>requirements, matches,<br/>taxonomy, regions, changes"]
        repo["repository.py<br/>Repository protocol"]
        routers --> repo
    end

    subgraph B2["B2 — intake + matching"]
        parser["intake/parser.py<br/>listing text → ItemSpec<br/>(photos attached, not parsed)"]
        norm["normalise.py<br/>units + money"]
        match["matching/scoring.py<br/>filter + rank"]
        store["contract_store.py<br/>taxonomy + region loader"]
    end

    subgraph Contract["contract/  (shared, versioned)"]
        openapi["openapi.yaml"]
        tax["taxonomy/taxonomy.v1.json"]
        reg["regions/IN.json, DE.json"]
        i18n["web/src/i18n/en.json<br/>reason strings"]
    end

    db[("Supabase<br/>Postgres + PostGIS + RLS")]
    llm["LLMClient (intake/llm.py)<br/>DummyLLM today —<br/>AI provider not chosen"]

    outbox -- "POST /v1/requirements:batch" --> routers
    plan -- "GET /v1/taxonomy, /v1/regions" --> routers
    charity -- "GET /v1/requirements/{id}/matches<br/>POST /v1/matches/{id}/reserve" --> routers
    dealer --> routers

    repo -- "MOCK_MODE=false<br/>(SupabaseRepository, B1)" --> db
    repo -- "MOCK_MODE=true<br/>(MockRepository, B2, wired)" --> match
    fixtures["contract/fixtures/offers.json"] --> repo

    parser --> store
    match --> store
    parser --> norm
    parser -- "listing text only<br/>(photos never sent)" --> llm
    store --> tax
    store --> reg
    charity -. "renders match.reason.*" .-> i18n
    plan -. "renders match.reason.*" .-> i18n
    routers -. "validated by" .-> openapi
```

## 2. Who owns what

| Piece | Owner | Lives in |
|---|---|---|
| Web pages (dealer, charity) | B1 | `web/` (React app: sign-in and charity page live, dealer page next) |
| Supabase schema, RLS, auth | B1 | `supabase/migrations/`, `backend/app/auth.py` |
| `SupabaseRepository` | B1 | `backend/app/supabase_repository.py` ([deep dive](05-b1-architecture.md)) |
| REST routers | B1 | `backend/app/routers/` |
| Taxonomy JSON | **B2** | `contract/taxonomy/` |
| Intake parser | **B2** | `backend/app/intake/parser.py` |
| Normaliser | **B2** | `backend/app/normalise.py` |
| Matcher | **B2** | `backend/app/matching/scoring.py` |
| `MockRepository` (wires the matcher in) | **B2** | `backend/app/repository.py` |
| API contract | shared, frozen 16:30 | `contract/openapi.yaml`, `backend/app/schemas.py` |

## 3. The connection points (where B2 plugs in)

```mermaid
sequenceDiagram
    participant A as Team A app
    participant R as Router (B1)
    participant Repo as Repository
    participant M as Matcher (B2)
    participant S as contract_store (B2)

    A->>R: POST /v1/requirements:batch
    R->>Repo: upsert_requirements()
    Note over Repo: stores requirement (idempotent on id)

    A->>R: GET /v1/requirements/{id}/matches
    R->>Repo: list_matches(id)
    Repo->>Repo: list_offers(country)
    Repo->>S: load_region(country)
    Repo->>M: match_requirement(requirement, offers, region)
    M-->>Repo: [Match] (score, reasons, quantity_matched)
    Repo-->>R: [Match]
    R-->>A: ranked matches with reasons

    A->>R: POST /v1/matches/{id}/reserve
    R->>Repo: reserve_match()
```

The plug-in points, and their state:

1. **`list_matches` → `match_requirement`** ✅ wired in `MockRepository`.
   `SupabaseRepository` (B1) should call the same `match_requirement` with
   offers it loads from the database.
2. **`reserve_match`** ✅ wired in `MockRepository` (404 / 409 per contract).
3. **`upsert_requirements`** ✅ idempotent on id in `MockRepository`.
4. **Intake** (`parse_text_validated`) ⬜ has no endpoint yet. Only the
   listing text goes to the LLM; photos are stored as `photo_urls` and never
   analysed. B1's "new listing" page would call it, and adding one needs
   Team A told (contract change). `suggest_categories` can back a
   search-as-you-type box on the same page.
5. **Taxonomy and regions** ✅ served through `contract_store`.
6. **`get_changes`** ✅ in `MockRepository` (snapshot + cursor); still `501`
   in `SupabaseRepository` (B1).
7. **Reason strings** ✅ `web/src/i18n/en.json` (one source; params defined by
   the matcher, see decision D9) — both apps render
   `match.reason.<code>` from it.

Mock data lives in `contract/fixtures/offers.json` (10 offers around Mumbai,
6 around Munich).

B2 architecture decisions: [03-decision-log.md](03-decision-log.md).
In mock mode all 7 contract endpoints answer; none return `501`.

## 4. Rules that cross the boundary

- **Money**: integer minor units + ISO currency, never floats.
- **Units**: SI only (`m2 m3 kg m pcs l`) once data is inside the system.
- **Match reasons**: `{code, params}`, never prose. The apps render
  `match.reason.<code>` through i18n.
- **IDs**: client-generated UUIDs; the batch endpoint is idempotent on them.
- **Radius**: always from the region config, never a constant in code.
