"""One base, one aircraft type per plan. Pareto DP over annual block hours."""
from __future__ import annotations

import math
from bisect import bisect_right
from . import network as net, netfares, netfrequency
from .pickcache import unpack

WEEKS = 12 * net.WEEKS_PER_MONTH
MAX_STATES = 6000
CHECK_CAP = 1.25
HOUR_EPSILON = 1e-7


def optimize(groups, unit, maximum, score="v"):
    """At equal or lower hours keep only plans with strictly higher contribution.

    Choices in a group are mutually exclusive. Keeping the unchanged state
    implements frequency zero. Traceback stores just the selected lines.
    """
    cap = maximum * unit

    def aircraft(hours):
        return max(1, math.ceil((hours - 1e-7) / unit))

    states, approximate = _frontier(groups, cap, score, aircraft)

    # Both hours and contribution strictly increase on this frontier.
    # The last state in each bucket is its best schedule. Where no change
    # occurs, more aircraft would only add nonnegative lease costs. Keep
    # the specified upper bound as a comparison even when it adds no flying.
    paths = {aircraft(h): path for h, _, path in states if path}
    if paths:
        paths[maximum] = states[-1][2]
    return {n: _lines(path, score) for n, path in paths.items()}, approximate


def _frontier(groups, cap, score, aircraft=None, states=None):
    if states is None:
        states = [(0., 0., ())]
    approximate = False
    # Profitable, short options first. An ordering only, no route cut-off.
    groups = sorted(groups, key=lambda g: -max(o[score]/o["h"] for o in g))
    for group in groups:
        nxt = states.copy()
        for option in group:
            dh, dv = option["h"], option[score]
            for h, v, path in states:
                if h + dh > cap + HOUR_EPSILON:
                    break
                nxt.append((h + dh, v + dv, (option, path)))
        nxt.sort(key=lambda x: (x[0], -x[1]))
        states = []
        best = -math.inf
        for state in nxt:
            if state[1] > best:
                states.append(state)
                best = state[1]
        if len(states) > MAX_STATES:
            approximate = True
            last = len(states) - 1
            keep = {i * last // (MAX_STATES - 1) for i in range(MAX_STATES)}
            # Preserve the last affordable choice for each fleet size in
            # one pass. Very small hours per aircraft can create as many
            # distinct sizes as states, so bound this extra sample too.
            ends = {aircraft(h): i for i, (h, _, _) in enumerate(states)} if aircraft else {}
            if len(ends) <= MAX_STATES:
                keep.update(ends.values())
            states = [states[i] for i in sorted(keep)]

    return states, approximate


def _lines(path, score="v"):
    lines = []
    while path:
        line, path = path
        lines.append(line)
    return sorted(lines, key=lambda l: (-l[score], l["key"]))


def choices(p, cfg, max_hours, estimated, stress=None, exact=None, competition=None):
    legs = p.legs
    cv = net.pair_conv(p.market_pax_month, cfg["conv"])
    margin = sum(net._net_rev(l, cfg["mult"] * cv) - l.per_pax_eur for l in legs)
    # Paid averages have already been divided by cv in netfares.apply.
    # Do not discount them when testing a smaller markup on quoted minima.
    check_cv = cv if all(l.fare_kind == "paid" for l in legs) else min(cv, CHECK_CAP)
    reduction = sum(l.fare_eur for l in legs if l.fare_kind != "paid") * (cv - check_cv)
    check_margin = margin - reduction * cfg["mult"] * (1 - net.DIST_RATE)
    if stress is None:
        stress = netfares.apply(p, {}, cfg["conv"])
    stress_margin = sum(stress) * cfg["mult"] * cv * (1-net.DIST_RATE) - sum(l.per_pax_eur for l in legs)
    fixed = sum(l.fixed_eur for l in legs)
    hours = sum(l.block_h for l in legs)
    observations = [l.comp_week for l in legs if l.comp_week is not None]
    comp = sum(observations) / len(observations) if observations else 0
    kind, source = competition or netfrequency.apply(p, {})
    best, safe_best, check_best, items = 0., 0., 0., []
    frequencies = (exact,) if exact is not None else range(cfg["min"], cfg["maxFreq"] + 1)
    for f in frequencies:
        m = f * WEEKS
        if m * hours > max_hours + HOUR_EPSILON:
            break
        want = min(cfg["pax"], p.market_pax_month * 12 * min(cfg["share"]/100, f/(f+comp)) / (2*m))
        pax = min(want, *(net._pax(l, cfg["lf"]/100) for l in legs))
        v = m * (margin * pax - fixed)
        # A lower frequency with >= contribution always uses fewer hours.
        stress_v = m * (stress_margin * pax - fixed)
        check_v = m * (check_margin * pax - fixed)
        if exact is None and v <= best and stress_v <= safe_best and check_v <= check_best:
            continue
        best = max(v, best)
        safe_best = max(stress_v, safe_best)
        check_best = max(check_v, check_best)
        items.append(dict(key=p.key, k=p.b, f=f, h=m*hours, v=v, pax=pax, want=want,
                          checkV=check_v, checkConv=check_cv, via=p.via, detourKm=p.detour_km, stressFares=stress, stressV=stress_v,
                          fares=[l.fare_eur for l in legs], seatsPerFlight=sum(l.seats for l in legs)/2,
                          fareKinds=[l.fare_kind for l in legs],
                          marketEstimated=p.market_kind in ("adsb", "model"),
                          risk=margin * m * pax * .1, estimated=estimated, comp=comp if observations else None, conv=cv,
                          compKind=kind, compSrc=source,
                          marketPax=p.market_pax_month*12, marketSrc=p.market_src,
                          fareSrc=[l.fare_src for l in legs], avgFare=sum(l.fare_eur for l in legs)/2,
                          legs=[vars(l) for l in legs]))
    return items


def _row(ac, n, lease, source, kind, lines, seats=None):
    annual_lease = 12 * n * lease
    return dict(ac=ac, n=n, seats=lines[0]["legs"][0]["seats"] if lines else seats,
                lease=lease, leaseSrc=source, h=sum(l["h"] for l in lines),
                f=sum(l["f"] for l in lines), v=sum(l["v"] for l in lines)-annual_lease,
                checkV=sum(l["checkV"] for l in lines)-annual_lease,
                stressV=sum(l["stressV"] for l in lines)-annual_lease,
                risk=sum(l["risk"] for l in lines), kind=kind, why=None, lines=lines,
                F={l["key"]: l["f"] for l in lines})


def _fixed(ac, cfg, unit, lease, source, seats, exact, groups, excluded):
    initial = cfg.get("initial", {})
    mode = cfg["mode"]
    rows = []
    approximate = False

    def skip(kind, code, why, key=None):
        excluded.append(dict(ac=ac, key=key or cfg.get("base", ""), kind=kind, code=code, why=why))

    def required(keys, kind, cap):
        missing = [key for key in keys if key not in exact]
        if missing:
            issues = {entry["key"]: entry for entry in excluded if "kind" not in entry}
            for key in missing:
                issue = issues.get(key)
                if issue:
                    skip(kind, issue["code"], issue["why"], key)
                else:
                    skip(kind, "data", "Нет расчёта для заданной линии", key)
            return None
        lines = [exact[key] for key in keys]
        if sum(l["h"] for l in lines) > cap + HOUR_EPSILON:
            skip(kind, "hours", "Не хватает налёта для выполнения заданных частот")
            return None
        return lines

    if mode == "type":
        if not initial:
            skip("type", "data", "Нет заданных линий")
            return rows, excluded, approximate
        lines = required(initial, "type", math.inf)
        if lines is None:
            return rows, excluded, approximate
        short = [l["key"] for l in lines if l["pax"] < l["want"] - 1e-7]
        if short:
            for key in short:
                skip("type", "capacity", "Мало кресел для заданного спроса", key)
        else:
            n = max(1, math.ceil((sum(l["h"] for l in lines) - HOUR_EPSILON) / unit))
            rows.append(_row(ac, n, lease, source, "type", lines))
        return rows, excluded, approximate

    if lease is None or not math.isfinite(lease) or lease < 0:
        skip(mode, "fleet", "Нет ставки лизинга")
        return rows, excluded, approximate

    n = cfg["max"]
    locks = set(cfg.get("locks", ()))
    cap = n * unit
    viable = [[l for l in group if l["v"] > 0] for group in groups]
    viable = [group for group in viable if group]
    signatures = set()

    def add(kind, lines):
        row = _row(ac, n, lease, source, kind, lines, seats)
        signature = tuple(sorted(row["F"].items()))
        if kind in ("original", "unlocked") or signature not in signatures:
            rows.append(row)
            signatures.add(signature)

    locked = required([key for key in initial if key in locks], "best", cap)
    if locked is not None:
        remaining = max(0., cap - sum(l["h"] for l in locked))
        existing, added = [], []
        for group in viable:
            key = group[0]["key"]
            if key not in locks:
                (existing if key in initial else added).append(group)
        current, limited = _frontier(existing, remaining, "v")
        best, best_limited = _frontier(added, remaining, "v", states=current)
        approximate = limited or best_limited
        add("best", locked + _lines(best[-1][2]))

        # With one new route, find its best complement on the existing-only frontier.
        one = current[-1]
        for group in added:
            for line in group:
                budget = remaining - line["h"]
                pos = bisect_right(current, budget + HOUR_EPSILON, key=lambda x: x[0])
                if pos:
                    h, v, path = current[pos-1]
                    candidate = (h + line["h"], v + line["v"], (line, path))
                    if (candidate[1], -candidate[0]) > (one[1], -one[0]):
                        one = candidate
        add("one", locked + _lines(one[2]))
        add("existing", locked + _lines(current[-1][2]))
    original = required(initial, "original", cap)
    if original is not None:
        add("original", original)
    if locks:
        unlocked, limited = _frontier(viable, cap, "v")
        approximate |= limited
        add("unlocked", _lines(unlocked[-1][2]))
    return rows, excluded, approximate


def solve_checked(ac, blobs, cfg, inputs):
    """Reuse feasible frequencies and prices, including options absent from the winning plans."""
    checks = []
    rows, excluded, limited = solve(ac, blobs, cfg, inputs, checks=checks)
    winner = min(checks, key=lambda r: (-r["checkV"], r["n"]), default=None)
    plan = None
    if winner and winner["lines"]:
        plan = {k: winner[k] for k in ("ac", "n", "h", "f", "lease", "F")}
        plan.update(v=winner["checkV"], lines=[
            dict(key=l["key"], f=l["f"], v=l["checkV"], conv=l["checkConv"])
            for l in winner["lines"]])
    return rows, excluded, limited, plan


def solve(ac, blobs, cfg, inputs, *, checks=None):
    costs = inputs["costs"] if ac == cfg["ac"] else {}
    unit = cfg["hours"] * (1 - cfg["reserve"]/100)
    max_hours = cfg["max"] * unit
    groups, excluded = [], []
    lease = source = None
    fixed_mode = cfg.get("mode") in ("fleet", "type")
    initial = cfg.get("initial", {}) if fixed_mode else {}
    exact = {}
    seats = None
    for blob in blobs:
        p, fleet = unpack(blob)
        if cfg.get("mode") == "type" and p.key not in initial:
            continue
        def skip(code, why):
            excluded.append(dict(ac=ac, key=p.key, code=code, why=why))
        if p.status != "ok":
            why = " · ".join(str(r.get("text", "")) for r in p.reasons) or p.status
            # The network's legacy range bucket also includes no_model /
            # no_anchor refusals. Keep their real cause for the analyst.
            unavailable = any(t in why for t in (f"расход {ac} не привязан", f"расход {ac} не посчитать"))
            missing = any(r.get("missing_boundaries") for r in p.reasons)
            skip("boundaries" if missing else "data" if unavailable else p.status, why)
            continue
        if not fleet or fleet.get("lease_eur_month") is None:
            skip("fleet", "Нет ставки лизинга")
            continue
        lease = costs.get("lease", fleet["lease_eur_month"])
        source = "input" if "lease" in costs else str(fleet["lease_prov"])
        if not math.isfinite(lease) or lease < 0:
            skip("fleet", "Неизвестная ставка лизинга")
            continue
        net.apply_inputs([p], inputs["fares"], inputs["market"])
        stress = netfares.apply(p, inputs.get("profiles", {}), cfg["conv"])
        frequencies = inputs.get("frequencies", {})
        competition = netfrequency.apply(p, frequencies)
        if ("maint_fh" in costs or "maint_fc" in costs):
            if fleet["maint_fh"] is None or fleet["maint_fc"] is None:
                skip("fleet", "Нет исходной ставки ТОиР")
                continue
            fh, fc = (costs.get(k, fleet[k])-fleet[k] for k in ("maint_fh", "maint_fc"))
            p.legs = [net._shift(l, fh*l.block_h+fc) for l in p.legs]
        if (len(p.legs) != 2 or p.market_pax_month is None or p.market_pax_month < 0 or
                (not fixed_mode and not p.market_pax_month) or
                any(not l.fare_eur or l.fare_eur < 0 or l.block_h <= 0 or l.seats <= 0 or
                    l.max_pax <= 0 for l in p.legs)):
            skip("data", "Нет спроса, цены или данных о рейсе")
            continue
        # Apply the price requirement independently of market and frequency estimates.
        if (p.key not in initial and cfg.get("noFormulaFares") and
                any(l.fare_kind in netfares.ESTIMATED for l in p.legs)):
            skip("fare", "Есть расчётный тариф хотя бы в одну сторону")
            continue
        if (p.key not in initial and cfg.get("evidence") == "observed" and p.market_kind != "input"
                and (p.market_kind != "published" or not frequencies.get(p.key, {}).get("airport", False))):
            skip("estimate", "Нет численного ряда по паре аэропортов")
            continue
        estimated = (competition[0] != "observed" or p.market_kind not in ("published", "input") or
                     (p.market_kind != "input" and p.b in inputs["unverified"]) or
                     any(l.fare_kind in netfares.ESTIMATED or l.comp_week is None for l in p.legs))
        if estimated and not cfg["estimated"] and p.key not in initial:
            skip("estimate", "Оценочный поток, тариф или неполные данные о конкурентах")
            continue
        if fixed_mode and seats is None:
            seats = p.legs[0].seats
        if p.key in initial:
            exact[p.key], = choices(p, cfg, math.inf, estimated, stress, exact=initial[p.key], competition=competition)
        if cfg.get("mode") == "type":
            continue
        if sum(l.block_h for l in p.legs) * WEEKS * cfg["min"] > max_hours + 1e-7:
            skip("hours", "Не хватает налёта для минимальной частоты")
            continue
        options = choices(p, cfg, max_hours, estimated, stress, competition=competition)
        if options:
            groups.append(options)
        elif p.key not in initial:
            skip("loss", "Нет частоты с положительным вкладом в пределах налёта")
    changed = checks is not None and any(
        l["checkV"] != l["v"] for group in groups for l in group)
    if fixed_mode:
        rows, excluded, limited = _fixed(ac, cfg, unit, lease, source, seats, exact, groups, excluded)
        if checks is not None and rows and rows[0]["kind"] in ("type", "best"):
            checks.append(rows[0])
            if changed and cfg["mode"] == "fleet":
                # Keep the original locks, aircraft count, and hours. Only the objective changes.
                alt, _, trimmed = _fixed(ac, cfg, unit, lease, source, seats, exact,
                    [[dict(l, v=l["checkV"]) for l in group] for group in groups], [])
                limited |= trimmed
                checks.extend(r for r in alt if r["kind"] == "best")
        return rows, excluded, limited
    rows = []
    approximate = False
    objectives = [("base", "v")]
    if cfg.get("resilience"):
        objectives.append(("robust", "stressV"))
    if changed:
        objectives.append(("check", "checkV"))
    for kind, score in objectives:
        viable = [[l for l in group if l[score] > 0] for group in groups]
        plans, limited = optimize([g for g in viable if g], unit, cfg["max"], score)
        approximate |= limited
        for n, lines in plans.items():
            row = _row(ac, n, lease, source, kind, lines)
            if kind != "check":
                rows.append(row)
            if checks is not None and row["checkV"] + 12*n*lease > 0:
                checks.append(row)
    return rows, excluded, approximate
