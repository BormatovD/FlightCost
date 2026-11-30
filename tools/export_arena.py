"""Export the checked industry SQLite database and annual sources for the FlightCost site.

Usage: python tools/export_arena.py path/to/industry.sqlite
"""

import argparse
from collections import defaultdict
from datetime import date
import json
from math import isfinite
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "data/industry-arena"
OUTPUT = ROOT / "flightcostapp/web/arena-data.json"

AIRLINE_METRICS = {
    "operating_margin", "revenue", "operating_profit", "passengers", "load_factor", "fleet_size",
    "capacity_ask", "traffic_rpk", "net_profit",
    "a320neo_fleet", "a321neo_order_size", "a330neo_fleet", "aircraft_deliveries",
}
MONEY = {"revenue", "external_revenue", "operating_profit", "net_profit",
         "operating_income", "adjusted_operating_income"}
PERCENT = {"operating_margin", "adjusted_operating_margin", "load_factor"}
AIRCRAFT = {"deliveries", "backlog", "fleet_size", "owned_aircraft", "managed_aircraft", "aircraft_on_order",
            "a320neo_fleet", "a321neo_order_size", "a330neo_fleet", "aircraft_deliveries"}
SCALE = {"million": 1_000_000, "million passengers": 1_000_000, "million ASK": 1_000_000, "million RPK": 1_000_000}
AIRCRAFT_MAKERS = {"airbus": "Airbus", "boeing": "Boeing", "embraer": "Embraer"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def is_public_link(url):
    return isinstance(url, str) and urlsplit(url).scheme == "https" and bool(urlsplit(url).hostname)


def source(url, title, locator=""):
    if not is_public_link(url):
        raise ValueError(f"Expected a public source URL: {url!r}")
    return {"url": url, "title": title, "locator": locator or ""}


def organization(slug, name, category, **metadata):
    return {"id": slug, "name": name, "category": category, **metadata,
            "observations": [], "sources": [], "plans": []}


def unit_for(metric):
    if metric in MONEY:
        return "currency"
    if metric in PERCENT:
        return "percent"
    if metric in AIRCRAFT:
        return "aircraft"
    return {"passengers": "passengers", "capacity_ask": "ASK", "traffic_rpk": "RPK"}[metric]


def add(org, metric, start, end, period, value, currency, evidence, scope, series,
        bench=None, definition=None, priority=0, family=None):
    unit = unit_for(metric)
    if not isfinite(value) or not scope or not is_public_link(evidence.get("url")):
        raise ValueError((org["id"], metric, end, value, scope, evidence))
    if start and date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError(f"Backwards period for {org['id']}: {start}–{end}")
    if unit == "currency" and (not currency or len(currency) != 3):
        raise ValueError(f"Currency missing for {org['id']} {metric}")
    org["observations"].append({
        "metric": metric, "value": value, "unit": unit, "currency": currency if unit == "currency" else None,
        "start": start, "end": end, "period": period, "scope": scope, "series": series, "bench": bench,
        "definition": definition, "source": evidence, "priority": priority,
    })
    if family:
        org["observations"][-1]["family"] = family


def airlines(db):
    orgs = {}
    for row in db.execute("SELECT * FROM airline_roster ORDER BY slug"):
        card = json.loads(row["card_json"])
        org = organization(row["slug"], row["name"], "airlines", region=row["region"], model=row["business_model"])
        org["sources"] = [source(candidate["url"], candidate.get("hint") or row["name"])
                          for candidate in card["source_candidates"] if is_public_link(candidate["url"])]
        orgs[org["id"]] = org
    for row in db.execute("""
        SELECT p.roster_slug,p.period_start,p.period_end,p.months,p.label,p.scope,p.series, p.source_url AS report_url,
               m.metric,m.value,m.unit,m.currency,m.definition,m.basis,m.source_url,m.detail_json
        FROM airline_periods p JOIN airline_metrics m ON m.period_id=p.id
        WHERE p.roster_slug IS NOT NULL AND p.period_end >= '2023-01-01'
        ORDER BY p.roster_slug,p.period_end,p.id,m.metric
    """):
        detail = json.loads(row["detail_json"])
        metric = row["metric"]
        scope = row["scope"] or orgs[row["roster_slug"]]["name"]
        if metric not in AIRLINE_METRICS or not is_public_link(row["source_url"]) or row["value"] is None:
            continue
        if metric in MONEY and (not row["currency"] or row["unit"] != "million"):
            continue
        period = {12: "year", 3: "quarter", 6: "half", 9: "ytd"}.get(row["months"], "snapshot")
        # An inferred last-year total should not silently enter a benchmark.
        basis = (row["basis"] or "").lower()
        if any(token in basis for token in ("estimate", "estimated", "extrapolat", "оценка", "приблизитель")):
            continue
        evidence = source(row["source_url"], detail.get("form") or row["label"], detail.get("locator"))
        official_finance = row["series"] in {"verified", "primary_extract"}
        group_finance = official_finance and "consolidated" in scope.lower()
        bench = "airline-group" if group_finance and metric in MONEY | {"operating_margin"} else None
        add(orgs[row["roster_slug"]], metric, row["period_start"], row["period_end"], period,
            row["value"] * SCALE.get(row["unit"], 1), row["currency"], evidence, scope, scope, bench,
            row["definition"], priority=2 if row["series"] == "primary_extract" else 1)
    history = [*read(HISTORY / "airlines-history.json"), *read(HISTORY / "airlines-expanded-history.json")]
    for row in history:
        slug = row["slug"]
        values = row["values"]
        definitions = row["metric_definitions"]
        mapping = {metric: ("operating_profit" if metric == "operating_income" else metric) for metric in values}
        if values["revenue"] > 0:
            values["operating_margin"] = 100 * values["operating_income"] / values["revenue"]
            mapping["operating_margin"] = "operating_margin"
        for raw_key, key in mapping.items():
            doc_key = "operating_income" if raw_key == "operating_margin" else raw_key
            document = next(d for d in row["documents"] if doc_key in d["metrics"])
            if key == "load_factor":
                bench = "passenger-distance-load" if slug == "delta-air-lines" else "seat-count-load"
            elif key == "passengers":
                bench = "passenger-bookings"
            else:
                bench = "airline-group"
            add(orgs[slug], key, row["fiscal_year_start"], row["fiscal_year_end"], "year", values[raw_key],
                row["currency"], source(document["url"], document["label"], document["evidence"]),
                row["scope"], slug, bench, definitions.get(raw_key) or ("Operating profit / revenue × 100" if key == "operating_margin" else None), priority=5)
    return orgs


def manufacturers(db):
    orgs = {slug: organization(slug, name, "manufacturers") for slug, name in AIRCRAFT_MAKERS.items()}
    for row in db.execute("""
        SELECT * FROM manufacturer_actuals
        WHERE metric IN ('deliveries','backlog') AND unit='aircraft'
        ORDER BY manufacturer,period_end,metric,scope
    """):
        slug = row["manufacturer"].lower()
        if slug == "embraer" and not row["scope"].startswith("Embraer Commercial Aviation"):
            continue
        add(orgs[slug], row["metric"], row["period_start"], row["period_end"], row["period_kind"],
            row["value"], None, source(row["source_url"], row["manufacturer"], row["source_locator"]),
            row["scope"], slug, family=None if row["family"] == "total" else row["family"])
    for row in db.execute("SELECT * FROM manufacturer_plans ORDER BY issued_at DESC, manufacturer, family, metric"):
        detail = json.loads(row["detail_json"])
        orgs[row["manufacturer"].lower()]["plans"].append({
            "metric": row["metric"], "family": row["family"], "issued": row["issued_at"],
            "end": row["target_period_end"], "value": row["value"], "low": row["value_low"],
            "high": row["value_high"], "unit": row["unit"], "qualification": row["qualification"],
            "scope": row["scope"], "source": source(row["source_url"], row["manufacturer"], row["source_locator"]),
            "approximate": bool(detail.get("approximate")),
        })
    for row in read(HISTORY / "manufacturers-history.json"):
        slug = row["slug"]
        org = orgs[slug]
        for metric, value in row["values"].items():
            evidence = row.get("metric_sources", {}).get(metric, row["source"])
            benchmark = "reported-commercial-deliveries" if metric == "deliveries" else None
            add(org, metric, row["start"], row["end"], "year", value, None, evidence,
                row["scope"], slug, benchmark, priority=5)
        for guidance in row.get("guidance", []):
            org["plans"].append({
                **guidance, "metric": "delivery_guidance", "family": "total", "end": row["end"],
                "scope": row["scope"], "unit": "aircraft", "value": None,
            })
    return orgs


def other_organizations():
    data = read(HISTORY / "lessors-mro-history.json")
    orgs = {row["slug"]: organization(row["slug"], row["name"], row["category"], scope=row["scope"])
            for row in data["organizations"]}
    for row in data["observations"]:
        for metric, value in row["values"].items():
            evidence = row.get("metric_sources", {}).get(metric, row["source"])
            add(orgs[row["slug"]], metric, row["start"], row["end"], "year", value, row.get("currency"), evidence,
                row["scope"], row["scope_key"], row.get("benchmark_groups", {}).get(metric), priority=5)
    return orgs


def select_observations(orgs, as_of):
    """Choose a preferred primary source for each indicator and reporting period."""
    for org in orgs.values():
        groups = defaultdict(list)
        for observation in org["observations"]:
            if observation["end"] > as_of:
                raise ValueError(f"Future observation for {org['id']}: {observation['end']}")
            key = (observation["metric"], observation["end"], observation["period"], observation.get("family"))
            groups[key].append(observation)
        rows = [max(group, key=lambda row: row["priority"]) for group in groups.values()]
        for row in rows:
            del row["priority"]
            if row["period"] == "year" and row["start"]:
                days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days + 1
                if not 350 <= days <= 380:
                    row["period"] = "snapshot"
        org["observations"] = sorted(rows, key=lambda row: (row["end"], row["period"], row["metric"]), reverse=True)
        org["plans"].sort(key=lambda row: (row["issued"], row["metric"], row["family"]), reverse=True)
    return sorted(orgs.values(), key=lambda org: (org["category"], org["name"].casefold()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    with sqlite3.connect(f"{args.database.resolve().as_uri()}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        as_of = db.execute("SELECT value FROM metadata WHERE key='as_of'").fetchone()[0]
        orgs = {**airlines(db), **manufacturers(db), **other_organizations()}
    organizations = select_observations(orgs, as_of)
    # Keep a stable line per organization so updates produce readable diffs.
    def encode(item):
        return json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    rows = ",\n".join(f"  {encode(org)}" for org in organizations)
    content = f'{{"schema":1,"asOf":{encode(as_of)},"organizations":[\n{rows}\n]}}\n'
    args.output.write_text(content, encoding="utf-8")
    print(f'{len(organizations)} organizations, {sum(len(org["observations"]) for org in organizations)} observations')


if __name__ == "__main__":
    main()
