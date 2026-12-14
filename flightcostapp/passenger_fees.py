"""Passenger-paid ticket fees for a directed flight, separate from operating costs."""

from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml

from .fx import resolve


CATALOG = Path(__file__).resolve().parents[1] / "data" / "charges" / "_ticket-fees.yaml"
EXACT_CATALOG = CATALOG.with_name("_ticket-fees-exact.yaml")
EXACT_TICKET_EVENTS = frozenset({"local_departure", "arrival", "international_connection"})


@lru_cache(maxsize=1)
def _catalog() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8")) or {}


@lru_cache(maxsize=1)
def _exact_catalog() -> dict:
    try:
        return yaml.safe_load(EXACT_CATALOG.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}


def exact_ticket_airports() -> frozenset[str]:
    """Airport codes in the confirmed ticket fee catalog."""
    return frozenset(_exact_catalog())


def _in_period(when: date, rule: dict) -> bool:
    start = date.fromisoformat(rule["valid_from"])
    end = rule.get("valid_to")
    return start <= when and (end is None or when < date.fromisoformat(end))


def _matches_ticket(rule, origin, destination, final, issued, travel, inbound):
    basis = rule["dated_by"]
    base_day = travel if basis == "travel" else issued
    if not _in_period(base_day, rule):
        return False
    if basis == "issue_and_travel" and not _in_period(travel, rule):
        return False
    initial_issue_from = rule.get("initial_issue_from")
    if initial_issue_from and issued < date.fromisoformat(initial_issue_from):
        return False

    condition = rule["conditions"]
    country = final["country"]
    if condition.get("direct") and final["icao"] != destination["icao"]:
        return False
    if condition.get("domestic_segment") and origin["country"] != destination["country"]:
        return False
    if "origin_country" in condition and origin["country"] != condition["origin_country"]:
        return False
    if "origin_country_not" in condition and origin["country"] == condition["origin_country_not"]:
        return False
    if condition.get("matched_connection"):
        if (not inbound or not inbound.get("country") or inbound.get("stale")
                or inbound["country"] == origin["country"]
                or destination["country"] == origin["country"]
                or country == origin["country"]):
            return False
    if "final_country" in condition and country != condition["final_country"]:
        return False
    if "final_country_not" in condition and country == condition["final_country_not"]:
        return False
    if "final_countries" in condition and country not in condition["final_countries"]:
        return False
    if country in condition.get("excluded_final_countries", ()):
        return False
    return "final_airports" not in condition or final["icao"] in condition["final_airports"]


def _confirmed_ticket_fee(
    store, origin, destination, *, day, eligible, final, issue, event,
    transit, inbound, replaced_operating_code,
):
    if (eligible is None or event not in EXACT_TICKET_EVENTS
            or (event == "local_departure" and transit) or not final
            or not final.get("icao") or not final.get("country") or final.get("stale")
            or final["icao"] == origin["icao"] or not issue):
        return None
    try:
        travel = date.fromisoformat(str(day))
        issued = date.fromisoformat(str(issue))
    except ValueError:
        return None
    if issued > travel:
        return None
    airport = destination["icao"] if event == "arrival" else origin["icao"]
    matches = [
        rule for rule in _exact_catalog().get(airport, [])
        if rule["event"] == event
        and (not rule.get("replace_operating_charge")
             or rule["replace_operating_charge"]["code"] == replaced_operating_code)
        and _matches_ticket(rule, origin, destination, final, issued, travel, inbound)
    ]
    if len(matches) != 1:
        return None
    if type(eligible) is not int or eligible < 0:
        raise ValueError("ticket fee passenger count must be a non-negative integer")
    return _ticket_fee_result(store, airport, matches[0], travel, eligible)


def _ticket_fee_result(store, airport, rule, travel, quantity, *, estimated=False):
    amount = float(Decimal(rule["rate"]) * quantity)
    currency = rule["currency"]
    exchange_rate, _ = resolve(store, currency, travel) if amount else (None, None)
    return {
        "airport": airport,
        "event": rule["event"],
        "payer": "passenger",
        "collection": rule["collection"],
        "lines": [{
            "code": rule["code"],
            "name": rule["name"],
            "quantity": quantity,
            "estimated": estimated,
            "rate": float(rule["rate"]),
            "currency": currency,
            "amount": amount,
            "source": rule["source"],
            "tax_basis": rule["tax_basis"],
        }],
        "amount_eur": amount / exchange_rate if exchange_rate else (None if amount else 0.0),
        "estimated": estimated,
    }


def legacy_ticket_code(icao: str) -> str | None:
    """The confirmed passenger-paid item that was stored in the airport tariff."""
    forecast_code = _catalog().get(icao, {}).get("legacy_airport_charge")
    return forecast_code or next(
        (rule["legacy_airport_charge"] for rule in _exact_catalog().get(icao, ())
         if "legacy_airport_charge" in rule),
        None,
    )


def ticket_charge_replacement(icao: str, day: str | date) -> dict | None:
    """Find the dated catalog instruction for the old operating charge."""
    for rule in _exact_catalog().get(icao, ()):
        replacement = rule.get("replace_operating_charge")
        if replacement and _in_period(date.fromisoformat(str(day)), rule):
            return replacement
    return None


def passenger_charge_is_ticket_only(icao: str, day: str | date) -> bool:
    """Whether to omit the passenger component of the regional operating estimate."""
    for rule in _exact_catalog().get(icao, ()):
        if rule.get("operating_passenger_inapplicable") and _in_period(date.fromisoformat(str(day)), rule):
            return True
    return False


def _unconfirmed_departure_fee(
    store, origin, destination, *, day, passengers, eligible, final, issue, event,
    transit, replaced_operating_code,
):
    """Quote an ordinary direct departure separately from the operating budget."""
    if event == "arrival" or destination.get("stale") or not destination.get("country"):
        return None
    travel = date.fromisoformat(str(day))
    airport = origin["icao"]
    matches = [
        rule for rule in _exact_catalog().get(airport, ())
        if rule.get("replace_operating_charge", {}).get("code") == replaced_operating_code
        and rule["event"] == "local_departure"
        and rule["dated_by"] == "travel"
        and _matches_ticket(rule, origin, destination, destination, travel, travel, None)
    ]
    if len(matches) != 1:
        return None
    rule = matches[0]
    if transit or event == "international_connection" or (final and final["icao"] != destination["icao"]):
        reason = "needs_direct_disembarkation"
    elif eligible is not None or final or issue:
        reason = "needs_confirmed_ticket"
    else:
        return _ticket_fee_result(store, airport, rule, travel, passengers, estimated=True)
    return {
        "airport": airport, "event": rule["event"], "payer": "passenger",
        "collection": rule["collection"], "lines": [], "amount_eur": None, "estimated": False,
        "unpriced": {"code": rule["code"], "name": rule["name"],
                     "reason": reason, "source": rule["source"]},
    }


def estimate_ticket_fees(
    store, origin: dict, destination: dict, *, day, passengers: int,
    eligible: int | None = None, cargo: bool = False, transit: bool = False,
    final: dict | None = None, issue: str | None = None, event: str | None = None,
    inbound: dict | None = None, arrival_cargo: bool = False,
    replaced_operating_code: str | None = None,
) -> dict | None:
    """Return the ticket amount for this departure.

    An explicit count is the number of passengers already found eligible on
    their complete ticket itineraries. Without that count, only the listed
    direct domestic PFC scenario can use the planned passenger count. The exact
    catalogue also needs the confirmed final ticket airport, initial issue date
    of an unchanged ticket and the priced event. An international connection
    also needs the confirmed origin of the incoming leg.
    """
    airport = origin.get("icao")
    arrival = destination.get("icao")
    if cargo or not airport or not arrival or airport == arrival:
        return None

    fee = _catalog().get(airport)
    if not fee or event in {"arrival", "international_connection"}:
        if event == "arrival" and arrival_cargo:
            return None
        confirmed = _confirmed_ticket_fee(
            store, origin, destination, day=day, eligible=eligible, final=final,
            issue=issue, event=event, transit=transit, inbound=inbound,
            replaced_operating_code=replaced_operating_code,
        )
        if confirmed is not None or not replaced_operating_code:
            return confirmed
        return _unconfirmed_departure_fee(
            store, origin, destination, day=day, passengers=passengers, eligible=eligible,
            final=final, issue=issue, event=event, transit=transit,
            replaced_operating_code=replaced_operating_code,
        )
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
