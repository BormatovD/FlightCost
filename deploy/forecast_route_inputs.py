"""Resolve frozen route-model endpoints and replay FlightCost's net fare reference."""

import csv
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean

from forecast_edition import file_hash


FARE_MODULE = "research/demand-2026-11/forecast-page/regional_fares.py"
CAA_CROSSWALK = "research/demand-2026-11/forecast-page/global_route_caa_airports.csv"
AIRPORTS = "data/codes/iata-icao.csv"
# From the project fare methodology (lease_network_inputs.USD_PER_EUR).
USD_PER_EUR = 1.16

# CAA's city_panel in outputs/forecast-global-calibration/markets/caa_check.py
# defines the members. The codes are from the project's route-city-airport-map.csv.
CAA_CITIES = {
    ("AE", "ABU DHABI"): ("AUH", "AZI AUH"), ("AE", "DUBAI"): ("DXB", "DXB DWC"),
    ("FR", "PARIS"): ("PAR", "CDG LBG ORY"), ("GB", "LONDON"): ("LON", "LCY LGW LHR LTN SEN STN"),
    ("IT", "MILAN"): ("MIL", "LIN MXP"), ("IT", "ROME"): ("ROM", "CIA FCO"),
    ("SE", "STOCKHOLM"): ("STO", "ARN BMA NYO"), ("TR", "ISTANBUL"): ("IST", "ISL IST SAW"),
}
# Remaining CAA reporting-airport labels in the issue, checked against the
# atlas route-airports.csv.gz and the country in the original CAA panel.
CAA_AIRPORTS = {
    "AU": {"SYDNEY": "SYD"}, "BG": {"SOFIA": "SOF"}, "CH": {"GENEVA": "GVA", "ZURICH": "ZRH"},
    "CY": {"LARNACA": "LCA"}, "CZ": {"PRAGUE": "PRG"}, "DK": {"COPENHAGEN": "CPH"},
    "EG": {"CAIRO": "CAI", "HURGHADA": "HRG", "SHARM EL SHEIKH (OPHIRA)": "SSH"},
    "ES": {"ALICANTE": "ALC", "BARCELONA": "BCN", "MADRID": "MAD", "MALAGA": "AGP", "PALMA DE MALLORCA": "PMI",
           "TENERIFE (SURREINA SOFIA)": "TFS"},
    "ET": {"ADDIS ABABA": "ADD"}, "GR": {"ATHENS": "ATH"}, "HU": {"BUDAPEST": "BUD"},
    "IE": {"DUBLIN": "DUB"}, "IL": {"TEL AVIV": "TLV"}, "IT": {"VENICE": "VCE"},
    "KE": {"NAIROBI": "NBO"}, "KZ": {"AKTAU": "SCO", "ALMATY": "ALA"},
    "MA": {"AGADIR (AL MASSIRA)": "AGA", "MARRAKESH": "RAK"}, "MD": {"CHISINAU INTERNATIONAL": "RMO"},
    "MT": {"MALTA": "MLA"}, "NL": {"AMSTERDAM": "AMS"}, "NO": {"OSLO (GARDERMOEN)": "OSL"},
    "PL": {"GDANSK": "GDN", "KATOWICE": "KTW", "KRAKOW": "KRK", "WARSAW (CHOPIN)": "WAW"},
    "PT": {"FARO": "FAO", "LISBON": "LIS"}, "RO": {"BUCHAREST (OTOPENI)": "OTP"}, "RW": {"KIGALI": "KGL"},
    "TM": {"ASHKHABAD": "ASB"}, "TN": {"ENFIDHA - HAMMAMET INTL": "NBE"},
    "TR": {"ANTALYA": "AYT", "DALAMAN": "DLM"}, "UZ": {"TASHKENT": "TAS"},
}
# MLIT reporting names checked with outputs/world-airline-study/national-observed.csv.
MLIT_AIRPORTS = {
    "中部": "RJGG", "大阪": "RJOO", "関西": "RJBB", "宮崎": "RJFM", "広島": "RJOA", "成田": "RJAA", "新千歳": "RJCC",
    "松山": "RJOM", "熊本": "RJFT", "福岡": "RJFF", "羽田": "RJTT", "那覇": "ROAH", "長崎": "RJFU", "鹿児島": "RJFK",
}


@dataclass(frozen=True)
class Endpoint:
    code: str | None = None
    kind: str | None = None
    airports: tuple = ()


class RouteInputs:
    def __init__(self, project: Path):
        sys.path.insert(0, str((project / FARE_MODULE).parent))
        import regional_fares as model

        self.model = model
        self.fares = model.build_fares(project)
        self.sources = {
            model.DB1C: "BTS DB1C", model.ANAC_DOMESTIC: "ANAC", model.ANAC_INTERNATIONAL: "ANAC",
            model.US_CURVE: "BTS DB1C", model.BR_CURVE: "ANAC", model.CHINA: "Air China", model.JAPAN: "ANA",
            model.THAILAND: "Thai Airways", model.INDIA: "IndiGo", model.EUROPE: "Ryanair / easyJet",
            model.CENTRAL_US: "Copa", model.SOUTH_AFRICA: "Haarhoff", model.GLOBAL: "IATA / ICAO",
        }
        self.airports = defaultdict(set)
        for airport in self.fares.airports.values():
            if airport.lat is not None and airport.lon is not None:
                self.airports[airport.country, airport.icao].add(airport)
                if airport.iata:
                    self.airports[airport.country, airport.iata].add(airport)
        self.fallback = defaultdict(set)
        with (project / AIRPORTS).open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                if not all(row[key] for key in ("icao", "iata", "latitude", "longitude")):
                    continue
                airport = model.Airport(row["icao"], row["iata"], row["country_code"], float(row["latitude"]),
                                        float(row["longitude"]))
                for code in (airport.icao, airport.iata):
                    self.fallback[airport.country, code].add(airport)
        with (project / CAA_CROSSWALK).open(encoding="utf-8-sig", newline="") as handle:
            self.caa = {(row["country"], row["reporting_label"]): row["iata"] for row in csv.DictReader(handle)}
        self.hashes = {Path(path).name: file_hash(project / path) for path in (FARE_MODULE, CAA_CROSSWALK, AIRPORTS)}

    def airport(self, country, code):
        key = (country, code)
        candidates = self.airports.get(key, ())
        if len(candidates) == 1:
            return next(iter(candidates))
        # Some airport identifiers have aliases. Use the project's curated code if unambiguous.
        fallback = self.fallback.get(key, ())
        if len(fallback) == 1:
            entry = next(iter(fallback))
            return self.fares.airports.get(entry.icao, entry)
        return None

    def endpoint(self, provider, key, label, country):
        if provider == "CAA":
            city = CAA_CITIES.get((country, label))
            if city:
                code, members = city
                airports = tuple(self.airport(country, member) for member in members.split())
                return Endpoint(code, "city", airports if all(airports) else ())
            code = self.caa.get((country, label)) or CAA_AIRPORTS.get(country, {}).get(label)
            kind = "iata"
        elif provider == "BTS":
            code, kind = label, "iata"
        elif provider == "MLIT":
            code, kind = MLIT_AIRPORTS.get(label), "icao"
        else:
            code, kind = key.rsplit(":", 1)[-1], "icao"
        if not code:
            return Endpoint()
        airport = self.airport(country, code)
        if airport and airport.iata:
            return Endpoint(airport.iata, "iata", (airport,))
        return Endpoint(code, kind, (airport,) if airport else ())

    def price(self, ends, countries):
        a, b = ends
        if not a.airports or not b.airports:
            return None
        km = fmean(self.model.gc_km(origin, dest) for origin in a.airports for dest in b.airports)
        if not math.isfinite(km) or km <= 0:
            return None
        # Do not let an airport-specific sales record stand in for a CAA city group.
        first, last = (self.model.Airport("", "", country) if end.kind == "city" else end.airports[0]
                       for end, country in zip(ends, countries, strict=True))
        fare = self.model.fare_for_pair(self.fares, first, last, km)
        return {"usd": fare.net_eur * USD_PER_EUR, "method": fare.tier, "source": self.sources[fare.source],
                "period": fare.period, "url": fare.source_url, "scope": "city" if "city" in (a.kind, b.kind) else "airport"}

    def route(self, pair, names, countries, provider):
        ends = tuple(self.endpoint(provider, key, label, country)
                     for key, label, country in zip(pair, names, countries, strict=True))
        return {"codes": [[end.code, end.kind] if end.code else None for end in ends],
                "fare": self.price(ends, countries)}
