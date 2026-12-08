"""Dated example and share preset for the Haneda–Sapporo aircraft comparison."""

from urllib.parse import urlencode

from .probe import probe_url

ANCHOR = "hnd-cts-aircraft-comparison"
ROUTE_SLUG = "hnd-cts"
ROUTE = ("HND", "CTS")
AS_OF = "2026-12-08"
LOAD_PCT = 82
ANNUAL_PAX = 180_000
MONTH = 11
AGE = 8

# Values from /api/arena-aircraft for this preset on AS_OF.
AIRCRAFT = {
    "A21N": {"name": "Airbus A321neo", "seats": 220, "fuel_kg": 3500.8744,
             "cost_total": 16596.6853, "annual_flights": 1000, "annual_cost_eur": 19437153.4392},
    "B738": {"name": "Boeing 737-800", "seats": 189, "fuel_kg": 3624.3070,
             "cost_total": 13086.5608, "annual_flights": 1169, "annual_cost_eur": 16402065.4468},
}

LINK_LABEL = {
    "ru": "Сравнить A321neo и 737-800 на Ханэда — Саппоро",
    "en": "Compare the A321neo and 737-800 on Haneda–Sapporo",
    "de": "A321neo und 737-800 auf Haneda–Sapporo vergleichen",
}


def guide_href(lang: str, *, probe: bool = False) -> str:
    href = f"/{lang}/arena/aircraft#{ANCHOR}"
    return probe_url(href) if probe else href


def repeat_href(lang: str, *, probe: bool = False) -> str:
    scenario = urlencode({"origin": ROUTE[0], "destination": ROUTE[1],
                          "types": ",".join(AIRCRAFT), "load_pct": LOAD_PCT,
                          "annual_mode": "passengers", "annual_pax": ANNUAL_PAX,
                          "month": MONTH, "age": AGE})
    href = f"/{lang}/arena?tab=aircraft#" + urlencode({"aircraft": scenario})
    return probe_url(href) if probe else href
