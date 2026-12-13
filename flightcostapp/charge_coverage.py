"""Полнота пяти базовых услуг за оборот. Все суммы до деления на два рейса."""
from __future__ import annotations

from itertools import product
from math import fsum

from .charge_components import ESTIMATABLE_CODES
from .charges import Rule, TIME_BASES, evaluate

MONTH_DAYS = (31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
CORE = ("landing", "passenger", "security", "parking", "prm")
assert set(CORE) == ESTIMATABLE_CODES


def regular_operation(scenario):
    return (scenario.get("carrier_type", "passenger") == "passenger"
            and not scenario.get("return_technical") and not scenario.get("ferry")
            and scenario.get("revenue_landing", True) is True
            and not scenario.get("cargo_kg"))


def operating_defaults(ap, rules, uses, scenario, width):
    """Плановый публичный сценарий. Контракт не выводится из кода авиакомпании."""
    if not regular_operation(scenario):
        return {}
    values = {"carrier_type": "passenger", "revenue_landing": True, "ferry": False}
    if "body_class" in uses and width:
        # В каталоге габариты узких до 4,10 м, широких от 5,03 м.
        # Для промежуточного или неизвестного габарита требуется явная категория.
        if 0 < width <= 4.1:
            values["body_class"] = "narrow"
        elif width >= 5:
            values["body_class"] = "wide"
    if ap["country"] == "US" and any(
            r.code == "landing" and r.when.get("fee_status") == "non_signatory" for r in rules):
        values["fee_status"] = "non_signatory"
    if ap["icao"] == "KLAX":
        # Публичный сценарий без разрешения, у терминального перрона.
        values.update(landing_permit="non_permitted", terminal_apron=True)
    return {k: v for k, v in values.items() if k in uses and k not in scenario}


def landing_options(rules, ctx, assumptions, fx):
    """Только опубликованные варианты посадки при прочих равных условиях."""
    domains = {"fee_status": ("non_signatory", "signatory"),
               "terminal_apron": (False, True),
               "landing_permit": ("non_permitted", "permitted")}
    keys = [k for k in domains if k in assumptions]
    if not keys:
        return []
    landing = [r for r in rules if r.code == "landing"]
    result = []
    for case in product(*(domains[k] for k in keys)):
        params = dict(zip(keys, case))
        report = {}
        amounts = evaluate(landing, {**ctx, **params}, report=report, fx=fx)
        if "landing" in report["calculated_codes"] and "landing" not in report["partial_codes"]:
            result.append({"conditions": params, "eur": amounts.get("landing", 0.0)})
    return result if len(result) > 1 else []


def season_groups(rules, unpriced):
    """Группы с одинаковыми условиями по месяцу, включая область оценок."""
    tests = [Rule("mask", "per_turnaround", 0, when={"month": when["month"]})
             for when in [*(r.when for r in rules), *(e.get("when") or {} for e in unpriced)]
             if "month" in when]
    if not tests:
        return []
    groups = {}
    for month in range(1, 13):
        mask = tuple(rule.matches({"month": month}) for rule in tests)
        groups.setdefault(mask, []).append(month)
    return list(groups.values())


def _complete(report, lines, rule_codes, excluded, ticket, budgets, regular):
    calculated = set(report["calculated_codes"])
    requested = {e["code"] for e in report["unpriced"] if e.get("estimate")}
    # Отдельный налог, плата за слот или только посадочная шкала не
    # подтверждают покрытие услуг по обслуживанию пассажиров.
    no_package = not ({"passenger", "security"} & (calculated | rule_codes | excluded | ticket))
    no_basis = not ({"landing", "passenger", "security"} & (calculated | excluded | ticket))
    extra = {}
    coverage = {}
    for code in CORE:
        inputs = report["missing_by_code"].get(code, [])
        value = None
        if code in calculated:
            value = lines.get(code, 0.0)
            if code in report["partial_codes"]:
                status, reason = "partial", "incomplete"
            elif code == "parking" and not value and report.get("unknown_duration"):
                status, reason, value, inputs = "missing", "missing_input", None, ["park_h"]
            else:
                status, reason = ("tariff" if value else "zero"), "published"
        elif code in ticket or code in excluded:
            status, reason = "excluded", "ticket" if code in ticket else "not_applicable"
        elif (code in requested or
              (regular and (
                  no_basis or no_package or
                  (code in ("landing", "passenger", "security") and
                   (inputs or code in report["lost_codes"] or code not in rule_codes))))):
            status = "estimate"
            reason = "missing_input" if inputs else "regional" if code in requested else "no_rate"
            value = extra[code] = budgets()[code]
        else:
            status = "missing"
            reason = "missing_input" if inputs else "scope" if code in rule_codes else "no_rate"
        row = dict(status=status, reason=reason, eur=value)
        if inputs:
            row["inputs"] = inputs
        coverage[code] = row
    report["coverage"] = coverage
    return extra


def price_airport(rules, ctx, *, fx, unpriced, excluded, ticket, budgets, regular, park_given):
    """Один месяц или средний рейс по типовым 365,25 дня. Сначала применяем
    условия, минимумы и замены, затем взвешиваем начисления и оценки отдельно."""
    # Международный тариф не заполняет пробел по внутренним рейсам и наоборот.
    # Другие условия (например, льгота по времени) сами по себе не повод
    # подменять отсутствие начисления оценкой.
    rule_codes = {rule.code for rule in rules if "flight" not in rule.when or
                  Rule("mask", "per_turnaround", 0, when={"flight": rule.when["flight"]}).matches(ctx)}

    def price(context):
        detail = {}
        lines = evaluate(rules, context, report=detail, fx=fx, unpriced=unpriced,
                         not_applicable=excluded,
                         unknown_estimate_inputs=() if park_given else ("park_h",))
        if not park_given and context.get("park_h") == 0 and "parking" in detail["calculated_codes"]:
            detail["unknown_duration"] = any(
                r.code == "parking" and r.base in TIME_BASES and r.matches(context) for r in rules)
        extra = _complete(detail, lines, rule_codes, excluded, ticket, budgets,
                          regular and context.get("pax_type", "local") == "local")
        return lines, detail, extra

    groups = season_groups(rules, unpriced) if ctx["month"] is None else []
    if not groups:
        return price(ctx)

    samples = []
    for months in groups:
        lines, report, estimates = price({**ctx, "month": months[0]})
        days = sum(MONTH_DAYS[m - 1] for m in months)
        samples.append((months, days, lines, report, estimates))

    def combine(index):
        return {key: fsum(s[1] * s[index].get(key, 0.0) for s in samples) / sum(MONTH_DAYS)
                for key in sorted({k for s in samples for k in s[index]})}

    lines, estimates = combine(2), combine(4)
    detail = dict(samples[0][3])
    for key in ("priced_codes", "calculated_codes", "lost_codes", "partial_codes",
                "missing_input", "missing_data", "missing_derived", "currencies"):
        detail[key] = sorted({v for s in samples for v in s[3][key]})
    detail["missing_by_code"] = {code: sorted({v for s in samples
        for v in s[3]["missing_by_code"].get(code, [])})
        for code in sorted({k for s in samples for k in s[3]["missing_by_code"]})}
    detail["unpriced"] = []
    for _, _, _, info, _ in samples:
        for entry in info["unpriced"]:
            if entry not in detail["unpriced"]:
                detail["unpriced"].append(entry)
    detail["coverage"] = {}
    for code in CORE:
        rows = [s[3]["coverage"][code] for s in samples]
        statuses = {row["status"] for row in rows}
        row = rows[0].copy()
        if len(statuses) > 1:
            row.update(status="tariff" if statuses <= {"tariff", "zero"} else "partial",
                       reason="seasonal")
        if any(part["eur"] is not None for part in rows):
            row["eur"] = lines.get(code, 0.0) + estimates.get(code, 0.0)
        if any("inputs" in part for part in rows):
            row["inputs"] = sorted({k for part in rows for k in part.get("inputs", [])})
        detail["coverage"][code] = row
    totals = [sum(l.values()) + sum(e.values()) for _, _, l, _, e in samples]
    detail["seasonal"] = dict(min_eur=min(totals), max_eur=max(totals),
                             mean_eur=sum(lines.values()) + sum(estimates.values()),
                             periods=[dict(months=m, days=d, eur=v, lines={k:x for k,x in l.items()
                                          if not k.startswith("_")}, estimates=e)
                                      for (m, d, l, _, e), v in zip(samples, totals)])
    return lines, detail, estimates
