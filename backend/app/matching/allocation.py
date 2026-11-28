"""Matcher v2 — fair allocation and combined plans — B2 (decision D15).

v1 ranks offers for one requirement on its own, so two charities can both be
shown the same 250 kg and the second one gets a 409 at reservation. v2 looks
at every open requirement in the country together and splits what is
available.

Algorithm — priority-weighted max-min fairness ("water filling"):

  1. Eligible pairs come from the v1 matcher (same hard constraints, scores,
     road distances), so v2 never proposes anything v1 would reject.
  2. Repeat while some requirement still needs something it can get:
     a. take the requirement with the lowest coverage / weight
        (weight = 1 + priority; ties: earliest needed_by, then id)
     b. pick its offer: among offers within SCORE_SLACK of its best score,
        the one the fewest other requirements compete for, then best score.
        This keeps a requirement with alternatives off another's only option.
     c. grant min(still needed, still available, fair share), where the fair
        share is the offer's remainder split by weight among the requirements
        competing for it; at least MIN_GRANT_SHARE (2 %) of the need and one
        whole piece, which bounds the work to ~50 grants per requirement.
     The "least covered" choice is a heap; who competes for each offer is
     tracked incrementally. 100 requirements × 100 offers take ~1.5 s, most
     of it the v1 scoring of every pair.
  3. The grants for one requirement, best score first, are its plan: one or
     more offers that together cover as much of the need as fairness allows.

With a single requirement this is plain lot combining: best offer first,
then the next, until the need is covered.
"""

import heapq
import math
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from app.matching.routing import DistanceProvider
from app.matching.scoring import (
    _CLOSED_REQUIREMENT,
    _DEFAULT,
    _now,
    _utc,
    build_match,
    get_router,
    offer_remaining,
    passes_hard_constraints,
    rank_offers,
    requirement_outstanding,
)
from app.schemas import (
    Match,
    MatchReason,
    MaterialRequirement,
    Offer,
    Quantity,
    RegionConfig,
    Unit,
)

# Offers whose score is within this of the best count as "about as good".
SCORE_SLACK = 0.1

# Below this a remainder counts as zero (float noise after splitting).
EPS = 1e-6

# Smallest grant, as a share of a requirement's need: bounds the loop to about
# 1 / MIN_GRANT_SHARE grants per requirement. 2% is finer than anyone sees.
MIN_GRANT_SHARE = 0.02

MAX_STEPS = 200_000  # safety net only; the bound above is what limits work


@dataclass
class Grant:
    offer: Offer
    quantity: float
    score: float
    reasons: list[MatchReason]
    routes: dict | None
    competitors: int = 1  # requirements that wanted this offer


@dataclass
class Plan:
    requirement: MaterialRequirement
    grants: list[Grant] = field(default_factory=list)

    @property
    def unit(self) -> Unit:
        return self.requirement.quantity_required.unit

    @property
    def covered(self) -> float:
        return sum(g.quantity for g in self.grants)

    @property
    def outstanding(self) -> float:
        return max(0.0, requirement_outstanding(self.requirement) - self.covered)

    @property
    def complete(self) -> bool:
        return self.outstanding <= EPS


def _whole(unit: Unit) -> bool:
    return unit == Unit.PCS


def _round_grant(value: float, unit: Unit) -> float:
    return float(math.floor(value + EPS)) if _whole(unit) else round(value, 3)


def allocate(
    requirements: list[MaterialRequirement],
    offers: list[Offer],
    regions: dict[str, RegionConfig],
    *,
    now: datetime | None = None,
    router: DistanceProvider | None = _DEFAULT,  # type: ignore[assignment]
    exclude: Collection[tuple[UUID, UUID]] = (),
) -> dict[UUID, Plan]:
    """Fair plans for every open requirement, keyed by requirement id.

    `exclude` holds (requirement id, offer id) pairs that are already
    reserved. A match id is per pair and a reservation is one-shot, so
    planning such a pair again would propose something that 409s on reserve,
    and would let it claim a share of the offer it can never take.
    """
    exclude = set(exclude)
    now = _now(now)
    if router is _DEFAULT:
        router = get_router()

    open_reqs = [
        r
        for r in requirements
        if r.status not in _CLOSED_REQUIREMENT
        and requirement_outstanding(r) > EPS
        and r.country_code in regions
    ]

    # 1. Eligible pairs, scored by the v1 matcher (road distances included).
    eligible: dict[UUID, list[Grant]] = {}
    for req in open_reqs:
        region = regions[req.country_code]
        candidates = [
            o
            for o in offers
            if (req.id, o.id) not in exclude and passes_hard_constraints(req, o, region, now=now)
        ]
        routes: dict = {}
        if router is not None and req.location is not None and candidates:
            found = router.routes(req.location, [o.pickup_location for o in candidates])
            routes = {o.id: r for o, r in zip(candidates, found, strict=True) if r is not None}
        ranked = rank_offers(req, candidates, region, len(candidates), now=now, routes=routes)
        eligible[req.id] = [Grant(o, 0.0, s, reasons, routes) for o, s, reasons in ranked]

    wanted_by: dict[UUID, set[UUID]] = defaultdict(set)
    for rid, grants in eligible.items():
        for g in grants:
            wanted_by[g.offer.id].add(rid)

    by_id = {r.id: r for r in open_reqs}
    need = {r.id: requirement_outstanding(r) for r in open_reqs}
    total = dict(need)
    weight = {r.id: 1.0 + r.priority for r in open_reqs}
    # Remaining per offer, in the unit of the requirement asking (same
    # category → same taxonomy unit, so one number per offer is enough).
    avail: dict[UUID, float] = {}
    for rid, grants in eligible.items():
        unit = by_id[rid].quantity_required.unit
        for g in grants:
            avail.setdefault(g.offer.id, offer_remaining(g.offer, unit) or 0.0)

    plans = {r.id: Plan(r) for r in open_reqs}
    granted: dict[tuple[UUID, UUID], Grant] = {}
    far_future = datetime.max.replace(tzinfo=UTC).timestamp()

    def options(rid: UUID) -> list[Grant]:
        return [g for g in eligible.get(rid, []) if avail[g.offer.id] > EPS]

    # Requirements still in need that want each offer, and their total weight.
    # Kept incrementally: they only change when a requirement is fully
    # covered, so recounting on every step (the slow part) is avoided.
    rivals_n = {oid: len(rids) for oid, rids in wanted_by.items()}
    rivals_w = {oid: sum(weight[r] for r in rids) for oid, rids in wanted_by.items()}

    def covered_fully(rid: UUID) -> None:
        for g in eligible.get(rid, []):
            rivals_n[g.offer.id] -= 1
            rivals_w[g.offer.id] -= weight[rid]

    def priority_key(rid: UUID) -> tuple:
        needed_by = _utc(by_id[rid].needed_by)
        return (
            (1 - need[rid] / total[rid]) / weight[rid],
            needed_by.timestamp() if needed_by else far_future,
            str(rid),
        )

    # a. least covered relative to its weight, via a heap: only the
    # requirement that just received a grant changes its key, so it alone is
    # pushed again. One that has no options left is dropped for good
    # (supply only ever shrinks).
    heap = [(priority_key(rid), rid) for rid in need]
    heapq.heapify(heap)
    for _ in range(MAX_STEPS):
        if not heap:
            break
        key_now, rid = heapq.heappop(heap)
        if need[rid] <= EPS or key_now != priority_key(rid):
            continue  # done, or a stale entry
        opts = options(rid)
        if not opts:
            continue
        # b. its offer: about-as-good options, least contested first
        best = max(g.score for g in opts)
        close = [g for g in opts if g.score >= best - SCORE_SLACK]
        pick = min(close, key=lambda g: (rivals_n[g.offer.id], -g.score, str(g.offer.id)))
        oid = pick.offer.id
        # c. fair share of that offer
        share = avail[oid] * weight[rid] / rivals_w[oid]
        unit = by_id[rid].quantity_required.unit
        # At least MIN_GRANT_SHARE of the need (and a whole piece), so the
        # number of steps stays bounded; finer splits change nothing visible.
        floor = max(1.0, MIN_GRANT_SHARE * total[rid])
        grant = min(need[rid], avail[oid], max(share, floor))
        grant = _round_grant(grant, unit)
        if grant <= EPS:  # cannot split further (e.g. last brick): give it whole
            grant = min(need[rid], avail[oid])
        need[rid] -= grant
        avail[oid] -= grant
        key = (rid, oid)
        if key in granted:
            granted[key].quantity += grant
        else:
            granted[key] = Grant(pick.offer, grant, pick.score, pick.reasons, pick.routes)
            plans[rid].grants.append(granted[key])
        granted[key].competitors = len(wanted_by[oid])
        if need[rid] > EPS:
            heapq.heappush(heap, (priority_key(rid), rid))
        else:
            covered_fully(rid)

    for plan in plans.values():
        for g in plan.grants:  # drop float noise from repeated splitting
            g.quantity = (
                _round_grant(g.quantity, plan.unit) if not _whole(plan.unit) else g.quantity
            )
        plan.grants = [g for g in plan.grants if g.quantity > EPS]
        plan.grants.sort(key=lambda g: (-g.score, str(g.offer.id)))
    return plans


def plan_matches(plan: Plan, *, now: datetime | None = None) -> list[Match]:
    """A plan as contract Match objects: quantity_matched is the planned
    share (≤ what v1 would offer), and each carries a `planned_share` reason."""
    out = []
    for g in plan.grants:
        match = build_match(
            plan.requirement, g.offer, g.score, list(g.reasons), now=now, routes=g.routes
        )
        share = MatchReason(
            code="planned_share",
            params={
                "quantity": round(g.quantity, 3),
                "unit": plan.unit.value,
                "shared_with": g.competitors - 1,
            },
            weight=0.0,
        )
        out.append(
            match.model_copy(
                update={
                    "quantity_matched": Quantity(value=g.quantity, unit=plan.unit),
                    "reasons": [*match.reasons, share],
                }
            )
        )
    return out
