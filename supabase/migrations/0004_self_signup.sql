-- Self-service sign-up for dealers and charities.
--
-- The browser calls supabase.auth.signUp with three fields in user metadata:
-- signup_role, org_name, country_code. Before the user row is written, this
-- trigger creates a fresh org and copies org_id / role / country_code /
-- org_name into app_metadata, which is what the API and the JWT read and
-- which users cannot edit. After the row is written, it adds the
-- org_members row the RLS policies read.
--
-- Trust boundary: user metadata is attacker-controlled. So:
--   * org_id is always generated here. Any org_id the client sends is
--     ignored, so nobody can sign up into an existing org.
--   * role is allow-listed to dealer | charity. admin is never self-service.
--   * country_code must be a configured region; org_name is 2-120 chars.
--   * it only runs on INSERT. Editing user metadata later changes nothing.
-- Users that already carry app_metadata.org_id (the demo accounts created
-- with the admin API by backend/scripts/create_demo_users.py) are left
-- untouched, as are users created without signup_role.
--
-- Whether anyone can sign up at all is the Supabase Auth setting
-- "Allow new users to sign up". With it off, this trigger never fires for
-- the public.

create or replace function private.provision_signup()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  meta     jsonb := coalesce(new.raw_user_meta_data, '{}'::jsonb);
  v_role   text  := meta->>'signup_role';
  v_name   text  := btrim(coalesce(meta->>'org_name', ''));
  v_country text := upper(btrim(coalesce(meta->>'country_code', '')));
  v_org    uuid  := gen_random_uuid();
begin
  if coalesce(new.raw_app_meta_data, '{}'::jsonb) ? 'org_id' or v_role is null then
    return new;
  end if;

  if v_role not in ('dealer', 'charity') then
    raise exception 'signup_role must be dealer or charity' using errcode = '22023';
  end if;
  if char_length(v_name) not between 2 and 120 then
    raise exception 'org_name must be 2 to 120 characters' using errcode = '22023';
  end if;
  if not exists (select 1 from public.regions r where r.country_code = v_country) then
    raise exception 'country_code % is not a supported region', v_country using errcode = '22023';
  end if;

  insert into public.orgs (id, name, country_code, role)
  values (v_org, v_name, v_country, v_role::public.org_role);
  -- Tells provision_signup_member, in this same transaction, that this user
  -- is one this function set up.
  perform set_config('doel.provisioned_user', new.id::text, true);

  new.raw_app_meta_data := coalesce(new.raw_app_meta_data, '{}'::jsonb)
    || jsonb_build_object(
         'org_id', v_org,
         'role', v_role,
         'country_code', v_country,
         'org_name', v_name
       );
  return new;
end;
$$;

create or replace function private.provision_signup_member()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  -- Only the user provision_signup just set up, never an admin-created one.
  if current_setting('doel.provisioned_user', true) = new.id::text then
    insert into public.org_members (user_id, org_id, role)
    values (
      new.id,
      (new.raw_app_meta_data->>'org_id')::uuid,
      (new.raw_app_meta_data->>'role')::public.org_role
    )
    on conflict (user_id) do nothing;
  end if;
  return new;
end;
$$;

revoke all on function private.provision_signup(), private.provision_signup_member()
  from public, anon, authenticated;

drop trigger if exists provision_signup on auth.users;
create trigger provision_signup
  before insert on auth.users
  for each row execute function private.provision_signup();

drop trigger if exists provision_signup_member on auth.users;
create trigger provision_signup_member
  after insert on auth.users
  for each row execute function private.provision_signup_member();
