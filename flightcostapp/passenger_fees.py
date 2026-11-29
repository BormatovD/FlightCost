"""Passenger-paid ticket fees for a directed flight, separate from operating costs."""

from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from .fx import resolve


CATALOG = Path(__file__).resolve().parents[1] / "data" / "charges" / "_ticket-fees.yaml"


@lru_cache(maxsize=1)
def _catalog() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8")) or {}


def legacy_ticket_code(icao: str) -> str | None:
    """The confirmed passenger-paid item that was stored in the airport tariff."""
    return _catalog().get(icao, {}).get("legacy_airport_charge")


def estimate_ticket_fees(
    store, origin: dict, destination: dict, *, day, passengers: int,
    eligible: int | None = None, cargo: bool = False, transit: bool = False,
) -> dict | None:
    """Return the ticket amount for this departure.

    An explicit count is the number of passengers already found eligible on
    their complete ticket itineraries. Without that count, only the listed
    direct domestic scenario can use the planned passenger count.
    """
    airport = origin.get("icao")
    arrival = destination.get("icao")
    if cargo or not airport or not arrival or airport == arrival:
        return None

    fee = _catalog().get(airport)
    if not fee:
        return None
    as_of = date.fromisoformat(str(day))
    if not fee["valid_from"] <= as_of < fee["collection_expiry"]:
        return None

    estimated = eligible is None
    if estimated and (transit or destination.get("country") != fee["forecast_destination_country"]):
        return None
    quantity = passengers if estimated else eligible
    if type(quantity) is not int or quantity < 0:
        raise ValueError("ticket fee passenger count must be a non-negative integer")

    rate = float(fee["rate"])
    currency = fee["currency"]
    amount = quantity * rate
    amount_eur = 0.0
    if amount:
        exchange_rate, _ = resolve(store, currency, as_of)
        amount_eur = amount / exchange_rate if exchange_rate else None

    return {
        "airport": airport,
        "lines": [{
            "code": fee["code"],
            "name": fee["name"],
            "quantity": quantity,
            "estimated": estimated,
            "rate": rate,
            "currency": currency,
            "amount": amount,
            "source": fee["source"],
        }],
        "amount_eur": amount_eur,
        "estimated": estimated,
    }
