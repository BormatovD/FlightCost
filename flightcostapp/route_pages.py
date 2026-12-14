"""Public route examples rendered from dated FlightCost scenarios."""

import json
from math import fsum, isfinite
from pathlib import Path
from urllib.parse import urlencode

import yaml

from . import arena_aircraft_example, seo
from .fx import DISPLAY_CURRENCIES
from .probe import PROBE_PARAM, PROBE_VALUE
from .research import MONTHS, asset_file, find, human_date, sitemap_ready

ROOT = seo.ROUTES_PATH
SNAPSHOT = yaml.safe_load(Path(__file__).with_name("route_cases.yaml").read_text(encoding="utf-8"))
CASES = SNAPSHOT["routes"]
PATHS = tuple(f"{ROOT}/{slug}" for slug in CASES)

RU_MONTHS = "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
ROUTE_STYLE = """<style>
.route-currency{display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin:12px 0}
.route-currency span{color:var(--dim);margin-right:4px}
.route-currency button{font:inherit;color:var(--ink);background:var(--panel);border:1px solid var(--line);
  border-radius:6px;padding:4px 10px;min-height:36px;cursor:pointer}
.route-currency button:hover,.route-currency button[aria-pressed=true]{border-color:var(--accent);background:var(--select)}
@media (max-width: 540px){.route-kpis .kpi:last-child{grid-column:1/-1}}
</style>"""

COPY = {
    "ru": {
        "heading": "Себестоимость рейса {pair}",
        "description": ("Расчёт одного рейса {codes} на {aircraft}. Затраты по статьям, "
                        "безубыточный тариф, допущения и ссылка на калькулятор FlightCost."),
        "scenario": "{aircraft} · {load}% загрузки · {passengers} пассажиров · {seats} кресел",
        "inputs": "Модельный месяц — {month}. Расстояние {distance} км, блок-время {hours} ч. Снимок от {date}.",
        "kpis": ("Себестоимость рейса", "Безубыточный тариф на пассажира", "CASK"),
        "currency": "Валюта",
        "breakdown": "Затраты на одно плечо",
        "columns": ("Статья", "Откуда взято"),
        "repeat": "Повторить расчёт",
        "repeat_note": ("Откроется тот же маршрут, самолёт, загрузка, месяц и валюта. "
                        "Калькулятор использует данные на дату нового расчёта."),
        "examples": "Готовые расчёты маршрутов",
        "assumptions": "Источники и допущения",
        "basis_note": "Оценки и типовые ставки составляют около {share}% суммы.",
        "exchange": "{source} за {date} · 1 EUR = {rate} {currency}.",
        "exchange_sources": {"ecb": "Курс ЕЦБ", "cbr": "Курс Банка России"},
        "method": "Как FlightCost считает себестоимость",
        "fee_notes": {
            "estimated": "Сборы рассчитаны по оценочной модели — {airports}.",
            "partial": "В исходном сценарии учтена часть сборов — {airports}.",
            "missing": "Сборы {airports} в этом сценарии не начислены. Себестоимость и тариф показаны по неполной смете.",
        },
        "traffic": "Пассажиропоток",
        "passenger_scope": {
            "cities": "{count} пассажиров между городами в обоих направлениях, {period}. "
                      "Источник учитывает городской рынок, включая другие аэропорты, если они обслуживали эту пару.",
            "airports": "{count} пассажиров между указанными аэропортами в обоих направлениях, {period}.",
        },
        "approx": "Около {count} млн",
        "seat_km": "кресло-км",
    },
    "en": {
        "heading": "{pair} airline route cost calculator",
        "description": ("Model one {codes} flight on a {aircraft}. See the operating cost breakdown, "
                        "break-even fare, assumptions and editable FlightCost calculation."),
        "scenario": "{aircraft} · {load}% load factor · {passengers} of {seats} seats filled",
        "inputs": "Model month {month}. Distance {distance} km, block time {hours} h. Snapshot from {date}.",
        "kpis": ("Modelled flight cost", "Break-even fare per passenger", "CASK"),
        "currency": "Currency",
        "breakdown": "One-way flight cost breakdown",
        "columns": ("Cost item", "Basis"),
        "repeat": "Repeat the calculation",
        "repeat_note": ("Opens the same route, aircraft, load factor, month and currency. "
                        "The calculator uses the data available when you run it."),
        "examples": "Worked route calculations",
        "assumptions": "Sources and assumptions",
        "basis_note": "Estimates and default rates account for about {share}% of the total.",
        "exchange": "{source} on {date} · 1 EUR = {rate} {currency}.",
        "exchange_sources": {"ecb": "ECB rate", "cbr": "Bank of Russia rate"},
        "method": "How FlightCost calculates operating costs",
        "fee_notes": {
            "estimated": "Airport charges are estimated for {airports}.",
            "partial": "The preset includes only some charges at {airports}.",
            "missing": "Airport charges at {airports} are excluded from this preset. The flight cost and fare use a partial cost estimate.",
        },
        "traffic": "Passenger traffic",
        "passenger_scope": {
            "cities": "{count} passengers between the cities in both directions, {period}. "
                      "The data covers the city market, including any other airports serving it.",
            "airports": "{count} passengers between the named airports in both directions, {period}.",
        },
        "approx": "About {count} million",
        "seat_km": "seat-km",
    },
    "de": {
        "heading": "Flugkostenrechner für {pair}",
        "description": ("Berechnen Sie einen Flug {codes} mit dem Typ {aircraft}. FlightCost zeigt "
                        "Betriebskosten, kostendeckenden Tarif und Annahmen mit einem Link zum Rechner."),
        "scenario": "{aircraft} · {load} % Sitzplatzauslastung · {passengers} von {seats} Sitzen belegt",
        "inputs": "Modellmonat {month}. Entfernung {distance} km, Blockzeit {hours} Std. Stand {date}.",
        "kpis": ("Berechnete Flugkosten", "Kostendeckender Tarif pro Passagier", "CASK"),
        "currency": "Währung",
        "breakdown": "Kosten eines einzelnen Fluges",
        "columns": ("Kostenposition", "Grundlage"),
        "repeat": "Berechnung wiederholen",
        "repeat_note": ("Der Rechner übernimmt Strecke, Flugzeug, Auslastung, Monat und Währung. "
                        "Er verwendet die zum Zeitpunkt der Berechnung verfügbaren Daten."),
        "examples": "Berechnete Beispielstrecken",
        "assumptions": "Quellen und Annahmen",
        "basis_note": "Schätzungen und Standardwerte machen rund {share} % der Gesamtkosten aus.",
        "exchange": "{source} vom {date} · 1 EUR = {rate} {currency}.",
        "exchange_sources": {"ecb": "EZB-Kurs", "cbr": "Kurs der Zentralbank Russlands"},
        "method": "So berechnet FlightCost die Betriebskosten",
        "fee_notes": {
            "estimated": "Die Flughafengebühren für {airports} sind geschätzt.",
            "partial": "Die Voreinstellung enthält nur einen Teil der Gebühren in {airports}.",
            "missing": "Die Flughafengebühren in {airports} fehlen in diesem Szenario. Flugkosten und Tarif beruhen auf einer unvollständigen Schätzung.",
        },
        "traffic": "Passagieraufkommen",
        "passenger_scope": {
            "cities": "{count} Passagiere zwischen den Städten in beiden Richtungen, {period}. "
                      "Die Statistik erfasst den Städtemarkt einschließlich weiterer bedienter Flughäfen.",
            "airports": "{count} Passagiere zwischen den genannten Flughäfen in beiden Richtungen, {period}.",
        },
        "approx": "Rund {count} Millionen",
        "seat_km": "Sitz-km",
    },
}

ITEMS = {
    "fuel": ("Топливо", "Fuel", "Treibstoff"),
    "airport_charges": ("Аэропортовые сборы", "Airport charges", "Flughafengebühren"),
    "crew": ("Экипаж", "Crew", "Besatzung"),
    "ownership": ("Владение самолётом", "Aircraft ownership", "Flugzeughaltung"),
    "maintenance": ("ТОиР", "Maintenance", "Wartung"),
    "enroute": ("Маршрутная аэронавигация", "En-route navigation", "Flugsicherung auf der Strecke"),
    "terminal": ("Терминальная аэронавигация", "Terminal navigation", "Flugsicherung am Flughafen"),
    "distribution": ("Дистрибуция и продажи", "Distribution and sales", "Vertrieb und Verkauf"),
    "ground_handling": ("Наземное обслуживание", "Ground handling", "Bodenabfertigung"),
}
BASIS = {
    "source": ("Источник", "Source", "Quelle"),
    "derived": ("Расчёт", "Modelled", "Berechnet"),
    "default": ("Типовая оценка", "Default estimate", "Standardschätzung"),
}


def route_name(case: dict, lang: str) -> str:
    return (" — " if lang == "ru" else "–").join(case["cities"][lang])


def calc_links(lang: str) -> str:
    links = "".join(
        f'<li><a href="/{lang}{ROOT}/{slug}">{seo.esc(route_name(case, lang))}</a></li>'
        for slug, case in CASES.items()
    )
    return f'<details class="more"><summary>{seo.esc(COPY[lang]["examples"])}</summary><ul>{links}</ul></details>'


WORKED_EXAMPLE = {
    "ru": ("Пример FRA–BCN", "{aircraft} · загрузка {load}% · {date}",
           ("Себестоимость", "Тариф безубыточности"), "Источники", "Пересчёт по текущим данным."),
    "en": ("FRA–BCN example", "{aircraft} · {load}% load factor · {date}",
           ("Flight cost", "Break-even fare"), "Sources", "Uses current data."),
    "de": ("Beispiel FRA–BCN", "{aircraft} · {load} % Auslastung · {date}",
           ("Flugkosten", "Kostendeckender Tarif"), "Quellen", "Nutzt aktuelle Daten."),
}


def calc_worked_example(lang: str, *, probe: bool = False, show_snapshot: bool = True) -> str:
    slug = "fra-bcn-a320"
    case = find(slug)
    if not case or not sitemap_ready(case):
        return ""
    heading, context, labels, sources, note = WORKED_EXAMPLE[lang]
    case_link = f'<a href="/{lang}/research/{slug}">{seo.esc(sources)}</a>'
    article = f'<a href="/{lang}/research/{slug}">{seo.esc(heading)}</a>'
    if not show_snapshot:
        return f'<p class="lede">{article}</p>'
    fallback = f'<p class="lede calc-example">{article}</p>'
    asset = asset_file(slug, "calculation.json")
    if not asset:
        return fallback
    try:
        snapshot = json.loads(asset[0].read_text(encoding="utf-8"))
        scenario = snapshot["scenario"]
        aircraft = scenario["aircraft"]
        load = round(scenario["load_factor"] * 100)
        month = scenario["month"]
        inputs = {"o": scenario["origin"], "d": scenario["destination"], "ac": aircraft,
                  "load": load, "month": month, "cur": "EUR"}
        dated_context = context.format(aircraft=aircraft, load=load, date=human_date(scenario["as_of"], lang))
        values = (float(snapshot["cost_total_eur"]), float(snapshot["breakeven_fare_eur"]))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return fallback
    if not (40 <= load <= 100 and isinstance(month, int) and 1 <= month <= 12
            and all(isfinite(value) and value >= 0 for value in values)):
        return fallback
    if probe:
        inputs[PROBE_PARAM] = PROBE_VALUE
    calc_href = seo.esc(f"/{lang}/calc?{urlencode(inputs)}")
    metrics = "".join(
        f'<div><dt aria-label="{seo.esc(full_label)}" title="{seo.esc(full_label)}">'
        f'{seo.esc(label)}</dt><dd>{seo.num(value, lang, 0)} EUR</dd></div>'
        for label, full_label, value in zip(labels, COPY[lang]["kpis"][:2], values, strict=True)
    )
    return (f'<section class="calc-example" aria-labelledby="calc-example-title">'
            f'<details><summary id="calc-example-title">{seo.esc(heading)} · {seo.esc(human_date(scenario["as_of"], lang))}</summary><p>{seo.esc(dated_context)}</p>'
            f'<dl>{metrics}</dl>'
            f'<a class="btn" target="_blank" rel="noopener" href="{calc_href}">{seo.esc(COPY[lang]["repeat"])} · FRA–BCN ↗</a>'
            f'<p class="calc-example-note">{seo.esc(note)} {case_link}</p></details></section>')


def _month(month: int, lang: str) -> str:
    return (RU_MONTHS if lang == "ru" else MONTHS[lang])[month - 1]


def _traffic_html(traffic: dict, lang: str) -> str:
    text = COPY[lang]
    period = traffic["period"]
    if len(period) == 7:
        period = f"{_month(int(period[5:]), lang)} {period[:4]}"
    count = seo.num(traffic["pax"], lang, 0)
    if traffic.get("rounded"):
        count = text["approx"].format(count=seo.num(traffic["pax"] / 1_000_000, lang, 1))
    description = text["passenger_scope"][traffic["scope"]].format(count=count, period=period)
    sources = " · ".join(f'<a href="{seo.esc(url)}">{seo.esc(source)}</a>'
                         for source, url in traffic["sources"].items())
    return f'<h2>{seo.esc(text["traffic"])}</h2><p>{seo.esc(description)}</p><p class="dim">{sources}</p>'


def page(lang: str, slug: str, currency: str = "", *, probe: bool = False) -> str:
    text = COPY[lang]
    case = CASES[slug]
    direction = slug.upper().replace("-", " → ")
    codes = slug.upper().replace("-", "–")
    pair = route_name(case, lang)
    aircraft = case["aircraft_name"]
    currency = currency.upper()
    if currency not in DISPLAY_CURRENCIES:
        currency = case["currency"]
    fx = SNAPSHOT["fx"][currency] if currency != "EUR" else None
    rate = fx["rate"] if fx else 1.0
    amounts = case["costs"]
    price = fsum(item["eur"] for item in amounts.values()) * rate
    distance_km = case["distance_nm"] * 1.852

    def n(value: float, digits: int = 0) -> str:
        return seo.num(value, lang, digits)

    heading = text["heading"].format(pair=pair)
    path = f"{ROOT}/{slug}"
    desc = text["description"].format(codes=codes, aircraft=aircraft)
    metadata = seo.head(lang, heading + " | FlightCost", desc,
                        f"{seo.site()}/{lang}{path}", seo.alternates(path)) + ROUTE_STYLE

    page_url = f"/{lang}{path}"
    probe_args = {PROBE_PARAM: PROBE_VALUE} if probe else {}
    probe_input = f'<input type="hidden" name="{PROBE_PARAM}" value="{PROBE_VALUE}">' if probe else ""
    switch_args = {"cur": currency} if currency != case["currency"] else {}
    switch_query = urlencode(switch_args | probe_args)
    switch_path = f"{path}?{switch_query}" if switch_query else path
    currency_buttons = "".join(
        f'<button name="cur" value="{code}" type="submit" aria-pressed="{str(code == currency).lower()}">{code}</button>'
        for code in DISPLAY_CURRENCIES
    )

    origin, destination = case["airports"]
    calc_query = urlencode({"o": origin, "d": destination, "ac": case["aircraft"],
                            "load": SNAPSHOT["load"], "month": SNAPSHOT["month"], "cur": currency} | probe_args)
    repeat_href = seo.esc(f"/{lang}/calc?{calc_query}")
    comparison = ""
    if slug == arena_aircraft_example.ROUTE_SLUG:
        href = seo.esc(arena_aircraft_example.guide_href(lang, probe=probe))
        label = seo.esc(arena_aircraft_example.LINK_LABEL[lang])
        comparison = f'<p><a href="{href}">{label}</a></p>'
    scenario = text["scenario"].format(aircraft=f'{aircraft} ({case["aircraft"]})', load=SNAPSHOT["load"],
                                      passengers=case["passengers"], seats=case["seats"])
    inputs = text["inputs"].format(month=_month(SNAPSHOT["month"], lang),
                                   distance=n(distance_km), hours=n(case["block_hours"], 1),
                                   date=human_date(SNAPSHOT["as_of"], lang))
    values = (f"{n(price)} {currency}",
              f'{n(price / case["passengers"])} {currency}',
              f'{n(price / (case["seats"] * distance_km), 3)} {currency} / {text["seat_km"]}')
    kpis = "".join(f'<div class="kpi"><span>{seo.esc(label)}</span><b>{seo.esc(value)}</b></div>'
                   for label, value in zip(text["kpis"], values, strict=True))
    notes = "".join(
        f'<div>{seo.esc(text["fee_notes"][key].format(airports=", ".join(airports)))}</div>'
        for key, airports in case["airport_fees"].items() if airports
    )
    if notes:
        notes = f'<div class="warn">{notes}</div>'
    rows = "".join(
        f'<tr><td class="tx">{seo.esc(ITEMS[item][seo.LI[lang]])}</td>'
        f'<td class="r">{n(amount["eur"] * rate)}</td>'
        f'<td>{seo.esc(BASIS[amount["basis"]][seo.LI[lang]])}</td></tr>'
        for item, amount in amounts.items()
    )
    basis = text["basis_note"].format(share=n(case["assumption_share"] * 100))
    exchange = ""
    if fx:
        exchange = text["exchange"].format(source=text["exchange_sources"][fx["kind"]],
                                           date=human_date(fx["date"], lang), rate=n(rate, 4), currency=currency)

    body = f"""
<p class="crumbs"><a href="/{lang}/">FlightCost</a> ›
<a href="/{lang}/calc">{seo.esc(seo.T[lang]["nav_calc"])}</a> › {seo.esc(codes)}</p>
<h1>{seo.esc(heading)}</h1>
<p class="lead">{seo.esc(direction)} ({seo.esc(origin)} → {seo.esc(destination)}) · {seo.esc(scenario)}</p>
<p>{seo.esc(inputs)}</p>
{notes}
<form class="route-currency" method="get" action="{seo.esc(page_url)}" aria-label="{seo.esc(text['currency'])}">
<span>{seo.esc(text['currency'])}</span>{probe_input}{currency_buttons}
</form>
<div class="kpis route-kpis">{kpis}</div>
<a class="cta" href="{repeat_href}">{seo.esc(text["repeat"])}</a>
<p class="dim">{seo.esc(text["repeat_note"])}</p>
{comparison}
<h2>{seo.esc(text["breakdown"])}</h2>
<div class="tw"><table><thead><tr>
<th scope="col">{seo.esc(text["columns"][0])}</th><th scope="col">{seo.esc(currency)}</th>
<th scope="col">{seo.esc(text["columns"][1])}</th>
</tr></thead><tbody>{rows}</tbody></table></div>
{_traffic_html(case["traffic"], lang)}
<h2>{seo.esc(text["assumptions"])}</h2>
<p>{seo.esc(' '.join(filter(None, (basis, exchange))))}</p>
<p><a href="/{lang}/about">{seo.esc(text["method"])}</a></p>
"""
    return seo.shell(lang, switch_path, metadata, body, on="calc")
