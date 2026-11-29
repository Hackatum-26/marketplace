"""Live diesel price for pickup estimates — CollectAPI gasPrice (decision D13).

The delivery estimate (app/matching/delivery.py) costs fuel at a per-country
price per litre. contract/delivery/{CC}.json holds a static price and, under
`fuel.live`, where to find a live one:

    "fuel": {"type": "diesel", "price_minor_per_litre": 165,
             "live": {"list": "europeanCountries", "country": "Germany"}}

Two CollectAPI lists carry diesel (verified against the live API):

    GET https://api.collectapi.com/gasPrice/europeanCountries
      {"result": [{"country": "Germany", "diesel": "2,117", "currency": "euro", ...}]}
    GET https://api.collectapi.com/gasPrice/otherCountriesDiesel
      {"result": [{"country": "India", "price": "1.058", "currency": "usd"}]}

Prices are text per litre, with a comma or a dot as decimal mark and "-" when
missing. A non-local currency is converted with normalise.convert_money
(static demo rates).

Robustness, as for road distances:
  - No COLLECTAPI_KEY → static price. Tests always run this way.
  - Each list is fetched at most once per CACHE_S (both countries in a list
    come from one call), which keeps the free quota safe.
  - An error, a missing country or an implausible value (outside
    PLAUSIBLE × the static price) → static price; after an error CollectAPI
    is skipped for COOLDOWN_S so a dead service does not slow matching.
"""

import logging
import threading
import time
from decimal import Decimal, InvalidOperation

import httpx

from app.config import get_settings
from app.normalise import MINOR_UNIT_EXPONENT, convert_money
from app.schemas import Money

log = logging.getLogger(__name__)

BASE_URL = "https://api.collectapi.com/gasPrice"
CACHE_S = 12 * 3600.0
COOLDOWN_S = 600.0
TIMEOUT_S = 4.0
# A live price this far from the static one is more likely a parsing or unit
# slip than a real market move: keep the static price.
PLAUSIBLE = (0.5, 2.0)

_CURRENCIES = {"euro": "EUR", "eur": "EUR", "usd": "USD", "dollar": "USD", "inr": "INR"}


def parse_price(text: object) -> Decimal | None:
    """ "2,117" or "1.058" → Decimal; "-" or junk → None."""
    if not isinstance(text, str | int | float):
        return None
    cleaned = str(text).strip().replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value > 0 else None


def diesel_from(list_name: str, rows: list[dict], country: str) -> tuple[Decimal, str] | None:
    """(price per litre in major units, ISO currency) for `country`, or None."""
    row = next((r for r in rows if str(r.get("country", "")).lower() == country.lower()), None)
    if row is None:
        return None
    raw = row.get("diesel") if list_name == "europeanCountries" else row.get("price")
    price = parse_price(raw)
    currency = _CURRENCIES.get(str(row.get("currency", "")).lower())
    if price is None or currency is None:
        return None
    return price, currency


class FuelPrices:
    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock=time.monotonic,
    ) -> None:
        self.api_key = api_key
        self._transport = transport
        self._clock = clock
        self._lists: dict[str, tuple[float, list[dict]]] = {}
        self._lock = threading.Lock()
        self._down_until = 0.0

    def _rows(self, list_name: str) -> list[dict] | None:
        now = self._clock()
        with self._lock:
            cached = self._lists.get(list_name)
            if cached and now - cached[0] < CACHE_S:
                return cached[1]
            if now < self._down_until:
                return cached[1] if cached else None
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=self._transport) as client:
                response = client.get(
                    f"{BASE_URL}/{list_name}",
                    headers={"authorization": self.api_key, "content-type": "application/json"},
                )
            response.raise_for_status()
            body = response.json()
            if not body.get("success") or not isinstance(body.get("result"), list):
                raise ValueError(f"unexpected body: {str(body)[:120]}")
            rows = body["result"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("collectapi %s failed (%s); static fuel price", list_name, exc)
            with self._lock:
                self._down_until = now + COOLDOWN_S
                return cached[1] if cached else None  # stale beats static
        with self._lock:
            self._lists[list_name] = (now, rows)
        return rows

    def minor_per_litre(
        self, *, list_name: str, country: str, currency: str, static_minor: float
    ) -> float | None:
        """Live diesel price in minor units of `currency`, or None."""
        rows = self._rows(list_name)
        if not rows:
            return None
        found = diesel_from(list_name, rows, country)
        if found is None:
            log.warning("collectapi %s has no diesel for %s", list_name, country)
            return None
        price, source_currency = found
        exp = MINOR_UNIT_EXPONENT.get(source_currency, 2)
        minor = int((price * (10**exp)).to_integral_value())
        money = Money(amount_minor=minor, currency=source_currency)
        if source_currency != currency:
            money = convert_money(money, currency)
        value = float(money.amount_minor)
        lo, hi = PLAUSIBLE
        if not lo * static_minor <= value <= hi * static_minor:
            log.warning(
                "collectapi diesel for %s is %s %s minor/l, static %s; keeping static",
                country,
                value,
                currency,
                static_minor,
            )
            return None
        return value


_prices: FuelPrices | None = None
_prices_key: str | None = None


def get_fuel_prices() -> FuelPrices | None:
    """The live price source, or None without COLLECTAPI_KEY. One instance per
    key, so its cache survives across requests in a long-lived process."""
    global _prices, _prices_key
    key = get_settings().collectapi_key
    if not key:
        return None
    if _prices is None or _prices_key != key:
        _prices, _prices_key = FuelPrices(key), key
    return _prices
