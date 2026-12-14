"""References attributable to the aircraft and inputs in a fleet report."""

# Each prefix identifies a citation in availability.yaml. ICAO codes describe
# which aircraft the citation supports, including genuine family references.
# Keep separate codes for models sharing a market entry, such as MAX 9 / MAX 10.
_REVIEW_CITATIONS = {
    "narrowbody": (
        ("A320 A20N B738 B38M", "IBA, «Aircraft values stay resilient"),
        ("A20N B38M", "IBA, «Aircraft values & lease rates: September 2024»"),
        ("A20N B38M", "Simple Flying, «How much does a 737 MAX cost"),
        ("B38M", "Boeing 737 MAX — Wikipedia"),
        ("MS21 MC21", "www1.ru, 13.11.2025"),
        ("MS21 MC21", "Интерфакс, 03.09.2026"),
        ("MS21 MC21", "Forbes/«Известия»"),
        ("C919", "Leeham News, 01.09.2026"),
    ),
    "mom": (
        ("A21N", "Cirium/Ascend, «How will airlines maximise value"),
        ("A21N", "IBA, «Aircraft values & lease rates» (09.2024)"),
        ("B3XM", "Simple Flying, 08.2026"),
        ("T204 TU214", "ATO.ru, 07.2026"),
        ("T204 TU214", "«Бизнес Online», 12.09.2026"),
        ("T204 TU214", "«Авиация России», 06.2026"),
        ("B752", "Delta/United fleet plans"),
    ),
    "regional_jets": (
        ("BCS3 E295 E190", "IBA / Avitrader, 07.04.2025"),
        ("BCS3 E295", "Simple Flying, 07.09.2026"),
        ("BCS1 BCS3", "Airbus A220 — Wikipedia"),
        ("E290 E295", "Embraer 6-K"),
        ("SU95 SJ100", "«Авиация России», 06.2026"),
        ("SU95 SJ100", "EastRussia, 2025"),
        ("AJ27 C909 ARJ21", "ch-aviation, 11.2024"),
    ),
    "turboprops": (
        ("DH8D Q400", "De Havilland Canada"),
        ("AT76", "ATR, ATR 72-600 Factsheet"),
        ("I114 IL114", "Росавиация, карта данных сертификата"),
        ("I114 IL114", "Минпромторг / Интерфакс"),
        ("I114 IL114", "ТАСС / metalinfo.ru"),
        ("AT76 DH8D Q400", "FlightGlobal, 18.02.2026"),
        ("DH8D Q400", "IBA, 03.2025"),
    ),
    "narrowbody_more": (
        ("B37M", "Boeing, «U.S. FAA certifies"),
        ("B37M", "AirlineRatings, «The Boeing 737 MAX 7"),
        ("A19N", "Wikipedia, «List of Airbus A320neo family"),
        ("A319 A19N", "Wikipedia, «Airbus A319»"),
        ("B737", "Acumen, «Market Insight: 737-700"),
        ("B737", "ISTAT, «Appraisal: Boeing 737-700"),
        ("A318", "Air Data News, «Air France pushes Airbus A318"),
        ("B737", "Boltflight, «Southwest Airlines’ Boeing 737-700"),
        ("B733 B734 B735", "Aerospace Global News, «Air Peace to retire"),
        ("B734", "AerCap, «Cargo Fact Sheet"),
    ),
    "widebody_airbus": (
        ("A332 A333 A359", "IBA, «Aircraft values & lease rates» / Aircraft Interiors International"),
        ("A333 A359", "IBA, «New generation widebody lease rates"),
        ("A332 A359", "Forecast International, «Airbus and Boeing November 2025 Production Rates"),
        ("A359", "The Fly / TipRanks"),
        ("A388", "Aerocorner, «Airlines still flying A380"),
        ("A388", "AFM, «Emirates to grow active A380 fleet"),
        ("A332 A343 A388", "eplaneAI, «Lufthansa Group to retire six aircraft types"),
        ("A306", "Cargo Facts (март 2025)"),
        ("A359", "Emirates, пресс-релиз"),
        ("A332 A333", "Aircraft Value News (2022)"),
    ),
    "widebody_legacy": (
        ("B744", "IBA / Air Cargo News"),
        ("B763", "Aircraft Interiors International, «Aircraft market monitor"),
        ("B763", "Destination / Air Data News"),
        ("B763", "STAT Times, «Boeing to shift 767F line"),
        ("MD11", "WTOP/AP, «UPS retires fleet of MD-11"),
        ("MD11", "STAT Times, «MD-11F grounding"),
        ("MD11", "ch-aviation, «FedEx sees $175mn"),
        ("MD11", "WDRB/WAVE3, «FedEx says MD-11"),
        ("B744 B748", "The Flying Engineer, «Boeing 747-400F"),
        ("A124", "1.ru (www1.ru), «Ан-124 Руслан"),
        ("B744 B748", "Flightradar24, «How to track"),
    ),
    "widebody_boeing": (
        ("B77L B77W", "Boeing, «777-200LR/-300ER/-Freighter"),
        ("B772 B773", "Boeing, «777-200/-200ER/-300"),
        ("B788 B789", "Boeing, «787 Airplane Characteristics"),
        ("B77W", "Wikipedia, «List of Boeing 777 orders and deliveries"),
        ("B788 B789", "Wikipedia, «List of Boeing 787 orders and deliveries"),
        ("B77W", "Boltflight, «Pakistan International Airlines"),
        ("B788 B789", "Forecast International, «787 Instability"),
        ("B788 B789", "CAPA, «Boeing continuing to target"),
        ("B77W", "IBA / Runway Girl Network, «Boeing 777X delays surge"),
        ("B77W B789", "IBA, «Aircraft values & lease rates: September 2024»"),
        ("B789", "AirAdvisor (по IBA/Cirium), «Boeing Aircraft Prices"),
        ("B788 B789", "Aircraft Interiors International / IBA (18 августа 2025)"),
        ("B77W", "ACMIWorld, «Aircraft lease rates"),
        ("B772 B773 B77L B77W", "KN Aviation, «Boeing 777 specs"),
    ),
    "regional_small": (
        ("CRJ2 CRJ9", "Wikipedia, «Bombardier CRJ»"),
        ("CRJ2 CRJ9 E145 E170 E75L", "Wikipedia, «Bombardier CRJ100/200»"),
        ("CRJ2", "Airline Geeks, «United Extends CRJ-200s"),
        ("CRJ9", "Airline Geeks, «SkyWest Purchases"),
        ("CRJ9", "Airline Geeks, «Mesa, United End"),
        ("CRJ9 E170", "TrueNoord, «Regional Jet Market Report"),
        ("E75L", "Cirium/Ascend, «The Resurgence"),
        ("E75L", "ch-aviation, «Embraer pauses"),
        ("E75L", "AirInsight, «Embraer Hits Record Q2"),
        ("E75L", "Aviation Week, «Embraer's 175"),
        ("E75L", "AerFin, «High utilisation"),
    ),
    "bizjets": (
        ("GL5T", "Duncan Aviation, «The current aftermarket"),
        ("GL5T", "AvBuyer, «Global 5000 price guide"),
        ("GLF5 GLF6", "GlobalAir.com, «Gulfstream G650 vs G550"),
        ("GLF6", "GlobalAir.com, «Gulfstream stopped building"),
        ("GLF6", "Wikipedia, «Gulfstream G650/G700/G800"),
        ("GLF5", "Wikipedia, «Gulfstream G550»"),
        ("GLF5 GL5T", "Jetcraft, «Gulfstream G550 Overview"),
        ("GL5T", "AeroCorner, «Bombardier Global 5000"),
        ("C25A C525", "Jetcraft, «Cessna Citation CJ2"),
        ("C25A C525", "Wikipedia, «Cessna 525 / CitationJet"),
        ("C525 C56X C550", "GlobalAir.com, «Citation CJ1+"),
        ("C550 C56X", "Wikipedia, «Cessna Citation II»"),
        ("C56X", "Aviation Week, «Aircraft Overview: Citation 560XL"),
        ("C56X", "AircraftCostCalculator, «Citation XLS Gen2"),
        ("LJ45", "Wikipedia, «Learjet 45»"),
        ("PC24", "Wikipedia, «Pilatus PC-24»"),
        ("PC24", "AirData News, «Pilatus delivers"),
    ),
}

# Show the use of context and proxies where an underlying publication addresses
# a different aircraft. Qualifiers go through the renderer's translation helper.
_AVAILABILITY_CONTEXT = {
    ("A332", "IBA, «Aircraft values & lease rates» / Aircraft Interiors International"):
        "данные по A330-300 для оценки цены и ставки A330-200",
    ("A332", "Forecast International, «Airbus and Boeing November 2025 Production Rates"):
        "темп производства преемника A330neo",
    ("B3XM", "Simple Flying, 08.2026"):
        "сертификация и поставки MAX 10",
}


def availability_references(aircraft: dict, translate=lambda label: label) -> list[str]:
    """Return citations for this selected aircraft from its stored market review."""
    availability = aircraft.get("availability") or {}
    icao = str(aircraft.get("icao") or "").upper()
    if icao.startswith("USER:"):
        icao = availability.get("key") or icao
    citations = _REVIEW_CITATIONS.get(availability.get("review"), ())
    selected = []
    for source in availability.get("sources") or ():
        for codes, prefix in citations:
            if icao in codes.split() and source.startswith(prefix):
                # Strip the combined review's notes about other models, while
                # keeping the bibliographic reference and any relevant qualifier.
                title = source.split(" — ", 1)[0].replace("; ", " · ")
                context = _AVAILABILITY_CONTEXT.get((icao, prefix))
                selected.append(f"{title} · {translate(context)}" if context else title)
                break
    return list(dict.fromkeys(selected))


def lease_references(aircraft: dict) -> list[dict]:
    """Return publications used to set this aircraft's monthly rate."""
    obs = aircraft.get("lease_observation") or {}
    if not obs.get("applied") or not aircraft.get("icao") or obs.get("icao") != aircraft["icao"]:
        return []
    references = []
    seen = set()
    for source in obs.get("sources") or (obs,):
        raw_url = source.get("source") or ""
        label = source.get("publisher") or raw_url
        if not label:
            continue
        url = raw_url if raw_url.startswith(("https://", "http://")) else None
        month = source.get("month")
        if month:
            label = f"{label} ({month})"
        key = (label, url)
        if key not in seen:
            references.append({"label": label, "url": url})
            seen.add(key)
    return references
