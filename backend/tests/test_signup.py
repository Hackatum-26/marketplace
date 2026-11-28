"""Self-service sign-up (supabase/migrations/0004_self_signup.sql), on Postgres.

Supabase Auth's signUp writes the user row as `supabase_auth_admin`, with
whatever the client put in user metadata. These tests insert the same way, so
they exercise the trigger under the role and privileges it runs with in
production. They need TEST_DATABASE_URL (see test_repository.py).
"""

import os
from uuid import UUID, uuid4

import pytest

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
HABITAT = "00000000-0000-0000-0000-00000000000b"  # the demo charity's org

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to run against Postgres"
)


@pytest.fixture
def db():
    import psycopg
    from psycopg.rows import dict_row
    from test_repository import _reseed

    _reseed(TEST_DATABASE_URL)
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        made: list[UUID] = []
        yield conn, made
        conn.execute("delete from auth.users where id = any(%s)", (made,))


def sign_up(db, user_meta: dict, app_meta: dict | None = None) -> dict:
    """Insert a user the way Supabase Auth does; return the stored row."""
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.types.json import Jsonb

    conn, made = db
    uid = uuid4()
    # Local Supabase gives its service roles the same password as postgres.
    auth_url = make_conninfo(TEST_DATABASE_URL, user="supabase_auth_admin")
    with psycopg.connect(auth_url, autocommit=True) as auth:
        auth.execute(
            """insert into auth.users (id, aud, role, email, raw_app_meta_data, raw_user_meta_data)
               values (%s, 'authenticated', 'authenticated', %s, %s, %s)""",
            (
                uid,
                f"{uid}@example.org",
                Jsonb(app_meta or {"provider": "email", "providers": ["email"]}),
                Jsonb(user_meta),
            ),
        )
    made.append(uid)
    return conn.execute(
        "select id, raw_app_meta_data as app from auth.users where id = %s", (uid,)
    ).fetchone()


def org(db, org_id) -> dict | None:
    return db[0].execute("select * from public.orgs where id = %s", (org_id,)).fetchone()


def member(db, user_id) -> dict | None:
    return (
        db[0].execute("select * from public.org_members where user_id = %s", (user_id,)).fetchone()
    )


@pytest.mark.parametrize("role", ["dealer", "charity"])
def test_sign_up_creates_an_org_and_sets_the_claims(db, role):
    user = sign_up(db, {"signup_role": role, "org_name": "  Bauhof Nord ", "country_code": "de"})
    app = user["app"]
    assert app["provider"] == "email"  # Supabase's own keys are kept
    assert (app["role"], app["country_code"], app["org_name"]) == (role, "DE", "Bauhof Nord")

    stored = org(db, app["org_id"])
    assert (stored["name"], stored["country_code"], stored["role"]) == ("Bauhof Nord", "DE", role)
    m = member(db, user["id"])
    assert (str(m["org_id"]), m["role"]) == (app["org_id"], role)


def test_client_supplied_org_id_is_ignored(db):
    # Signing up "into" the demo charity's org must not work.
    user = sign_up(
        db,
        {"signup_role": "charity", "org_name": "Intruder", "country_code": "IN", "org_id": HABITAT},
    )
    assert user["app"]["org_id"] != HABITAT
    assert str(member(db, user["id"])["org_id"]) == user["app"]["org_id"]
    assert org(db, HABITAT)["name"] == "Demo charity"


@pytest.mark.parametrize(
    "meta",
    [
        {"signup_role": "admin", "org_name": "Root", "country_code": "DE"},
        {"signup_role": "Dealer ", "org_name": "Typo", "country_code": "DE"},
        {"signup_role": "dealer", "org_name": "x", "country_code": "DE"},
        {"signup_role": "dealer", "org_name": "y" * 121, "country_code": "DE"},
        {"signup_role": "dealer", "org_name": "Nowhere Ltd", "country_code": "FR"},
        {"signup_role": "dealer", "org_name": "Nowhere Ltd"},
    ],
    ids=["admin", "unlisted-role", "short-name", "long-name", "unknown-country", "no-country"],
)
def test_invalid_sign_up_is_refused_and_leaves_nothing_behind(db, meta):
    import psycopg

    before = db[0].execute("select count(*) as n from public.orgs").fetchone()["n"]
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        sign_up(db, meta)
    assert db[0].execute("select count(*) as n from public.orgs").fetchone()["n"] == before


def test_admin_created_accounts_are_left_alone(db):
    # create_demo_users.py sets app_metadata itself through the admin API.
    claims = {
        "org_id": HABITAT,
        "role": "charity",
        "country_code": "IN",
        "org_name": "Demo charity",
    }
    user = sign_up(
        db, {"signup_role": "dealer", "org_name": "Ignored", "country_code": "DE"}, claims
    )
    assert user["app"] == claims
    assert member(db, user["id"]) is None  # the script writes org_members itself


def test_user_without_signup_fields_gets_no_org(db):
    user = sign_up(db, {})
    assert "org_id" not in user["app"]
    assert member(db, user["id"]) is None
