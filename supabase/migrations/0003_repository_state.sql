-- Columns SupabaseRepository needs to round-trip the contract exactly.

-- The contract nests an ItemSpec with its own id and quantity inside every
-- offer and requirement. The flat columns (category, attributes, ...) stay as
-- the queryable projection; the verbatim spec is what the API returns, so a
-- replayed requirement from Team A's offline outbox compares as unchanged.
alter table public.offers add column item_spec jsonb not null;
alter table public.requirements add column item_spec jsonb not null;

-- "Nothing reserved / fulfilled yet" is absent in the contract, not zero.
-- Keeping that distinction avoids reporting an unchanged requirement as
-- updated just because the database filled in a default.
alter table public.offers
  alter column quantity_reserved drop not null,
  alter column quantity_reserved drop default;
alter table public.requirements
  alter column quantity_fulfilled drop not null,
  alter column quantity_fulfilled drop default;

-- Offer events are public marketplace listings everyone syncs; a null org_id
-- marks them. Requirement and match events stay scoped to their org.
alter table public.changes alter column org_id drop not null;

drop policy if exists changes_read_own on public.changes;
create policy changes_read_own on public.changes
  for select to authenticated
  using (org_id is null or org_id = (select private.current_org_id()));
