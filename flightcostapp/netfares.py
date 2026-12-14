"""Annual network prices. Apply to a fresh copy of the cost cache after user inputs."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import hashlib
from itertools import groupby
import json
import math
from statistics import median, quantiles

from . import fare_model, fx, network

# Scenario discounts, not confidence bounds. Keep volume, costs and frequency fixed.
DISCOUNT = {"paid": .10, "input": .10, "market": .10, "sparse": .20,
            "paired": .25, "formula": .30}
ESTIMATED = {"paired", "formula"}
ANNUAL = "annual_v1"


def _quotes(store, as_of):
    """Use only published EUR bands that passed the aggregator's quality checks."""
    key = (store._version(), as_of)
    cached = getattr(store, "_network_quotes", None)
    if cached and cached[0] == key:
        return cached[1]
    quotes = {}
    for pair, inputs, bands in _direct_bands(store.db, store.current("market_fare", as_of)):
        summary = None if _complete(bands) else _saved_annual(inputs)
        quotes[pair] = summary if summary is not None else _summarize(bands)
    result = quotes, fare_model._coords(store)
    store._network_quotes = (key, result)
    return result


def _direct_bands(db, facts):
    active = {}
    for k, row in facts.items():
        parts = k.split("/")
        if (len(parts) == 3 and parts[2] == "direct" and parts[1] in network.FARE_BANDS
                and (row["currency"] or row["unit"]) == "EUR" and (row["value"] or 0) > 0):
            active[k] = row
    # Bound memory to the observations of one airport pair. The index supplies key order.
    rows = db.execute(
        "SELECT key, observed_at, note, value FROM observations "
        "WHERE kind='fare_min_daily' AND unit='EUR' AND value>0 AND key LIKE '%/direct' ORDER BY key")
    samples = iter(groupby(rows, key=lambda r: r[0]))
    current, group = next(samples, (None, ()))
    for pair, keys in groupby(sorted(active), key=lambda k: k.partition("/")[0]):
        inputs, bands = [], {}
        for k in keys:
            while current is not None and current < k:
                current, group = next(samples, (None, ()))
            row = active[k]
            meta = json.loads(row["value_text"] or "{}")
            inputs.append((row, meta))
            sample = [(dep, seen, value) for _, dep, seen, value in group
                      if seen and len(seen) == 10 and seen <= row["valid_from"]] if current == k else []
            if meta.get("daily_min"):
                days = {}
                for dep, seen, value in sample:
                    if dep not in days or (value, seen) < days[dep]:
                        days[dep] = (value, seen)
                sample = [(dep, seen, value) for dep, (value, seen) in days.items()]
            if (len(sample) != meta.get("n_days") or not sample or
                    abs(median(x[2] for x in sample) - row["value"]) > .01):
                sample = []
            bands[k.split("/")[1]] = (row["value"], meta, sample)
        yield pair, inputs, bands


def _complete(bands):
    return all(sample for _, _, sample in bands.values())


def _band_digest(inputs):
    data = [(r["key"], r["valid_from"], r["value"], r["unit"], r["currency"], r["source_id"],
             {k: v for k, v in meta.items() if k != ANNUAL}) for r, meta in inputs]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _saved_annual(inputs):
    _, meta = inputs[0]
    saved = meta.get(ANNUAL)
    if not isinstance(saved, dict) or saved.get("bands") != _band_digest(inputs):
        return None
    quote = saved.get("quote")
    if not isinstance(quote, dict) or set(quote) != {"center", "sparse", "spread", "src"}:
        return None
    if (type(quote["center"]) not in (int, float) or not math.isfinite(quote["center"])
            or quote["center"] <= 0 or type(quote["sparse"]) is not bool
            or type(quote["spread"]) not in (int, float) or not 0 <= quote["spread"] <= 1
            or not isinstance(quote["src"], str)):
        return None
    return quote


def annual_metadata(db, facts):
    """Returns fact ID and updated metadata for each direction with complete support."""
    for _, inputs, bands in _direct_bands(db, facts):
        if _complete(bands):
            row, meta = inputs[0]
            saved = dict(bands=_band_digest(inputs), quote=_summarize(bands))
            if saved != meta.get(ANNUAL):
                yield row["id"], json.dumps(dict(meta, **{ANNUAL: saved}), sort_keys=True)


def _summarize(bands):
    # A departure seen through multiple windows gets one vote. Where only
    # published summaries survive, pool band medians and flag missing coverage.
    days = defaultdict(list)
    seen = set()
    for _, _, sample in bands.values():
        for dep, collected, price in sample:
            days[dep].append(price)
            seen.add(collected)
    if _complete(bands):
        values = [median(v) for v in days.values()]
        center = median(values)
        lower = quantiles(values, n=4, method="inclusive")[0] if len(values) > 1 else center
        quarters = len({(int(d[5:7])-1)//3 for d in days})
        dates = len(days)
    else:
        center = median(v for v, _, _ in bands.values())
        lower = median(m.get("p25") or v for v, m, _ in bands.values())
        dates = max(m.get("n_days", 0) for _, m, _ in bands.values())
        quarters = 0
        seen.clear()
    # These coverage cutoffs affect the downside only. Quoted dates from
    # one collection are not independent samples of a whole year.
    sparse = dates < 20 or len(seen) < 3 or quarters < 3 or len(bands) < 2
    detail = ", ".join(f"{b}={v:g} ({m.get('n_days', '?')})" for b, (v, m, _) in sorted(bands.items()))
    coverage = f"{min(seen)}…{max(seen)}" if len(seen)>1 else next(iter(seen), "—")
    src = (f"Aviasales · {dates} дат · сборов {len(seen)} ({coverage}) · кварталов {quarters} · "
           f"{detail} · P50 {center:.2f}, P25 {lower:.2f} EUR")
    if any(m.get("fx") == "USD/EUR@checked_date" for _, m, _ in bands.values()):
        src += " · архив USD → EUR по курсу на дату сбора"
    return dict(center=center, sparse=sparse, spread=max(0., 1-lower/center), src=src)


def _paid(store, a, b, as_of):
    # DB1C aggregates are pooled airport pairs, not directional. DOT city
    # markets and connecting tickets are deliberately not interchangeable.
    pair = "-".join(sorted((a, b)))
    end = date.fromisoformat(as_of)
    monthly = defaultdict(dict)
    for key, value, unit in store.db.execute(
            "SELECT key, value, unit FROM facts WHERE domain='fare_paid' "
            "AND key>=? AND key<? AND valid_from<=? AND (valid_to IS NULL OR valid_to>?) "
            "AND value>0 ORDER BY valid_from, created_at", (pair+"/", pair+"0", as_of, as_of)):
        parts = key.split("/")
        if len(parts) != 4 or parts[2] != "direct" or (parts[3], unit) not in (
                ("mean", "USD"), ("pax", "pax")):
            continue
        period = parts[1]
        if len(period) != 7 or not period.replace("-", "").isdigit():
            continue
        age = (end.year-int(period[:4]))*12 + end.month-int(period[5:])
        if 1 <= age <= 18:
            monthly[period][parts[3]] = value
    periods = sorted(k for k, v in monthly.items() if len(v) == 2)[-12:]
    if len(periods) < 3:
        return None
    rate, _ = fx.resolve(store, "USD", as_of)
    if not rate or rate <= 0:
        return None
    count = sum(monthly[k]["pax"] for k in periods)
    usd = sum(monthly[k]["mean"]*monthly[k]["pax"] for k in periods)/count
    src = (f"BTS DB1C · {pair} · {periods[0]}…{periods[-1]} ({len(periods)} мес.) · "
           f"{count:g} пасс. · {usd:.2f} USD / {rate:g} = {usd/rate:.2f} EUR · "
           "оба направления, средний чек до сценарного множителя")
    return dict(price=usd/rate, kind="paid", src=src, spread=0.)


def observed(quote, prior):
    if not quote:
        return None
    price, spread = quote["center"], quote["spread"]
    src = quote["src"]
    if quote["sparse"] and prior:
        # A low regional reference can widen the stress case, never inflate
        # the observed price or make a thin route look safer.
        spread = max(spread, 1-prior/price)
        src += f" · ориентир региона {prior:.2f} EUR"
    return dict(kind="sparse" if quote["sparse"] else "market", price=price,
                spread=spread, src=src)


def profiles(store, routes, as_of):
    """Build once per search, shared by every aircraft. Keys are IATA legs."""
    quotes, xy = _quotes(store, as_of)
    result = {}
    for a, b, oi, di in routes:
        keys = (f"{a}-{b}", f"{b}-{a}")
        paid = _paid(store, a, b, as_of)
        if paid:
            result.update(dict.fromkeys(keys, paid))
            continue
        fwd, rev = quotes.get(f"{oi}-{di}"), quotes.get(f"{di}-{oi}")
        if not (fwd or rev):
            continue  # preserve the cached formula when neither side has data
        prior = None
        if oi in xy and di in xy:
            prior, _ = fare_model.estimate(store, oi, di, fare_model._km(xy[oi], xy[di]), as_of)
        sides = [observed(fwd, prior), observed(rev, prior)]
        for i, key in enumerate(keys):
            other = sides[1-i]
            result[key] = sides[i] or dict(other, kind="paired",
                src=f"Нет прямых наблюдений · по {keys[1-i]} · {other['src']}")
    return result


def apply(pair, table, conv):
    stress = []
    for leg in pair.legs:
        profile = table.get(f"{leg.origin}-{leg.destination}")
        if profile:
            leg.market_fare_src = profile["src"]
            leg.market_fare_eur = profile["price"]
            if profile["kind"] == "paid":
                # simulate() multiplies all leg prices by the pair conversion.
                # Remove it here, once, so paid means never get uplifted twice.
                leg.market_fare_eur /= network.pair_conv(pair.market_pax_month, conv)
            if leg.fare_kind == "input":
                profile = None
            else:
                leg.fare_kind = profile["kind"]
                leg.fare_src = leg.market_fare_src
                leg.fare_eur = leg.market_fare_eur
        spread = profile["spread"] if profile else 0
        cut = min(.50, max(DISCOUNT.get(leg.fare_kind, .30), spread))
        stress.append((leg.fare_eur or 0)*(1-cut))
    return stress
