from decimal import Decimal

import pytest

from app.normalise import (
    clean_attributes,
    convert_money,
    convert_quantity,
    to_minor_units,
    to_si,
)
from app.schemas import Money, Quantity, Unit


def test_sqft_to_m2():
    q = to_si(200, "sqft")
    assert q.unit == Unit.M2
    assert q.value == pytest.approx(18.5806, abs=1e-3)


def test_si_unit_passes_through():
    assert to_si(5, "kg") == Quantity(value=5, unit=Unit.KG)


def test_unknown_unit_rejected():
    with pytest.raises(ValueError):
        to_si(1, "furlong")


def test_money_is_integer_minor_units():
    money = to_minor_units(199.99, "INR")
    assert money.amount_minor == 19999
    assert isinstance(money.amount_minor, int)


def test_money_rounds_half_up():
    assert to_minor_units(0.005, "EUR").amount_minor == 1


def test_unknown_currency_rejected():
    with pytest.raises(ValueError):
        to_minor_units(1, "XXX")


def test_convert_quantity_same_dimension():
    assert convert_quantity(Quantity(value=2, unit=Unit.M3), Unit.L).value == pytest.approx(2000)


def test_convert_quantity_across_dimensions_rejected():
    with pytest.raises(ValueError):
        convert_quantity(Quantity(value=1, unit=Unit.KG), Unit.M2)


# --------------------------------------------------------------------------
# Bag size override
# --------------------------------------------------------------------------


def test_bag_defaults_to_50_kg_and_can_be_overridden():
    assert to_si(10, "bag").value == 500
    assert to_si(10, "bag", bag_kg=25).value == 250
    with pytest.raises(ValueError):
        to_si(10, "bag", bag_kg=0)


# --------------------------------------------------------------------------
# Currency conversion
# --------------------------------------------------------------------------

RATES = {"EUR": Decimal("1"), "INR": Decimal("0.01")}  # 100 INR = 1 EUR


def test_convert_money_uses_minor_units():
    eur = convert_money(Money(amount_minor=100_000, currency="INR"), "EUR", rates=RATES)
    assert eur == Money(amount_minor=1_000, currency="EUR")  # ₹1000 → €10


def test_convert_money_same_currency_is_identity():
    m = Money(amount_minor=123, currency="INR")
    assert convert_money(m, "INR") is m


def test_convert_money_rounds_half_up_to_integer():
    eur = convert_money(Money(amount_minor=50, currency="INR"), "EUR", rates=RATES)
    assert eur.amount_minor == 1  # 0.5 cent rounds up
    assert isinstance(eur.amount_minor, int)


def test_convert_money_unknown_currency_rejected():
    with pytest.raises(ValueError):
        convert_money(Money(amount_minor=1, currency="INR"), "JPY")


# --------------------------------------------------------------------------
# Attribute cleanup
# --------------------------------------------------------------------------


def test_clean_numbers_from_text():
    out = clean_attributes(
        {"Diameter MM": "12 mm", "length-m": "12,5"}, category="steel.rebar", country="IN"
    )
    assert out == {"diameter_mm": 12, "length_m": 12.5}


def test_clean_enum_spelling_and_numbers():
    rebar = clean_attributes({"grade": "fe500"}, category="steel.rebar", country="IN")
    cement = clean_attributes({"grade": 53.0}, category="cement.opc", country="IN")
    assert rebar == {"grade": "Fe500"}
    assert cement == {"grade": "53"}


def test_clean_booleans_in_several_languages():
    for word, expected in [("yes", True), ("haan", True), ("nein", False), ("no", False)]:
        out = clean_attributes({"washed": word}, category="aggregate.sand", country="IN")
        assert out == {"washed": expected}


def test_clean_drops_empty_and_keeps_uncoercible():
    out = clean_attributes(
        {"diameter_mm": "about twelve", "grade": "", "colour": " red "},
        category="steel.rebar",
        country="IN",
    )
    # unparseable number left for validation to report; unknown key kept, trimmed
    assert out == {"diameter_mm": "about twelve", "colour": "red"}
