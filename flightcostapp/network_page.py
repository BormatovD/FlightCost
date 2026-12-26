"""Indexable illustration of the airline network calculator."""

import json

from . import network_case, research, seo
from .probe import probe_url

# Recorded from Context.network on the 2026-11-28 data snapshot. The
# original editor preset stays available for old links and saved scenarios.
EXAMPLE_FRAGMENT = "network-example=fra-a320"
EXAMPLE_STATE = {
    "airports": ["FRA", "BCN", "MAD"],
    "base": "FRA",
    "ac": "A320",
    "layout": "own",
    "seats": 180,
    "fleet": 2,
    "util": 200,
    "window_h": 17,
    "lease_eur": 250_000,
    "month": 11,
    "currency": "EUR",
    "lf": 0.8,
    "fare_conv": 1.25,
    "fare_mult": 1,
    "freqs": {"FRA-BCN": 7, "FRA-MAD": 7, "BCN-MAD": 0},
    "fares_eur": {"FRA-BCN": 110, "BCN-FRA": 110, "FRA-MAD": 115, "MAD-FRA": 115},
}
COPY = {
    "ru": {
        "title": "Расчёт маршрутной сети авиакомпании | FlightCost",
        "description": "Подберите сеть из хаба, линии под свой парк или тип самолёта для заданной сети. Сравните частоты и годовой результат на примере трёх A320 во Франкфурте.",
        "heading": "Расчёт маршрутной сети авиакомпании",
        "open": "Открыть калькулятор сети",
        "example": "Ганновер или Брюссель — куда поставить ещё один оборот?",
        "setup": "После 65 оборотов в неделю у трёх A320 остаётся около 118 часов на год. На четвёртый еженедельный оборот в Ганновер нужно 108 часов, на пятый в Брюссель — 112. Оба варианта укладываются в лимит.",
        "reason": "При доле рынка до 15% трёх оборотов в Ганновер хватает для всего расчётного спроса. В Брюссель пятый оборот позволяет перевезти ещё 12 891 пассажира за год. Остальные 18 линий одинаковы.",
        "gain": "За модельный год выбор Брюсселя добавляет {delta} EUR после лизинга. При сниженных тарифах преимущество составляет {stress} EUR. В этом сценарии Ганновер остаётся убыточным в обоих планах.",
        "table": ["За модельный год", "Ганновер 4 · Брюссель 4", "Ганновер 3 · Брюссель 5"],
        "rows": ["Оборотов в неделю", "Налёт парка, ч", "Итог после лизинга, EUR", "При снижении тарифов, EUR"],
        "method": "Методика расчёта налёта и маршрутной сети",
    },
    "en": {
        "title": "Airline Route Network Planner | FlightCost",
        "description": "Find profitable routes from a hub, plan weekly frequencies for your fleet and compare aircraft types. Test three A320s in Frankfurt with lower fares.",
        "heading": "Airline route network planner",
        "open": "Open the network calculator",
        "example": "One more weekly round trip to Hanover or Brussels?",
        "setup": "After 65 weekly round trips the three A320s have about 118 hours left for the year. A fourth weekly trip to Hanover takes 108 hours and a fifth to Brussels takes 112. Either fits.",
        "reason": "At a 15% market share cap, three round trips cover all modelled demand to Hanover. The fifth Brussels trip adds 12,891 boardings a year. The other 18 routes are identical.",
        "gain": "Choosing Brussels adds EUR {delta} after leases over the model year. With lower fares the advantage is EUR {stress}. Hanover loses money in both plans in that scenario.",
        "table": ["Model year", "Hanover 4 · Brussels 4", "Hanover 3 · Brussels 5"],
        "rows": ["Weekly round trips", "Fleet block hours", "Result after leases, EUR", "At lower fares, EUR"],
        "method": "How FlightCost models fleet utilisation and route networks",
    },
    "de": {
        "title": "Streckennetz einer Fluggesellschaft planen | FlightCost",
        "description": "Strecken ab einer Basis planen, Frequenzen für eine Flotte wählen und Flugzeugtypen vergleichen. Beispiel mit drei A320 ab Frankfurt und niedrigeren Tarifen.",
        "heading": "Streckennetz einer Fluggesellschaft planen",
        "open": "Streckennetz-Rechner öffnen",
        "example": "Ein weiterer Umlauf nach Hannover oder Brüssel?",
        "setup": "Nach 65 wöchentlichen Umläufen haben die drei A320 noch rund 118 Stunden im Jahr frei. Ein vierter wöchentlicher Umlauf nach Hannover braucht 108 Stunden, ein fünfter nach Brüssel 112. Beides passt ins Budget.",
        "reason": "Bei maximal 15 % Marktanteil decken drei Umläufe nach Hannover die modellierte Nachfrage. Der fünfte Umlauf nach Brüssel ermöglicht jährlich 12.891 weitere Beförderungen. Die übrigen 18 Strecken bleiben gleich.",
        "gain": "Brüssel verbessert das Jahresergebnis nach Leasing um {delta} EUR. Bei niedrigeren Tarifen beträgt der Vorteil {stress} EUR. Hannover bleibt in diesem Szenario in beiden Plänen defizitär.",
        "table": ["Modelljahr", "Hannover 4 · Brüssel 4", "Hannover 3 · Brüssel 5"],
        "rows": ["Umläufe pro Woche", "Blockstunden der Flotte", "Ergebnis nach Leasing, EUR", "Bei niedrigeren Tarifen, EUR"],
        "method": "So berechnet FlightCost Flottennutzung und Streckennetze",
    },
}


def calc_example_data() -> str:
    state = json.dumps(EXAMPLE_STATE, separators=(",", ":")).replace("</", "<\\/")
    case = json.dumps(network_case.preset(), separators=(",", ":"))
    return (f'<script type="application/json" id="network-case" data-case="{network_case.CASE}">{case}</script>'
            f'<script type="application/json" id="network-example" data-fragment="#{EXAMPLE_FRAGMENT}">'
            f'{state}</script>')


def page(lang: str, *, probe: bool = False) -> str:
    t = COPY[lang]

    def n(value: float, digits: int = 0) -> str:
        return seo.num(value, lang, digits)

    # Same 20 routes, 66 weekly round trips. Only HAJ and BRU differ.
    _, trips, hours, total, stress = network_case.RESULTS["strict"]
    market_hours, market_total, market_stress = 10789.946601718617, 126187209.34112054, 26273977.898315474
    values = [
        (n(trips), n(trips)),
        (n(market_hours, 1), n(hours, 1)),
        (n(market_total), n(total)),
        (n(market_stress), n(stress)),
    ]
    header = "".join(f'<th scope="col">{seo.esc(label)}</th>' for label in t["table"])
    rows = "".join(f'<tr><th scope="row">{seo.esc(label)}</th>'
                   f'<td class="r">{seo.esc(a)}</td><td class="r">{seo.esc(b)}</td></tr>'
                   for label, (a, b) in zip(t["rows"], values, strict=True))
    gain = t["gain"].format(delta=n(total-market_total), stress=n(stress-market_stress))
    canonical = f"{seo.site()}/{lang}{seo.NETWORK_PATH}"
    metadata = seo.head(lang, t["title"], t["description"], canonical, seo.alternates(seo.NETWORK_PATH))
    calc_url = f"/{lang}/calc?mode=net"
    if probe:
        calc_url = probe_url(calc_url)
    guide = research.find(seo.NETWORK_GUIDE)
    guide_link = ""
    if guide and research.sitemap_ready(guide):
        url = f"/{lang}/research/{guide['slug']}"
        guide_link = f'<p><a href="{url}">{seo.esc(guide["title"][lang])}</a></p>'
    body = f"""
<div class="planner-page">
<h1>{seo.esc(t["heading"])}</h1>
{guide_link}
{network_case.render(lang, probe=probe)}
<h2>{seo.esc(t["example"])}</h2>
<p>{seo.esc(t["setup"])}</p>
<p>{seo.esc(t["reason"])}</p>
<div class="tw"><table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table></div>
<p class="note">{seo.esc(gain)}</p>
<a class="cta" href="{seo.esc(calc_url)}">{seo.esc(t["open"])}</a>
<p><a href="/{lang}/research/network-2026-10">{seo.esc(t["method"])}</a></p>
</div>
"""
    return seo.shell(lang, seo.NETWORK_PATH, metadata, body, on="network")
