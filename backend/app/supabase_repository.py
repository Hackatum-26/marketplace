"""Postgres-backed Repository. Owned by B1.

Connects to Postgres directly (psycopg over the Supabase pooler) rather than
through Supabase's REST API: a reservation updates an offer, a requirement and
a match together and must not race, which needs one transaction with row
locks — something the REST layer can't express.

The connection role bypasses RLS, so every tenant query filters on the
caller's org_id explicitly, the same way MockRepository does. RLS still guards
direct browser access made with the publishable key.

Behaviour is pinned to MockRepository: tests/test_repository.py runs against
both when TEST_DATABASE_URL is set.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.contract_store import load_region
from app.matching.scoring import match_requirement
from app.normalise import convert_quantity
from app.repository import (
    OPEN_REQUIREMENT_STATUSES,
    RADIUS_SLACK,
    RESERVATION_STATUSES,
    _conflict,
    _not_found,
    _parse_uuid,
    apply_reservation,
    confirmed,
    id_conflict,
    new_offer,
    org_mismatch,
    parse_cursor,
    same_content,
)
from app.schemas import (
    BatchItemResult,
    ChangeEvent,
    ChangesPage,
    GeoPoint,
    ItemSpec,
    Match,
    MaterialRequirement,
    Money,
    Offer,
    Quantity,
)

# PostGIS lives in the `extensions` schema on Supabase.
_GEOG = (
    "case when {lat}::float8 is null then null else "
    "extensions.st_setsrid(extensions.st_makepoint({lon}::float8, {lat}::float8), 4326)"
    "::extensions.geography end"
)


def _lat_lon(column: str) -> str:
    geom = f"{column}::extensions.geometry"
    return f"extensions.st_y({geom}) as lat, extensions.st_x({geom}) as lon"


_OFFER_COLUMNS = f"""
    id, org_id, country_code, item_spec, quantity_value, quantity_unit::text as quantity_unit,
    quantity_reserved, price_amount_minor, price_currency, {_lat_lon("pickup_location")},
    available_from, available_until, status::text as status, created_at, updated_at
"""

_REQUIREMENT_COLUMNS = f"""
    id, org_id, country_code, project_id, item_spec, quantity_required, quantity_fulfilled,
    quantity_unit::text as quantity_unit, needed_by, priority, {_lat_lon("location")},
    max_price_minor, max_price_currency, status::text as status, created_at, updated_at
"""

_MATCH_COLUMNS = """
    id, requirement_id, offer_id, score, distance_m, reasons, quantity_matched,
    quantity_unit::text as quantity_unit, status::text as status, expires_at, created_at
"""


def _qty(value: Any, unit: str) -> Quantity | None:
    return None if value is None else Quantity(value=float(value), unit=unit)


def _point(row: dict) -> GeoPoint | None:
    return None if row["lat"] is None else GeoPoint(lat=row["lat"], lon=row["lon"])


def _offer(row: dict) -> Offer:
    unit = row["quantity_unit"]
    price = None
    if row["price_amount_minor"] is not None:
        price = Money(amount_minor=row["price_amount_minor"], currency=row["price_currency"])
    return Offer(
        id=row["id"],
        org_id=row["org_id"],
        country_code=row["country_code"],
        item_spec=ItemSpec.model_validate(row["item_spec"]),
        quantity_available=Quantity(value=float(row["quantity_value"]), unit=unit),
        quantity_reserved=_qty(row["quantity_reserved"], unit),
        price=price,
        pickup_location=_point(row),
        available_from=row["available_from"],
        available_until=row["available_until"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _requirement(row: dict) -> MaterialRequirement:
    unit = row["quantity_unit"]
    max_price = None
    if row["max_price_minor"] is not None:
        max_price = Money(amount_minor=row["max_price_minor"], currency=row["max_price_currency"])
    return MaterialRequirement(
        id=row["id"],
        org_id=row["org_id"],
        country_code=row["country_code"],
        project_id=row["project_id"],
        item_spec=ItemSpec.model_validate(row["item_spec"]),
        quantity_required=Quantity(value=float(row["quantity_required"]), unit=unit),
        quantity_fulfilled=_qty(row["quantity_fulfilled"], unit),
        needed_by=row["needed_by"],
        priority=row["priority"],
        location=_point(row),
        max_price=max_price,
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _match(row: dict, offer: Offer | None = None) -> Match:
    return Match(
        id=row["id"],
        requirement_id=row["requirement_id"],
        offer_id=row["offer_id"],
        offer=offer,
        score=row["score"],
        distance_m=row["distance_m"],
        reasons=row["reasons"],
        quantity_matched=Quantity(value=float(row["quantity_matched"]), unit=row["quantity_unit"]),
        status=row["status"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
    )


def _json(model) -> Jsonb:
    return Jsonb(model.model_dump(mode="json"))


class SupabaseRepository:
    def __init__(
        self,
        database_url: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not database_url:
            raise RuntimeError("DATA_BACKEND=supabase needs SUPABASE_DB_URL to be set")
        self._url = database_url
        self._clock = clock

    @contextmanager
    def _tx(self) -> Iterator[psycopg.Cursor]:
        # One connection per call, committed on success and rolled back on any
        # exception (including the 404/409 HTTPExceptions raised inside).
        # prepare_threshold=None because Supabase's transaction pooler can't
        # keep prepared statements across transactions.
        with psycopg.connect(
            self._url, prepare_threshold=None, row_factory=dict_row, connect_timeout=10
        ) as conn, conn.cursor() as cur:
            yield cur

    def _record(self, cur, entity: str, model, op: str, *, org_id: UUID | None) -> None:
        cur.execute(
            """insert into public.changes (org_id, entity, entity_id, op, payload, occurred_at)
               values (%s, %s, %s, %s, %s, %s)""",
            (org_id, entity, model.id, op, _json(model), self._clock()),
        )

    def _owned_requirement(
        self, cur, requirement_id, org_id: str, *, lock: bool = False
    ) -> MaterialRequirement:
        rid, oid = _parse_uuid(requirement_id), _parse_uuid(org_id)
        if rid is None or oid is None:
            raise _not_found("requirement")
        cur.execute(
            f"select {_REQUIREMENT_COLUMNS} from public.requirements "
            f"where id = %s and org_id = %s{' for update' if lock else ''}",
            (rid, oid),
        )
        row = cur.fetchone()
        if row is None:
            raise _not_found("requirement")
        return _requirement(row)

    # -- requirements -------------------------------------------------------

    def upsert_requirements(
        self, requirements: list[MaterialRequirement], *, org_id: str
    ) -> list[BatchItemResult]:
        now = self._clock()
        results = []
        with self._tx() as cur:
            for req in requirements:
                if str(req.org_id) != str(org_id):
                    results.append(org_mismatch(req))
                    continue

                cur.execute(
                    f"select {_REQUIREMENT_COLUMNS} from public.requirements "
                    "where id = %s for update",
                    (req.id,),
                )
                row = cur.fetchone()
                existing = _requirement(row) if row else None

                if existing is not None and str(existing.org_id) != str(org_id):
                    results.append(id_conflict(req))
                    continue
                if existing is not None and same_content(existing, req):
                    results.append(BatchItemResult(id=req.id, status="unchanged"))
                    continue

                created_at = existing.created_at if existing else now
                stored = req.model_copy(update={"created_at": created_at, "updated_at": now})
                self._write_requirement(cur, stored)
                op = "update" if existing else "create"
                self._record(cur, "requirement", stored, op, org_id=stored.org_id)
                results.append(
                    BatchItemResult(id=req.id, status="updated" if existing else "created")
                )
        return results

    def _write_requirement(self, cur, req: MaterialRequirement) -> None:
        unit = req.quantity_required.unit
        fulfilled = (
            convert_quantity(req.quantity_fulfilled, unit).value
            if req.quantity_fulfilled
            else None
        )
        spec = req.item_spec
        loc = req.location
        cur.execute(
            f"""
            insert into public.requirements (
              id, org_id, country_code, project_id, taxonomy_version, category, attributes,
              condition, description, item_spec, quantity_required, quantity_fulfilled,
              quantity_unit, needed_by, priority, location, max_price_minor, max_price_currency,
              status, created_at, updated_at
            ) values (
              %(id)s, %(org_id)s, %(country_code)s, %(project_id)s, %(taxonomy_version)s,
              %(category)s, %(attributes)s, %(condition)s::public.item_condition,
              %(description)s, %(item_spec)s, %(quantity_required)s, %(quantity_fulfilled)s,
              %(unit)s::public.unit_si, %(needed_by)s, %(priority)s,
              {_GEOG.format(lat="%(lat)s", lon="%(lon)s")},
              %(max_price_minor)s, %(max_price_currency)s,
              %(status)s::public.requirement_status, %(created_at)s, %(updated_at)s
            )
            on conflict (id) do update set
              country_code = excluded.country_code, project_id = excluded.project_id,
              taxonomy_version = excluded.taxonomy_version, category = excluded.category,
              attributes = excluded.attributes, condition = excluded.condition,
              description = excluded.description, item_spec = excluded.item_spec,
              quantity_required = excluded.quantity_required,
              quantity_fulfilled = excluded.quantity_fulfilled,
              quantity_unit = excluded.quantity_unit, needed_by = excluded.needed_by,
              priority = excluded.priority, location = excluded.location,
              max_price_minor = excluded.max_price_minor,
              max_price_currency = excluded.max_price_currency, status = excluded.status,
              updated_at = excluded.updated_at
            """,
            {
                "id": req.id,
                "org_id": req.org_id,
                "country_code": req.country_code,
                "project_id": req.project_id,
                "taxonomy_version": spec.taxonomy_version,
                "category": spec.category,
                "attributes": Jsonb(spec.attributes),
                "condition": spec.condition.value,
                "description": spec.description,
                "item_spec": _json(spec),
                "quantity_required": req.quantity_required.value,
                "quantity_fulfilled": fulfilled,
                "unit": unit.value,
                "needed_by": req.needed_by,
                "priority": req.priority,
                "lat": loc.lat if loc else None,
                "lon": loc.lon if loc else None,
                "max_price_minor": req.max_price.amount_minor if req.max_price else None,
                "max_price_currency": req.max_price.currency if req.max_price else None,
                "status": req.status.value,
                "created_at": req.created_at,
                "updated_at": req.updated_at,
            },
        )

    def list_requirements(self, *, org_id: str) -> list[MaterialRequirement]:
        oid = _parse_uuid(org_id)
        if oid is None:
            return []
        with self._tx() as cur:
            cur.execute(
                f"select {_REQUIREMENT_COLUMNS} from public.requirements "
                "where org_id = %s order by created_at, id",
                (oid,),
            )
            return [_requirement(r) for r in cur.fetchall()]

    # -- offers -------------------------------------------------------------

    def list_offers(self, *, country_code: str, category: str | None = None) -> list[Offer]:
        with self._tx() as cur:
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers "
                "where country_code = %s and (%s::text is null or category = %s) order by id",
                (country_code.upper(), category, category),
            )
            return [_offer(r) for r in cur.fetchall()]

    def candidate_offers(self, requirement: MaterialRequirement, *, radius_m: int) -> list[Offer]:
        with self._tx() as cur:
            return self._candidate_offers(cur, requirement, radius_m)

    def _candidate_offers(self, cur, req: MaterialRequirement, radius_m: int) -> list[Offer]:
        # Uses offers_lookup_idx (country, category, status) and the GiST
        # index on pickup_location. Sphere distance, like the matcher's
        # haversine; RADIUS_SLACK covers the rounding between the two.
        loc = req.location
        cur.execute(
            f"""
            select {_OFFER_COLUMNS} from public.offers
            where country_code = %(country)s and category = %(category)s
              and status = 'active'
              and (available_until is null or available_until > %(now)s)
              and quantity_value > coalesce(quantity_reserved, 0)  -- null = nothing reserved
              and (
                %(lat)s::float8 is null
                or extensions.st_dwithin(
                  pickup_location, {_GEOG.format(lat="%(lat)s", lon="%(lon)s")},
                  %(radius)s, false
                )
              )
            order by id
            """,
            {
                "country": req.country_code.upper(),
                "category": req.item_spec.category,
                "now": self._clock(),
                "lat": loc.lat if loc else None,
                "lon": loc.lon if loc else None,
                "radius": radius_m * RADIUS_SLACK,
            },
        )
        return [_offer(r) for r in cur.fetchall()]

    # -- matches ------------------------------------------------------------

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]:
        with self._tx() as cur:
            req = self._owned_requirement(cur, requirement_id, org_id)
            region = load_region(req.country_code)
            proposals = match_requirement(
                req,
                self._candidate_offers(cur, req, region.match_radius_m),
                region,
                limit,
                now=self._clock(),
            )
            for m in proposals:
                if m.quantity_matched.value <= 0:
                    continue
                cur.execute(
                    """
                    insert into public.matches (
                      id, requirement_id, offer_id, requirement_org, offer_org, country_code,
                      score, distance_m, reasons, quantity_matched, quantity_unit, status,
                      expires_at, created_at, updated_at
                    ) values (
                      %(id)s, %(requirement_id)s, %(offer_id)s, %(requirement_org)s,
                      %(offer_org)s, %(country_code)s, %(score)s, %(distance_m)s, %(reasons)s,
                      %(quantity)s, %(unit)s::public.unit_si, 'proposed', %(expires_at)s,
                      %(now)s, %(now)s
                    )
                    on conflict (id) do update set
                      score = excluded.score, distance_m = excluded.distance_m,
                      reasons = excluded.reasons, quantity_matched = excluded.quantity_matched,
                      quantity_unit = excluded.quantity_unit, expires_at = excluded.expires_at,
                      updated_at = excluded.updated_at
                    -- never downgrade a reservation back to a proposal
                    where public.matches.status = 'proposed'
                    returning (xmax = 0) as inserted
                    """,
                    {
                        "id": m.id,
                        "requirement_id": req.id,
                        "offer_id": m.offer_id,
                        "requirement_org": req.org_id,
                        "offer_org": m.offer.org_id,
                        "country_code": req.country_code,
                        "score": m.score,
                        "distance_m": m.distance_m,
                        "reasons": Jsonb([r.model_dump(mode="json") for r in m.reasons]),
                        "quantity": m.quantity_matched.value,
                        "unit": m.quantity_matched.unit.value,
                        "expires_at": m.expires_at,
                        "now": m.created_at,
                    },
                )
                row = cur.fetchone()
                if row and row["inserted"]:
                    self._record(cur, "match", m, "create", org_id=req.org_id)
            return proposals

    def reserve_match(self, match_id: str, quantity: Quantity, *, org_id: str) -> Match:
        mid = _parse_uuid(match_id)
        if mid is None:
            raise _not_found("match")
        with self._tx() as cur:
            # Lock order match -> requirement -> offer, the same in every
            # transaction, so concurrent reservations queue instead of
            # deadlocking, and the second one sees the first one's quantities.
            cur.execute(
                f"select {_MATCH_COLUMNS} from public.matches where id = %s for update", (mid,)
            )
            row = cur.fetchone()
            if row is None:
                raise _not_found("match")
            match = _match(row)
            req = self._owned_requirement(cur, match.requirement_id, org_id, lock=True)
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers where id = %s for update",
                (match.offer_id,),
            )
            offer = _offer(cur.fetchone())

            offer, req, match = apply_reservation(match, req, offer, quantity, self._clock())

            cur.execute(
                """update public.offers
                   set quantity_reserved = %s, status = %s::public.offer_status, updated_at = %s
                   where id = %s""",
                (offer.quantity_reserved.value, offer.status.value, offer.updated_at, offer.id),
            )
            cur.execute(
                """update public.requirements
                   set quantity_fulfilled = %s, status = %s::public.requirement_status,
                       updated_at = %s
                   where id = %s""",
                (req.quantity_fulfilled.value, req.status.value, req.updated_at, req.id),
            )
            cur.execute(
                """update public.matches
                   set status = 'reserved', quantity_matched = %s,
                       quantity_unit = %s::public.unit_si, updated_at = %s
                   where id = %s""",
                (
                    match.quantity_matched.value,
                    match.quantity_matched.unit.value,
                    req.updated_at,
                    match.id,
                ),
            )
            self._record(cur, "offer", offer, "update", org_id=None)
            self._record(cur, "requirement", req, "update", org_id=req.org_id)
            self._record(cur, "match", match, "update", org_id=req.org_id)
            return match

    # -- dealer side --------------------------------------------------------

    # -- matcher v2 / reverse matching (B2) ---------------------------------

    def get_requirement(self, requirement_id: str, *, org_id: str) -> MaterialRequirement:
        with self._tx() as cur:
            return self._owned_requirement(cur, requirement_id, org_id)

    def get_org_offer(self, offer_id: str, *, org_id: str) -> Offer:
        fid, oid = _parse_uuid(offer_id), _parse_uuid(org_id)
        if fid is None or oid is None:
            raise _not_found("offer")
        with self._tx() as cur:
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers where id = %s and org_id = %s",
                (fid, oid),
            )
            row = cur.fetchone()
        if row is None:
            raise _not_found("offer")
        return _offer(row)

    def open_requirements(
        self,
        *,
        country_code: str,
        category: str | None = None,
        near: GeoPoint | None = None,
        radius_m: int | None = None,
    ) -> list[MaterialRequirement]:
        within = near is not None and radius_m is not None
        with self._tx() as cur:
            cur.execute(
                f"""
                select {_REQUIREMENT_COLUMNS} from public.requirements
                -- status is the requirement_status enum: compare as text, as
                -- list_requirement_reservations does (enum = text[] errors).
                where country_code = %(country)s and status::text = any(%(statuses)s)
                  and (%(category)s::text is null or category = %(category)s)
                  and (
                    %(lat)s::float8 is null or location is null
                    or extensions.st_dwithin(
                      location, {_GEOG.format(lat="%(lat)s", lon="%(lon)s")}, %(radius)s, false
                    )
                  )
                order by created_at, id
                """,
                {
                    "country": country_code.upper(),
                    "statuses": [s.value for s in OPEN_REQUIREMENT_STATUSES],
                    "category": category,
                    "lat": near.lat if within else None,
                    "lon": near.lon if within else None,
                    "radius": radius_m * RADIUS_SLACK if within else None,
                },
            )
            return [_requirement(r) for r in cur.fetchall()]

    def reserved_pairs(self, *, country_code: str) -> set[tuple[UUID, UUID]]:
        with self._tx() as cur:
            cur.execute(
                "select requirement_id, offer_id from public.matches "
                "where country_code = %s and status::text = any(%s)",
                (country_code.upper(), [s.value for s in RESERVATION_STATUSES]),
            )
            return {(r["requirement_id"], r["offer_id"]) for r in cur.fetchall()}

    def list_org_offers(self, *, org_id: str) -> list[Offer]:
        oid = _parse_uuid(org_id)
        if oid is None:
            return []
        with self._tx() as cur:
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers "
                "where org_id = %s order by created_at desc, id",
                (oid,),
            )
            return [_offer(r) for r in cur.fetchall()]

    def create_offer(self, offer: Offer, *, org_id: str) -> Offer:
        stored = new_offer(offer, org_id, self._clock())
        spec = stored.item_spec
        loc = stored.pickup_location
        with self._tx() as cur:
            cur.execute(
                f"""
                insert into public.offers (
                  id, org_id, country_code, taxonomy_version, category, attributes, condition,
                  description, photo_urls, spec_source, spec_confidence, item_spec,
                  quantity_value, quantity_unit, quantity_reserved, price_amount_minor,
                  price_currency, pickup_location, available_from, available_until, status,
                  created_at, updated_at
                ) values (
                  %(id)s, %(org_id)s, %(country_code)s, %(taxonomy_version)s, %(category)s,
                  %(attributes)s, %(condition)s::public.item_condition, %(description)s,
                  %(photo_urls)s, %(source)s::public.spec_source, %(confidence)s,
                  %(item_spec)s, %(quantity)s, %(unit)s::public.unit_si, null,
                  %(price_minor)s, %(price_currency)s,
                  {_GEOG.format(lat="%(lat)s", lon="%(lon)s")},
                  %(available_from)s, %(available_until)s, 'active', %(now)s, %(now)s
                )
                on conflict (id) do nothing
                returning id
                """,
                {
                    "id": stored.id,
                    "org_id": stored.org_id,
                    "country_code": stored.country_code,
                    "taxonomy_version": spec.taxonomy_version,
                    "category": spec.category,
                    "attributes": Jsonb(spec.attributes),
                    "condition": spec.condition.value,
                    "description": spec.description,
                    "photo_urls": spec.photo_urls,
                    "source": spec.source.value,
                    "confidence": spec.confidence,
                    "item_spec": _json(spec),
                    "quantity": stored.quantity_available.value,
                    "unit": stored.quantity_available.unit.value,
                    "price_minor": stored.price.amount_minor if stored.price else None,
                    "price_currency": stored.price.currency if stored.price else None,
                    "lat": loc.lat,
                    "lon": loc.lon,
                    "available_from": stored.available_from,
                    "available_until": stored.available_until,
                    "now": stored.created_at,
                },
            )
            if cur.fetchone() is None:
                raise _conflict("offer id already exists")
            self._record(cur, "offer", stored, "create", org_id=None)
        return stored

    def list_requirement_reservations(self, requirement_id: str, *, org_id: str) -> list[Match]:
        """What has been reserved for one of the caller's requirements, and from
        whom: reserved and confirmed matches, offer embedded."""
        with self._tx() as cur:
            req = self._owned_requirement(cur, requirement_id, org_id)
            cur.execute(
                f"select {_MATCH_COLUMNS} from public.matches "
                "where requirement_id = %s and status::text = any(%s) order by id",
                (req.id, [s.value for s in RESERVATION_STATUSES]),
            )
            rows = cur.fetchall()
            if not rows:
                return []
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers where id = any(%s)",
                ([r["offer_id"] for r in rows],),
            )
            offers = {o.id: o for o in map(_offer, cur.fetchall())}
        return [_match(r, offers[r["offer_id"]]) for r in rows]

    def list_reservations(self, *, org_id: str) -> list[Match]:
        """Matches against the caller's offers that a charity has reserved."""
        oid = _parse_uuid(org_id)
        if oid is None:
            return []
        with self._tx() as cur:
            cur.execute(
                f"select {_MATCH_COLUMNS} from public.matches "
                "where offer_org = %s and status::text = any(%s) "
                "order by updated_at desc, id",
                (oid, [s.value for s in RESERVATION_STATUSES]),
            )
            rows = cur.fetchall()
            if not rows:
                return []
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers where id = any(%s)",
                ([r["offer_id"] for r in rows],),
            )
            offers = {o.id: o for o in map(_offer, cur.fetchall())}
        return [_match(r, offers[r["offer_id"]]) for r in rows]

    def confirm_match(self, match_id: str, *, org_id: str) -> Match:
        mid, oid = _parse_uuid(match_id), _parse_uuid(org_id)
        if mid is None or oid is None:
            raise _not_found("match")
        with self._tx() as cur:
            # Only the offering dealer may confirm; to anyone else the match
            # doesn't exist, so its existence doesn't leak.
            cur.execute(
                f"select {_MATCH_COLUMNS}, requirement_org from public.matches "
                "where id = %s and offer_org = %s for update",
                (mid, oid),
            )
            row = cur.fetchone()
            if row is None:
                raise _not_found("match")
            cur.execute(
                f"select {_OFFER_COLUMNS} from public.offers where id = %s", (row["offer_id"],)
            )
            match = confirmed(_match(row, _offer(cur.fetchone())))
            cur.execute(
                "update public.matches set status = 'confirmed', updated_at = %s where id = %s",
                (self._clock(), match.id),
            )
            self._record(cur, "match", match, "update", org_id=row["requirement_org"])
        return match

    # -- sync ---------------------------------------------------------------

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage:
        """Same visibility as MockRepository: offer events are public, the rest
        are scoped to the org they belong to."""
        after = parse_cursor(since)
        limit = max(1, min(limit, 500))
        with self._tx() as cur:
            cur.execute(
                """select id, entity, entity_id, op, payload, occurred_at
                   from public.changes
                   where id > %s and (org_id is null or org_id = %s)
                   order by id
                   limit %s""",
                (after, _parse_uuid(org_id), limit + 1),
            )
            rows = cur.fetchall()
        page = [
            ChangeEvent(
                cursor=str(r["id"]),
                entity=r["entity"],
                entity_id=r["entity_id"],
                op=r["op"],
                occurred_at=r["occurred_at"],
                payload=r["payload"],
            )
            for r in rows[:limit]
        ]
        next_cursor = page[-1].cursor if page else str(after)
        return ChangesPage(changes=page, next_cursor=next_cursor, has_more=len(rows) > limit)
