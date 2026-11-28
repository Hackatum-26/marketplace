"""Create or update one sign-in per demo org in a Supabase project.

Each account gets org_id / role / country_code / org_name in app_metadata,
which only this admin path can write (users can edit user_metadata, never
app_metadata), and an org_members row so row-level security knows it too.
Idempotent: rerunning updates passwords and claims instead of duplicating.

Run from backend/ with these set (the secret key bypasses RLS — keep it in
your shell or backend/.env, never in the repo or in Vercel):

    SUPABASE_URL=https://<ref>.supabase.co
    SUPABASE_SECRET_KEY=sb_secret_...
    SUPABASE_DB_URL=postgresql://...      # for org_members; optional
    DEMO_PASSWORD=...                     # shared by all demo accounts

    .venv/Scripts/python scripts/create_demo_users.py
"""

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402
from supabase import create_client  # noqa: E402

from app.auth import MOCK_PRINCIPAL  # noqa: E402
from app.contract_store import load_fixture  # noqa: E402

# example.org is reserved for documentation (RFC 2606): no real inbox can
# receive these. Accounts are created pre-confirmed, so no mail is ever sent.
DOMAIN = os.environ.get("DEMO_EMAIL_DOMAIN", "example.org")


def accounts() -> list[dict]:
    """The demo charity plus one dealer per fixture org, named as in seed.sql."""
    out = [
        {
            "email": f"doel-charity@{DOMAIN}",
            "org_id": MOCK_PRINCIPAL.org_id,
            "role": "charity",
            "country_code": MOCK_PRINCIPAL.country_code,
            "org_name": "Demo charity",
        }
    ]
    dealers: dict[str, str] = {}
    for offer in load_fixture("offers"):
        dealers.setdefault(offer["org_id"], offer["country_code"])
    for n, (org_id, country) in enumerate(sorted(dealers.items()), start=1):
        out.append(
            {
                "email": f"doel-dealer{n}@{DOMAIN}",
                "org_id": org_id,
                "role": "dealer",
                "country_code": country,
                "org_name": f"Demo dealer {n} ({country})",
            }
        )
    return out


def require(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"{name} is not set")
    return value


def main() -> None:
    load_dotenv(BACKEND / ".env")  # values already in the shell take precedence
    url, secret = require("SUPABASE_URL"), require("SUPABASE_SECRET_KEY")
    password = require("DEMO_PASSWORD")
    if len(password) < 8:
        sys.exit("DEMO_PASSWORD must be at least 8 characters")

    admin = create_client(url, secret).auth.admin
    existing = {u.email: u.id for u in admin.list_users(per_page=1000)}

    rows = []
    for acct in accounts():
        claims = {k: acct[k] for k in ("org_id", "role", "country_code", "org_name")}
        attrs = {"password": password, "email_confirm": True, "app_metadata": claims}
        if acct["email"] in existing:
            user_id = existing[acct["email"]]
            admin.update_user_by_id(user_id, attrs)
            action = "updated"
        else:
            user_id = admin.create_user({"email": acct["email"], **attrs}).user.id
            action = "created"
        rows.append((str(user_id), acct["org_id"], acct["role"]))
        print(f"{action:8} {acct['email']:28} {acct['role']:8} {acct['org_name']}")

    db_url = os.environ.get("SUPABASE_DB_URL", "")
    if not db_url:
        print("SUPABASE_DB_URL not set: skipped org_members (RLS for browser reads needs it)")
        return

    import psycopg

    with psycopg.connect(db_url, prepare_threshold=None) as conn, conn.cursor() as cur:
        for user_id, org_id, role in rows:
            cur.execute(
                """insert into public.org_members (user_id, org_id, role)
                   values (%s, %s, %s::public.org_role)
                   on conflict (user_id) do update set org_id = excluded.org_id,
                                                       role = excluded.role""",
                (user_id, org_id, role),
            )
    print(f"org_members: {len(rows)} rows upserted")


if __name__ == "__main__":
    main()
