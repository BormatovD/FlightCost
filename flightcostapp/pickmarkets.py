"""Shortlist network destinations from the shared market evidence."""

from datetime import date

from . import network, traffic


def _reference(store, as_of):
    """Airport codes and directions with a usable observed direct EUR fare."""
    version = (as_of, store._version())
    cached = getattr(store, "_pickmarkets_reference", None)
    if cached is not None and cached[0] == version:
        return cached[1:]

    airports = {icao for _, icao in store._airport_icao_pairs(as_of)}
    fares = {}
    for key, row in store.current("market_fare", as_of).items():
        pair, _, band_and_kind = key.partition("/")
        band, _, kind = band_and_kind.partition("/")
        if band not in network.FARE_BANDS or kind != "direct":
            continue
        currency = (row["currency"] or row["unit"] or "").upper()
        if currency != "EUR" or not row["value"] or row["value"] <= 0:
            continue
        origin, _, destination = pair.partition("-")
        if origin in airports and destination in airports and origin != destination:
            # Set bits since one direction can have several purchase windows.
            fares.setdefault(origin, {})[destination] = fares.get(origin, {}).get(destination, 0) | 1
            fares.setdefault(destination, {})[origin] = fares.get(destination, {}).get(origin, 0) | 2
    store._pickmarkets_reference = (version, airports, fares)
    return airports, fares


def destinations(store, base_icao, limit=12):
    """Return markets ranked by two-way data coverage and then annualized flow.

    With limit=None include the entire observed market. The caller holds the lock for a shared Store, as for other Store reads.
    `pax` refers to both directions and uses the network's monthly market
    flow times 12. `estimate` marks flow inferred from observed schedules.
    """
    base = base_icao.strip().upper()
    if (limit is not None and limit <= 0) or len(base) != 4 or not base.isascii() or not base.isalpha():
        return []
    as_of = date.today().isoformat()
    airports, fares = _reference(store, as_of)
    if base not in airports:
        return []
    base_fares = fares.get(base, {})
    markets = {}
    for pair, rows in traffic._pair_index(store, as_of).items():
        a, _, b = pair.partition("-")
        if base not in (a, b):
            continue
        other = b if a == base else a
        if other == base or other not in airports:
            continue
        flow = traffic.published(store, base, other, as_of)
        if flow and flow["pax_month"] > 0:
            published = not flow.get("city") and any(row[2] not in traffic.UNVERIFIED for row in rows)
            markets[other] = _market(other, flow["pax_month"] * 12, base_fares, published=published)

    complete = [m for m in markets.values() if m["published"] and m["fare_directions"] == 2]
    if limit is not None and len(complete) >= limit:
        return sorted(complete, key=_rank)[:limit]

    frequencies, _ = network.observed_frequency(store, as_of)
    frequency_by_destination = {}
    for pair, frequency in frequencies.items():
        a, _, b = pair.partition("-")
        if base not in (a, b):
            continue
        other = b if a == base else a
        if other in airports and other != base and frequency > 0:
            frequency_by_destination[other] = frequency_by_destination.get(other, 0.0) + frequency
    for other in (base_fares.keys() | frequency_by_destination.keys()) - markets.keys():
        # City-level series, where available, follow the same fallback as
        # traffic.pair_flow, once observations establish this airport pair.
        flow = traffic.published(store, base, other, as_of)
        if flow and flow["pax_month"] > 0:
            market = _market(other, flow["pax_month"] * 12, base_fares)
        elif frequency := frequency_by_destination.get(other):
            seats, _ = traffic.obs_seats(store, base, other, as_of)
            pax = frequency * network.WEEKS_PER_MONTH * (seats or network.MARKET_SEATS) * network.MARKET_LF * 12
            market = _market(other, pax, base_fares, estimate=True)
        else:
            market = _market(other, None, base_fares)
        markets[other] = market
    return sorted(markets.values(), key=_rank)[:limit]


def _market(icao, pax, fares, *, published=False, estimate=False):
    return {
        "icao": icao,
        "pax": pax,
        "published": bool(published),
        "estimate": estimate,
        "fare_directions": fares.get(icao, 0).bit_count(),
    }


def _rank(market):
    directions = market["fare_directions"]
    complete = market["published"] and directions == 2
    return (not complete, -(market["pax"] or 0), -directions, market["icao"])
