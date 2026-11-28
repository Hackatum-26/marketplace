"""Smoke test of a deployed API: the demo loop, end to end, as the anonymous
demo charity.

    health → config → changes cursor → requirement → matches → reserve
    → the requirement's reservations → changes since the cursor

Each run writes a fresh 250 kg cement requirement in Colaba (Mumbai) and
reserves its top match, so it uses up real demo stock. Run it against
production deliberately, not in a loop.

    .venv/Scripts/python scripts/smoke.py https://<app>.vercel.app
    BASE_URL=http://127.0.0.1:8010 .venv/Scripts/python scripts/smoke.py
    .venv/Scripts/python scripts/smoke.py http://127.0.0.1:8000 --expect-backend mock

Prints one line per step and exits 1 on the first failure, or 3 when the
deployment sits behind Vercel Authentication.
"""

import argparse
import os
import sys
import time
from uuid import uuid4

import httpx

COLABA = {"lat": 18.9067, "lon": 72.8147}
KG = 250


class Failed(Exception):
    pass


class VercelProtected(Exception):
    pass


def _check(cond: bool, message: str) -> None:
    if not cond:
        raise Failed(message)


class Smoke:
    def __init__(self, base_url: str, timeout: float) -> None:
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def call(self, method: str, path: str, **kw) -> tuple[httpx.Response, float]:
        start = time.perf_counter()
        res = self.http.request(method, path, **kw)
        ms = (time.perf_counter() - start) * 1000
        if res.status_code in (301, 302, 303, 307, 308, 401) and (
            "Vercel Authentication" in res.text
            or "vercel.com/sso" in res.headers.get("location", "")
        ):
            raise VercelProtected
        return res, ms

    def step(self, name: str, method: str, path: str, *, expect: int = 200, **kw) -> dict:
        try:
            res, ms = self.call(method, path, **kw)
        except httpx.HTTPError as e:
            print(f"FAIL  {name:<14} {method} {path}: {type(e).__name__}: {e}")
            raise Failed(str(e)) from None
        ok = res.status_code == expect
        mark = "ok" if ok else "FAIL"
        print(f"{mark:<5} {name:<14} {res.status_code} {ms:7.0f} ms  {method} {path}")
        if not ok:
            raise Failed(f"expected {expect}, got {res.status_code}: {res.text[:300]}")
        return res.json()


def latest_cursor(s: Smoke) -> str:
    """Page through the change log to its end; that cursor marks "before"."""
    cursor, pages = None, 0
    while True:
        params = {"limit": 500} | ({"since": cursor} if cursor else {})
        page = s.step("changes", "GET", "/v1/changes", params=params)
        cursor, pages = page["next_cursor"], pages + 1
        if not page["has_more"]:
            return cursor
        _check(pages < 100, "change log did not end after 100 pages")


def run(s: Smoke, expect_backend: str | None) -> None:
    health = s.step("health", "GET", "/v1/health")
    if expect_backend:
        _check(
            health.get("data_backend") == expect_backend,
            f"data_backend is {health.get('data_backend')!r}, expected {expect_backend!r}",
        )
    _check(health.get("mock_mode") is True, "mock_mode is off: anonymous calls will be 401")

    config = s.step("config", "GET", "/v1/config")
    _check(bool(config), "empty config")

    cursor = latest_cursor(s)

    rid = str(uuid4())
    requirement = {
        "id": rid,
        "org_id": s.step("me", "GET", "/v1/me")["org_id"],
        "country_code": "IN",
        "item_spec": {
            "id": str(uuid4()),
            "taxonomy_version": "1.0.0",
            "category": "cement.opc",
            "attributes": {"grade": "53"},
            "quantity": {"value": KG, "unit": "kg"},
            "country_code": "IN",
            "description": "smoke test",
        },
        "quantity_required": {"value": KG, "unit": "kg"},
        "location": COLABA,
    }
    batch = s.step(
        "requirement", "POST", "/v1/requirements:batch", json={"requirements": [requirement]}
    )
    [result] = batch["results"]
    _check(result["status"] == "created", f"requirement was {result['status']}: {result}")

    matches = s.step("matches", "GET", f"/v1/requirements/{rid}/matches")["matches"]
    _check(len(matches) >= 1, "no matches for 250 kg cement in Colaba (demo stock used up?)")
    top = matches[0]
    _check(bool(top["reasons"]), "top match has no reasons")

    reserved = s.step(
        "reserve",
        "POST",
        f"/v1/matches/{top['id']}/reserve",
        json={"quantity": top["quantity_matched"]},
    )
    _check(reserved["status"] == "reserved", f"match is {reserved['status']}")

    held = s.step("reservations", "GET", f"/v1/requirements/{rid}/reservations")["matches"]
    _check(top["id"] in {m["id"] for m in held}, "reserved match missing from reservations")

    events = s.step("changes since", "GET", "/v1/changes", params={"since": cursor, "limit": 500})
    seen = {(c["entity"], c["entity_id"]) for c in events["changes"]}
    _check(("requirement", rid) in seen, "no requirement event since the cursor")
    _check(("match", top["id"]) in seen, "no match event since the cursor")

    print(
        f"\npassed: reserved {top['quantity_matched']['value']:g} "
        f"{top['quantity_matched']['unit']} from offer {top['offer_id']} "
        f"(score {top['score']}) for requirement {rid}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("base_url", nargs="?", default=os.environ.get("BASE_URL"))
    parser.add_argument(
        "--expect-backend",
        default="supabase",
        help="data_backend /v1/health must report (default supabase; '' to skip)",
    )
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()
    if not args.base_url:
        parser.error("give BASE_URL as an argument or environment variable")

    print(f"smoke test against {args.base_url}\n")
    try:
        run(Smoke(args.base_url, args.timeout), args.expect_backend or None)
    except VercelProtected:
        print(
            "\nBLOCKED: this deployment is behind Vercel Authentication, so every request "
            "redirects to a Vercel login page.\nTurn it off in Vercel > Settings > "
            "Deployment Protection, then run this again."
        )
        return 3
    except Failed as e:
        print(f"\nFAILED: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
