"""Public-facing catalog scopes for the existing FlightCost carrier reports."""

from pathlib import Path
import re

import yaml


# Published CASK files track some carriers under a different operating or accounting
# scope. Keep those separate where catalog cards already describe the whole group.
CARRIER_CARDS = {
    "6E": "indigo", "A3": "aegean-airlines", "AA": "american-airlines", "AC": "air-canada",
    "AD": "azul", "AS": "alaska-airlines", "AY": "finnair", "B6": "jetblue",
    "BT": "airbaltic-own-flights", "BTX": "airbaltic", "CM": "copa-airlines", "DL": "delta-air-lines",
    "DY": "norwegian-airline", "EK": "emirates", "F9": "frontier-airlines", "FR": "ryanair",
    "G3": "gol", "G4": "allegiant-air", "IAG": "iag", "LA": "latam-airlines",
    "LH": "lufthansa-airlines", "LHG": "lufthansa", "LHP": "lufthansa-passenger-airlines",
    "NO": "norwegian", "NZ": "air-new-zealand", "PC": "pegasus-airlines", "QF": "qantas",
    "S7": "s7-airlines", "SU": "aeroflot-group", "SUG": "aeroflot-group", "SY": "sun-country-airlines",
    "U2": "easyjet-airline", "UA": "united-airlines", "W6": "wizz-air", "WN": "southwest-airlines",
    "Y4": "volaris",
}

CARDS = {
    "aeroflot-group": {"name": "Aeroflot Group", "names": {"ru": "Группа «Аэрофлот»", "de": "Aeroflot-Gruppe"},
                       "region": "russia", "model": "network group", "aliases": ["Aeroflot", "Аэрофлот", "AFLT"]},
    "aeroflot": {"name": "Aeroflot (airline)", "names": {"ru": "Аэрофлот (авиакомпания)"},
                 "region": "russia", "model": "network", "aliases": ["AFLT", "SU"]},
    "rossiya-airlines": {"name": "Rossiya Airlines", "names": {"ru": "Авиакомпания «Россия»"},
                         "region": "russia", "model": "network", "aliases": ["FV"]},
    "pobeda": {"name": "Pobeda", "names": {"ru": "Победа"},
               "region": "russia", "model": "low cost", "aliases": ["DP"]},
    "airbaltic-own-flights": {"name": "airBaltic (own operations)", "names": {"ru": "airBaltic (свои рейсы)"},
                              "region": "europe", "model": "national carrier"},
    "easyjet-airline": {"name": "easyJet (airline segment)", "names": {"ru": "easyJet (авиакомпания)"},
                       "region": "europe", "model": "low cost"},
    "lufthansa-airlines": {"name": "Lufthansa Airlines", "region": "europe", "model": "network"},
    "lufthansa-passenger-airlines": {"name": "Lufthansa Group (Passenger Airlines)",
                                      "names": {"ru": "Lufthansa Group (пассажирский сегмент)"},
                                      "region": "europe", "model": "network group"},
    "norwegian-airline": {"name": "Norwegian (airline segment)", "names": {"ru": "Norwegian (авиакомпания)"},
                          "region": "europe", "model": "low cost"},
    "s7-airlines": {"name": "S7 Airlines", "region": "russia", "model": "hybrid network",
                    "aliases": ["Сибирь", "АО Авиакомпания Сибирь"]},
    "sun-country-airlines": {"name": "Sun Country Airlines", "region": "north-america", "model": "hybrid low cost"},
}

AMOUNTS = {
    "revenue_eur": "revenue",
    "opex_eur": "operating_expense",
    "traffic_revenue_eur": "traffic_revenue",
    "fuel_cost_eur": "fuel_expense",
    "staff_cost_eur": "staff_expense",
    "depreciation_eur": "depreciation",
    "maintenance_cost_eur": "maintenance_expense",
    "airport_handling_cost_eur": "airport_handling_expense",
    "route_charges_eur": "navigation_expense",
    "crew_cost_eur": "crew_expense",
    "aircraft_ownership_eur": "aircraft_ownership_expense",
}

OPERATIONS = {
    "ask_km": "capacity_ask", "rpk_km": "traffic_rpk", "pax": "passengers",
    "load_factor": "load_factor", "flights": "flights", "block_hours": "block_hours",
    "flight_hours": "flight_hours", "fleet_year_end": "fleet_size", "fleet_avg": "fleet_average",
    "employees": "employees", "fuel_tonnes": "fuel_mass", "fuel_gj": "fuel_energy",
}

S7_OPERATIONS = "https://rspp.ru/upload/uf/1dd/h5k44mg5bd4u0f3a1ujhfpggwglq3h7q/s7-ESG_2025.pdf"
DATABOOK = "https://ir.aeroflot.ru/fileadmin/user_upload/files/mfso2026/2026-08__Databook_Aeroflot_RUS.xlsx"


def catalog_rows(directory: Path, as_of: str):
    for path in sorted(directory.glob("*.yaml")):
        for report in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            if not report:
                continue
            code = report["carrier"]
            if not re.fullmatch(r"[A-Z0-9-]+", str(code)):
                raise ValueError(f"{path.name}: quote carrier codes interpreted by YAML as booleans")
            start = str(report.get("period_start") or "")
            end = str(report.get("period_end") or "")
            published = str(report.get("published_at") or report.get("research_published_at") or "")
            if not start or not end or end > as_of or (published and published > as_of):
                continue
            scope = report["scope"].strip()
            for field, measure in report["values"].items():
                metric = AMOUNTS.get(field) or OPERATIONS.get(field)
                if metric is None or type(measure.get("value")) not in (int, float):
                    continue
                basis = measure.get("basis", "")
                if re.search(r"\b(?:estimated|estimate|extrapolat\w*|оценка|оценён\w*)\b", basis, re.IGNORECASE):
                    continue
                slug = CARRIER_CARDS.get(code, f"carrier-{code.lower()}")
                source_scope = scope
                if code == "LHG" and field in AMOUNTS:
                    # LHG is all-group for traffic, but its source assigns the
                    # two amounts to the Passenger Airlines segment only.
                    slug = "lufthansa-passenger-airlines"
                    source_scope = "Lufthansa Group Passenger Airlines segment (financial line only)"
                if code == "SUG" and field == "opex_eur":
                    metric = "operating_expense_before_other_income"
                if code == "S7" and field == "pax":
                    continue  # The accepted source flags this value as a possible scope mismatch.
                url = measure.get("source_url") or report.get("source_url")
                title = report["source"]
                if code == "S7" and field in OPERATIONS:
                    url = S7_OPERATIONS
                    title = "S7 Group, отчёт об устойчивом развитии за 2025 год"
                if code == "S7" and field in AMOUNTS:
                    title = "ГИР БО ФНС, АО «Авиакомпания «Сибирь» (ИНН 5448100656), РСБУ 2025"
                if code in {"SU", "SUG"} and url == "https://ir.aeroflot.ru/":
                    url = DATABOOK
                value = measure["value"] * (100 if field == "load_factor" else 1)
                currency = (measure.get("currency") or report.get("currency")) if field in AMOUNTS else None
                if field in AMOUNTS and not currency:
                    # The accepted report convention declares the default currency in its field schema.
                    currency = "EUR"
                yield {
                    "slug": slug, "code": code, "name": report["name"], "start": start, "end": end,
                    "metric": metric, "value": value, "currency": currency, "scope": source_scope,
                    "basis": basis, "url": url, "title": title, "locator": measure.get("page"),
                }
