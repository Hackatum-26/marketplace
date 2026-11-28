"""Delivery cost and drive-time limits for the matcher — B2 (decision D13).

Per-country config in contract/delivery/{CC}.json (fuel price, vehicle ladder,
max drive time, detour factor) and the weight of one unit per category in
contract/delivery/kg_per_unit.json. Separate files, not new RegionConfig
fields, so the frozen contract is unchanged. Money is integer minor units.

Estimate for one pickup:

    load_kg   = matched quantity × kg_per_unit
    vehicle   = smallest that carries the load; above the largest, the largest
                with ceil(load / capacity) trips
    km        = road km (or straight line × detour factor), × 2 for the return
    per trip  = base fee + km × (litres/km × fuel price + other cost/km)
    total     = per trip × trips

Static numbers for the demo; a live fuel source only has to replace
`fuel.price_minor_per_litre`.
"""

import json
import math
from dataclasses import dataclass
from functools import lru_cache

from app.config import CONTRACT_DIR
from app.normalise import MINOR_UNIT_EXPONENT


@dataclass(frozen=True)
class Vehicle:
    key: str
    capacity_kg: float
    litres_per_100km: float
    base_fee_minor: int
    other_cost_minor_per_km: float


@dataclass(frozen=True)
class DeliveryConfig:
    country_code: str
    currency: str
    fuel_minor_per_litre: float
    max_drive_min: float
    road_detour_factor: float
    round_trip: bool
    vehicles: tuple[Vehicle, ...]  # smallest first


@dataclass(frozen=True)
class DeliveryEstimate:
    amount_minor: int
    currency: str
    vehicle: str
    trips: int
    km: float  # driven, return included
    load_kg: float

    @property
    def amount(self) -> str:
        """Major units as text ("54.20"), for display only; amount_minor is the value."""
        exp = MINOR_UNIT_EXPONENT.get(self.currency, 2)
        return f"{self.amount_minor / 10**exp:.{exp}f}"


@lru_cache
def delivery_config(country: str) -> DeliveryConfig | None:
    """None when the country has no delivery config: no delivery signal."""
    path = CONTRACT_DIR / "delivery" / f"{country.upper()}.json"
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    vehicles = tuple(
        sorted(
            (
                Vehicle(
                    key=v["key"],
                    capacity_kg=float(v["capacity_kg"]),
                    litres_per_100km=float(v["litres_per_100km"]),
                    base_fee_minor=int(v["base_fee_minor"]),
                    other_cost_minor_per_km=float(v["other_cost_minor_per_km"]),
                )
                for v in raw["vehicles"]
            ),
            key=lambda v: v.capacity_kg,
        )
    )
    return DeliveryConfig(
        country_code=raw["country_code"],
        currency=raw["currency"],
        fuel_minor_per_litre=float(raw["fuel"]["price_minor_per_litre"]),
        max_drive_min=float(raw["max_drive_min"]),
        road_detour_factor=float(raw.get("road_detour_factor", 1.3)),
        round_trip=bool(raw.get("round_trip", True)),
        vehicles=vehicles,
    )


@lru_cache
def _weights() -> dict[str, float]:
    path = CONTRACT_DIR / "delivery" / "kg_per_unit.json"
    if not path.is_file():
        return {}
    return {k: float(v) for k, v in json.loads(path.read_text("utf-8")).items() if k[0] != "_"}


def kg_per_unit(category: str) -> float | None:
    return _weights().get(category)


def estimate(
    *,
    country: str,
    category: str,
    quantity: float,
    distance_m: int,
    by_road: bool,
) -> DeliveryEstimate | None:
    """Cost of one pickup, or None if the country or category has no data."""
    cfg = delivery_config(country)
    weight = kg_per_unit(category)
    if cfg is None or weight is None or not cfg.vehicles or quantity <= 0:
        return None

    load_kg = quantity * weight
    vehicle = next((v for v in cfg.vehicles if v.capacity_kg >= load_kg), cfg.vehicles[-1])
    trips = max(1, math.ceil(load_kg / vehicle.capacity_kg))

    one_way_km = distance_m / 1000 * (1.0 if by_road else cfg.road_detour_factor)
    km = one_way_km * (2 if cfg.round_trip else 1)
    per_km = vehicle.litres_per_100km / 100 * cfg.fuel_minor_per_litre
    per_km += vehicle.other_cost_minor_per_km
    per_trip = vehicle.base_fee_minor + km * per_km
    return DeliveryEstimate(
        amount_minor=round(per_trip * trips),
        currency=cfg.currency,
        vehicle=vehicle.key,
        trips=trips,
        km=round(km, 1),
        load_kg=round(load_kg, 1),
    )
