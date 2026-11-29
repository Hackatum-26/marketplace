"""Live diesel prices (CollectAPI) against a scripted server. No network."""

from decimal import Decimal

import httpx
import pytest

from app.matching import delivery, fuel
from app.matching.fuel import CACHE_S, COOLDOWN_S, FuelPrices, diesel_from, parse_price

EUROPE = {
    "success": True,
    "result": [
        {
            "currency": "euro",
            "lpg": "1,186",
            "diesel": "2,117",
            "gasoline": "1,923",
            "country": "Germany",
        },
        {"currency": "euro", "lpg": "-", "diesel": "-", "gasoline": "1,571", "country": "Austria"},
    ],
}
OTHER = {
    "success": True,
    "filter": "diesel",
    "result": [{"country": "India", "price": "1.058", "currency": "usd"}],
}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _prices(handler, clock=None):
    return FuelPrices("apikey test", transport=httpx.MockTransport(handler), clock=clock or Clock())


def _serve(calls, status=200):
    def handler(request):
        calls.append(request)
        if status != 200:
            return httpx.Response(status)
        body = EUROPE if request.url.path.endswith("europeanCountries") else OTHER
        return httpx.Response(200, json=body)

    return handler


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("2,117", "2.117"),
        ("1.058", "1.058"),
        (" 1,5 ", "1.5"),
        ("-", None),
        ("", None),
        ("0", None),
        (None, None),
    ],
)
def test_parse_price(text, value):
    assert parse_price(text) == (None if value is None else Decimal(value))


def test_reads_both_list_shapes():
    assert diesel_from("europeanCountries", EUROPE["result"], "germany") == (
        Decimal("2.117"),
        "EUR",
    )
    assert diesel_from("europeanCountries", EUROPE["result"], "Austria") is None  # "-"
    assert diesel_from("otherCountriesDiesel", OTHER["result"], "India") == (
        Decimal("1.058"),
        "USD",
    )
    assert diesel_from("otherCountriesDiesel", OTHER["result"], "Nepal") is None


def test_live_price_in_local_minor_units_and_auth_header():
    calls = []
    prices = _prices(_serve(calls))
    de = prices.minor_per_litre(
        list_name="europeanCountries", country="Germany", currency="EUR", static_minor=165
    )
    assert de == 212  # 2.117 €/l, rounded to cents
    assert calls[0].headers["authorization"] == "apikey test"
    assert str(calls[0].url) == "https://api.collectapi.com/gasPrice/europeanCountries"
    # USD → INR with the static demo rates: 1.06 USD ≈ ₹90.86
    inr = prices.minor_per_litre(
        list_name="otherCountriesDiesel", country="India", currency="INR", static_minor=9000
    )
    assert 8500 < inr < 9500


def test_one_call_per_list_until_the_cache_expires():
    calls, clock = [], Clock()
    prices = _prices(_serve(calls), clock)
    for _ in range(3):
        prices.minor_per_litre(
            list_name="europeanCountries", country="Germany", currency="EUR", static_minor=165
        )
    assert len(calls) == 1
    clock.t += CACHE_S + 1
    prices.minor_per_litre(
        list_name="europeanCountries", country="Germany", currency="EUR", static_minor=165
    )
    assert len(calls) == 2


def test_failure_is_none_and_cools_down():
    calls, clock = [], Clock()
    prices = _prices(_serve(calls, status=429), clock)
    args = dict(list_name="europeanCountries", country="Germany", currency="EUR", static_minor=165)
    assert prices.minor_per_litre(**args) is None
    assert prices.minor_per_litre(**args) is None
    assert len(calls) == 1
    clock.t += COOLDOWN_S + 1
    prices.minor_per_litre(**args)
    assert len(calls) == 2


def test_stale_price_beats_static_when_a_refresh_fails():
    calls, clock, status = [], Clock(), {"code": 200}

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=EUROPE) if status["code"] == 200 else httpx.Response(503)

    prices = _prices(handler, clock)
    args = dict(list_name="europeanCountries", country="Germany", currency="EUR", static_minor=165)
    assert prices.minor_per_litre(**args) == 212
    clock.t += CACHE_S + 1
    status["code"] = 503
    assert prices.minor_per_litre(**args) == 212


def test_implausible_price_is_ignored():
    prices = _prices(_serve([]))
    # static 50 cents: 2.12 € is over 2×, so keep the static price
    assert (
        prices.minor_per_litre(
            list_name="europeanCountries", country="Germany", currency="EUR", static_minor=50
        )
        is None
    )


def test_estimate_uses_the_live_price(monkeypatch):
    cfg = delivery.delivery_config("DE")
    assert cfg.fuel_live == ("europeanCountries", "Germany")
    args = dict(country="DE", category="cement.opc", quantity=500, distance_m=20_000, by_road=True)
    static = delivery.estimate(**args)
    monkeypatch.setattr(fuel, "get_fuel_prices", lambda: _prices(_serve([])))
    live = delivery.estimate(**args)
    assert live.amount_minor > static.amount_minor  # 2.12 €/l instead of 1.65


def test_no_key_means_static(monkeypatch):
    monkeypatch.setattr(fuel, "get_fuel_prices", lambda: None)
    cfg = delivery.delivery_config("IN")
    assert delivery.fuel_minor_per_litre(cfg) == cfg.fuel_minor_per_litre
