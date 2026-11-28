-- Tighten Data API access on top of 0001.
--
-- This project still auto-grants every new public table to anon and
-- authenticated, which made 0001's narrow grants a no-op: anon held full
-- CRUD, and policies with no `to` clause let signed-out visitors read every
-- active offer, pickup location included. RLS alone blocked the writes, but
-- the grant layer is meant to be a second wall, not an open door.

-- ---------------------------------------------------------------- helpers

-- SECURITY DEFINER helpers in `public` are callable by anyone via
-- /rest/v1/rpc. A schema the Data API does not expose keeps them usable from
-- policies without publishing them as endpoints.
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated, service_role;

create or replace function private.current_org_id()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select org_id from public.org_members where user_id = (select auth.uid());
$$;

create or replace function private.current_org_role()
returns public.org_role
language sql
stable
security definer
set search_path = ''
as $$
  select role from public.org_members where user_id = (select auth.uid());
$$;

revoke all on function private.current_org_id(), private.current_org_role()
  from public, anon;
grant execute on function private.current_org_id(), private.current_org_role()
  to authenticated, service_role;

-- ---------------------------------------------------------------- policies

-- Recreated so each names its role and calls the private helpers. The
-- `(select ...)` wrapper lets Postgres evaluate the helper once per query
-- instead of once per row.

drop policy if exists regions_read_all on public.regions;
drop policy if exists orgs_read_own on public.orgs;
drop policy if exists org_members_read_own on public.org_members;
drop policy if exists offers_read on public.offers;
drop policy if exists offers_write_own on public.offers;
drop policy if exists requirements_rw_own on public.requirements;
drop policy if exists matches_read_either_side on public.matches;
drop policy if exists matches_write_requester on public.matches;
drop policy if exists changes_read_own on public.changes;

create policy regions_read_all on public.regions
  for select to anon, authenticated
  using (true);

create policy orgs_read_own on public.orgs
  for select to authenticated
  using (
    id = (select private.current_org_id())
    or (select private.current_org_role()) = 'admin'
  );

create policy org_members_read_own on public.org_members
  for select to authenticated
  using (
    org_id = (select private.current_org_id())
    or (select private.current_org_role()) = 'admin'
  );

-- Active offers stay readable across orgs — that is the marketplace — but
-- only to signed-in partners, never to anonymous visitors.
create policy offers_read on public.offers
  for select to authenticated
  using (
    status = 'active'
    or org_id = (select private.current_org_id())
    or (select private.current_org_role()) = 'admin'
  );

create policy offers_write_own on public.offers
  for all to authenticated
  using (org_id = (select private.current_org_id()))
  with check (org_id = (select private.current_org_id()));

create policy requirements_rw_own on public.requirements
  for all to authenticated
  using (
    org_id = (select private.current_org_id())
    or (select private.current_org_role()) = 'admin'
  )
  with check (org_id = (select private.current_org_id()));

create policy matches_read_either_side on public.matches
  for select to authenticated
  using (
    requirement_org = (select private.current_org_id())
    or offer_org = (select private.current_org_id())
    or (select private.current_org_role()) = 'admin'
  );

create policy matches_write_requester on public.matches
  for update to authenticated
  using (requirement_org = (select private.current_org_id()))
  with check (requirement_org = (select private.current_org_id()));

create policy changes_read_own on public.changes
  for select to authenticated
  using (org_id = (select private.current_org_id()));

drop function if exists public.current_org_id();
drop function if exists public.current_org_role();

-- ---------------------------------------------------------------- grants

-- Reset the auto-granted privileges, then grant back only what a policy can
-- actually let through. service_role keeps its grants from 0001.
revoke all on
  public.regions, public.orgs, public.org_members, public.offers,
  public.requirements, public.matches, public.changes
  from anon, authenticated;
revoke all on sequence public.changes_id_seq from anon, authenticated;

grant select on public.regions to anon, authenticated;
grant select on public.orgs, public.org_members to authenticated;
grant select, insert, update, delete on public.offers, public.requirements to authenticated;
grant select, update on public.matches to authenticated;
grant select on public.changes to authenticated;
