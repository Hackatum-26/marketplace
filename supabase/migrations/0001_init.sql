-- Doel Exchange base schema. B1 owns this file.
--
-- Invariants enforced here rather than in app code:
--   * org_id on every tenant table, with row-level security on top
--   * country_code on every tenant table
--   * money as integer minor units + ISO 4217, never numeric/float
--   * quantities in SI units only
--   * ids supplied by the client (Team A generates UUIDs offline)

-- Supabase keeps extensions out of public (spatial_ref_sys would otherwise be
-- exposed through the Data API), and the migration role's search_path does
-- not include `extensions` — hence the schema-qualified geography columns.
create extension if not exists postgis with schema extensions;

-- ---------------------------------------------------------------- enums

create type unit_si as enum ('m2', 'm3', 'kg', 'm', 'pcs', 'l');
create type item_condition as enum ('new', 'surplus', 'used', 'salvage');
create type spec_source as enum ('manual', 'text_parse', 'photo_parse');
create type org_role as enum ('dealer', 'charity', 'admin');
create type offer_status as enum ('draft', 'active', 'reserved', 'closed', 'expired');
create type requirement_status as enum
  ('open', 'partially_matched', 'fulfilled', 'cancelled');
create type match_status as enum
  ('proposed', 'reserved', 'confirmed', 'declined', 'expired');

-- ---------------------------------------------------------------- regions

-- Region config lives in contract/regions/*.json as the source of truth;
-- this table is the queryable copy the API and SQL policies can join on.
create table regions (
  country_code       char(2) primary key,
  currency           char(3) not null,
  units              text not null default 'metric',
  languages          text[] not null,
  default_locale     text not null,
  timezone           text not null,
  standards_provider text not null,
  match_radius_m     integer not null check (match_radius_m >= 0),
  taxonomy_version   text not null,
  receipt_template   text,
  house_templates    jsonb not null default '[]'::jsonb
);

-- ---------------------------------------------------------------- orgs

create table orgs (
  id           uuid primary key,
  name         text not null,
  country_code char(2) not null references regions(country_code),
  role         org_role not null,
  created_at   timestamptz not null default now()
);

-- Maps a Supabase auth user to their org. The JWT carries org_id in
-- app_metadata; this table is what the policies below read so a stale token
-- cannot widen access.
create table org_members (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  org_id     uuid not null references orgs(id) on delete cascade,
  role       org_role not null,
  created_at timestamptz not null default now()
);

create index org_members_org_id_idx on org_members(org_id);

-- ---------------------------------------------------------------- offers

create table offers (
  id                    uuid primary key,
  org_id                uuid not null references orgs(id) on delete cascade,
  country_code          char(2) not null references regions(country_code),

  taxonomy_version      text not null,
  category              text not null,
  attributes            jsonb not null default '{}'::jsonb,
  condition             item_condition not null default 'surplus',
  description           text,
  photo_urls            text[] not null default '{}',
  spec_source           spec_source not null default 'manual',
  spec_confidence       real check (spec_confidence between 0 and 1),

  quantity_value        numeric(14, 4) not null check (quantity_value >= 0),
  quantity_unit         unit_si not null,
  quantity_reserved     numeric(14, 4) not null default 0
                          check (quantity_reserved >= 0),

  -- null price means donation
  price_amount_minor    bigint check (price_amount_minor >= 0),
  price_currency        char(3),

  pickup_location       extensions.geography(point, 4326) not null,
  available_from        timestamptz,
  available_until       timestamptz,
  status                offer_status not null default 'active',
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),

  constraint offers_price_complete check (
    (price_amount_minor is null and price_currency is null)
    or (price_amount_minor is not null and price_currency is not null)
  ),
  constraint offers_reserved_within_available check (
    quantity_reserved <= quantity_value
  )
);

create index offers_location_idx on offers using gist (pickup_location);
create index offers_lookup_idx on offers (country_code, category, status);
create index offers_org_idx on offers (org_id);

-- ---------------------------------------------------------------- requirements

create table requirements (
  id                  uuid primary key,
  org_id              uuid not null references orgs(id) on delete cascade,
  country_code        char(2) not null references regions(country_code),
  project_id          uuid,

  taxonomy_version    text not null,
  category            text not null,
  attributes          jsonb not null default '{}'::jsonb,
  condition           item_condition not null default 'surplus',
  description         text,

  quantity_required   numeric(14, 4) not null check (quantity_required >= 0),
  quantity_fulfilled  numeric(14, 4) not null default 0
                        check (quantity_fulfilled >= 0),
  quantity_unit       unit_si not null,

  needed_by           timestamptz,
  priority            smallint not null default 1 check (priority between 0 and 3),
  location            extensions.geography(point, 4326),
  max_price_minor     bigint check (max_price_minor >= 0),
  max_price_currency  char(3),

  status              requirement_status not null default 'open',
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);

create index requirements_location_idx on requirements using gist (location);
create index requirements_lookup_idx on requirements (country_code, category, status);
create index requirements_org_idx on requirements (org_id);

-- ---------------------------------------------------------------- matches

create table matches (
  id               uuid primary key,
  requirement_id   uuid not null references requirements(id) on delete cascade,
  offer_id         uuid not null references offers(id) on delete cascade,

  -- Denormalised so a match row can be filtered by tenant without joining
  -- both parents in every policy.
  requirement_org  uuid not null references orgs(id) on delete cascade,
  offer_org        uuid not null references orgs(id) on delete cascade,
  country_code     char(2) not null references regions(country_code),

  score            real not null check (score between 0 and 1),
  distance_m       integer,
  reasons          jsonb not null default '[]'::jsonb,

  quantity_matched numeric(14, 4) not null check (quantity_matched > 0),
  quantity_unit    unit_si not null,

  status           match_status not null default 'proposed',
  expires_at       timestamptz,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),

  unique (requirement_id, offer_id)
);

create index matches_requirement_idx on matches (requirement_id, score desc);
create index matches_offer_idx on matches (offer_id);

-- ---------------------------------------------------------------- change feed

-- Append-only. GET /v1/changes pages over this by id so Team A's offline
-- sync has a stable, monotonic cursor.
create table changes (
  id          bigserial primary key,
  org_id      uuid not null references orgs(id) on delete cascade,
  entity      text not null check (entity in ('offer', 'requirement', 'match')),
  entity_id   uuid not null,
  op          text not null check (op in ('create', 'update', 'delete')),
  payload     jsonb,
  occurred_at timestamptz not null default now()
);

create index changes_org_cursor_idx on changes (org_id, id);

-- ---------------------------------------------------------------- RLS

alter table orgs         enable row level security;
alter table org_members  enable row level security;
alter table offers       enable row level security;
alter table requirements enable row level security;
alter table matches      enable row level security;
alter table changes      enable row level security;
alter table regions      enable row level security;

create or replace function current_org_id()
returns uuid
language sql
stable
security definer
set search_path = public
as $$
  select org_id from org_members where user_id = auth.uid();
$$;

create or replace function current_org_role()
returns org_role
language sql
stable
security definer
set search_path = public
as $$
  select role from org_members where user_id = auth.uid();
$$;

-- Region config and taxonomy are public reference data.
create policy regions_read_all on regions
  for select using (true);

create policy orgs_read_own on orgs
  for select using (id = current_org_id() or current_org_role() = 'admin');

create policy org_members_read_own on org_members
  for select using (org_id = current_org_id() or current_org_role() = 'admin');

-- Active offers are deliberately readable across orgs — that is the
-- marketplace. Everything else stays tenant-scoped.
create policy offers_read on offers
  for select using (
    status = 'active' or org_id = current_org_id() or current_org_role() = 'admin'
  );

create policy offers_write_own on offers
  for all using (org_id = current_org_id())
  with check (org_id = current_org_id());

create policy requirements_rw_own on requirements
  for all using (org_id = current_org_id() or current_org_role() = 'admin')
  with check (org_id = current_org_id());

-- Both sides of a match can see it; only the requesting side mutates it.
create policy matches_read_either_side on matches
  for select using (
    requirement_org = current_org_id()
    or offer_org = current_org_id()
    or current_org_role() = 'admin'
  );

create policy matches_write_requester on matches
  for update using (requirement_org = current_org_id())
  with check (requirement_org = current_org_id());

create policy changes_read_own on changes
  for select using (org_id = current_org_id());

-- ---------------------------------------------------------------- grants

-- Projects created after 2026-05-30 no longer auto-grant public tables to the
-- API roles; without these every Data API call fails with 42501. Each grant
-- mirrors what the policies above can actually allow — never a blanket
-- `grant all on all tables`, which would re-expose anything added later.
-- service_role bypasses RLS but not GRANTs, so the server needs its own.
-- anon gets reference data only.

grant select on regions to anon, authenticated;
grant select on orgs, org_members to authenticated;
grant select, insert, update, delete on offers, requirements to authenticated;
grant select, update on matches to authenticated;
grant select on changes to authenticated;

grant select, insert, update, delete
  on regions, orgs, org_members, offers, requirements, matches, changes
  to service_role;
grant usage on sequence changes_id_seq to service_role;

grant execute on function current_org_id(), current_org_role()
  to authenticated, service_role;

-- ---------------------------------------------------------------- triggers

create or replace function touch_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create trigger offers_touch before update on offers
  for each row execute function touch_updated_at();
create trigger requirements_touch before update on requirements
  for each row execute function touch_updated_at();
create trigger matches_touch before update on matches
  for each row execute function touch_updated_at();
