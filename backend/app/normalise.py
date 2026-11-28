"""Unit and currency normalisation. Store SI + minor units, always.

Display-side conversion is the web app's job — nothing here returns a
formatted string.
"""

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.contract_store import taxonomy_for_country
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

# Conversions between SI units of the same dimension. Keyed (from, to).
_SI_CONVERSIONS: dict[tuple[Unit, Unit], float] = {
    (Unit.M3, Unit.L): 1000.0,
    (Unit.L, Unit.M3): 0.001,
}


def to_si(value: float, unit: str, *, bag_kg: float | None = None) -> Quantity:
    """Convert a user-supplied quantity into the SI unit we store.

    `bag_kg` overrides the 50 kg default for "bag" when the listing states its
    own bag size (the taxonomy's `bag_kg` attribute).
    """
    key = unit.strip().lower()

    # Already SI: pass through unchanged.
    try:
        return Quantity(value=value, unit=Unit(key))
    except ValueError:
        pass

    if key == "bag" and bag_kg is not None:
        if bag_kg <= 0:
            raise ValueError("bag_kg must be positive")
        return Quantity(value=value * bag_kg, unit=Unit.KG)

    if key not in TO_SI:
        raise ValueError(f"unknown unit '{unit}'")
    si_unit, factor = TO_SI[key]
    return Quantity(value=value * factor, unit=si_unit)


def to_minor_units(amount: float, currency: str) -> Money:
    """Major-unit amount to integer minor units, rounding half up."""
    code = currency.strip().upper()
    if code not in MINOR_UNIT_EXPONENT:
        raise ValueError(f"unknown currency '{currency}'")
    # str() first so 19.99 is read as 19.99, not 19.989999999999998...
    scaled = Decimal(str(amount)) * (Decimal(10) ** MINOR_UNIT_EXPONENT[code])
    return Money(
        amount_minor=int(scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP)), currency=code
    )


def convert_quantity(quantity: Quantity, target: Unit) -> Quantity:
    """Convert within one dimension only (m3 <-> l); raise otherwise."""
    if quantity.unit == target:
        return quantity
    factor = _SI_CONVERSIONS.get((quantity.unit, target))
    if factor is None:
        raise ValueError(f"cannot convert {quantity.unit} to {target}")
    return Quantity(value=quantity.value * factor, unit=target)


# --------------------------------------------------------------------------
# Currency conversion
# --------------------------------------------------------------------------

# Value of one major unit of each currency in EUR. STATIC DEMO RATES, not
# live: good enough to compare across countries in a demo, never for billing.
# Pass `rates=` to use real ones.
DEMO_EUR_PER_UNIT: dict[str, Decimal] = {
    "EUR": Decimal("1"),
    "USD": Decimal("0.90"),
    "INR": Decimal("0.0105"),
}


def convert_money(money: Money, target: str, *, rates: dict[str, Decimal] | None = None) -> Money:
    """Convert between currencies in integer minor units, rounding half up.

    The matcher does not use this: offers and requirements are matched within
    one country, so a currency mismatch is a hard-constraint drop. It exists
    for cross-country reporting and display.
    """
    rates = rates or DEMO_EUR_PER_UNIT
    src, dst = money.currency.upper(), target.strip().upper()
    if src == dst:
        return money
    for code in (src, dst):
        if code not in rates or code not in MINOR_UNIT_EXPONENT:
            raise ValueError(f"no rate for currency '{code}'")
    major = Decimal(money.amount_minor) / (Decimal(10) ** MINOR_UNIT_EXPONENT[src])
    converted = major * Decimal(rates[src]) / Decimal(rates[dst])
    minor = converted * (Decimal(10) ** MINOR_UNIT_EXPONENT[dst])
    return Money(amount_minor=int(minor.quantize(Decimal(1), rounding=ROUND_HALF_UP)), currency=dst)


# --------------------------------------------------------------------------
# Attribute cleanup
# --------------------------------------------------------------------------

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")
_TRUE = {"true", "yes", "y", "1", "ja", "haan", "han"}
_FALSE = {"false", "no", "n", "0", "nein", "nahi"}


def canonical_enum(value: Any) -> str:
    """53, 53.0 and " 53 " all mean the enum value "53"."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _clean_key(key: str) -> str:
    return re.sub(r"[\s\-]+", "_", key.strip().lower())


def _clean_number(value: Any) -> Any:
    if isinstance(value, bool) or isinstance(value, int | float):
        return value
    if isinstance(value, str):
        found = _NUMBER.search(value)
        if found:
            number = float(found.group().replace(",", "."))
            return int(number) if number.is_integer() else number
    return value


def _clean_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return value


def _clean_enum(value: Any, allowed: list[str]) -> Any:
    text = canonical_enum(value)
    for option in allowed:
        if option.lower() == text.lower():
            return option
    return text


def clean_attributes(attributes: dict[str, Any], *, category: str, country: str) -> dict[str, Any]:
    """Coerce attribute keys and values towards the taxonomy's types.

    - keys: trimmed, lowercased, spaces/hyphens → underscores
    - empty values dropped
    - number: "12 mm" → 12, "12,5" → 12.5
    - boolean: "yes" / "haan" / "ja" → True, "no" / "nahi" / "nein" → False
    - enum: matched case-insensitively to the listed spelling ("fe500" → "Fe500")
    - string: trimmed

    Anything that cannot be coerced is left as it is, so validation still
    reports it rather than it being silently changed or dropped.
    """
    specs = {}
    for cat in taxonomy_for_country(country).categories:
        if cat.key == category:
            specs = {a.key: a for a in cat.attributes}
            break

    cleaned: dict[str, Any] = {}
    for raw_key, value in attributes.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        key = _clean_key(raw_key)
        spec = specs.get(key)
        if spec is None:
            cleaned[key] = value.strip() if isinstance(value, str) else value
        elif spec.type == "number":
            cleaned[key] = _clean_number(value)
        elif spec.type == "boolean":
            cleaned[key] = _clean_bool(value)
        elif spec.type == "enum":
            cleaned[key] = _clean_enum(value, spec.enum_values)
        else:
            cleaned[key] = value.strip() if isinstance(value, str) else value
    return cleaned
