"""Unit and currency normalisation. Store SI + minor units, always.

Display-side conversion is the web app's job — nothing here returns a
formatted string.
"""

from app.schemas import Money, Quantity, Unit

# Only conversions into an SI unit we store. Anything not listed is rejected
# rather than guessed.
TO_SI: dict[str, tuple[Unit, float]] = {
    "sqft": (Unit.M2, 0.092903),
    "sqm": (Unit.M2, 1.0),
    "cft": (Unit.M3, 0.0283168),
    "cum": (Unit.M3, 1.0),
    "ton": (Unit.KG, 1000.0),
    "tonne": (Unit.KG, 1000.0),
    "quintal": (Unit.KG, 100.0),
    "bag": (Unit.KG, 50.0),  # India cement convention; override per listing
    "ft": (Unit.M, 0.3048),
    "inch": (Unit.M, 0.0254),
    "litre": (Unit.L, 1.0),
    "piece": (Unit.PCS, 1.0),
    "nos": (Unit.PCS, 1.0),
}

MINOR_UNIT_EXPONENT: dict[str, int] = {
    "INR": 2,
    "EUR": 2,
    "USD": 2,
}


def to_si(value: float, unit: str) -> Quantity:
    raise NotImplementedError("B2: look up TO_SI, multiply, return Quantity")


def to_minor_units(amount: float, currency: str) -> Money:
    raise NotImplementedError("B2: round(amount * 10**exponent) — never truncate")


def convert_quantity(quantity: Quantity, target: Unit) -> Quantity:
    raise NotImplementedError("B2: only within the same dimension; raise otherwise")
