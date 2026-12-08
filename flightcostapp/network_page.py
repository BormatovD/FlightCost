"""Indexable illustration of the airline network calculator."""

import json

from . import seo
from .probe import probe_url

# Recorded from Context.network on the 2026-11-28 data snapshot. The
# assumptions needed to rerun the comparison are shown on the page.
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
FLEET_HOURS = EXAMPLE_STATE["fleet"] * EXAMPLE_STATE["util"]
BLOCK_HOURS = (282.34469847761204, 337.69931486191666)
BALANCE_EUR = (-385894.68297216855, -345537.6613439722)
BREAK_EVEN_LF = (98.2077178034177, 93.47429378080232)

COPY = {
    "ru": {
        "title": "Расчёт маршрутной сети авиакомпании | FlightCost",
        "description": "Спланируйте частоты, налёт парка и экономику маршрутной сети. Пример FlightCost для двух Airbus A320 из Франкфурта.",
        "heading": "Расчёт маршрутной сети авиакомпании",
        "intro": "Калькулятор FlightCost оценивает, сколько часов займут рейсы, сколько останется у парка и при какой загрузке сеть покроет расходы.",
        "open": "Открыть калькулятор сети",
        "example": "Два Airbus A320 из Франкфурта",
        "open_example": "Открыть готовый сценарий",
        "setup": ("База — Франкфурт (FRA / EDDF). Два самолёта по 180 кресел выполняют по одному рейсу туда и обратно в день в Барселону "
                  "(BCN / LEBL) и Мадрид (MAD / LEMD). В сценарии сравнения добавляем три рейса туда и обратно в неделю в Барселону."),
        "table": ("Показатель", "Исходная сеть", "Дополнительные рейсы в Барселону"),
        "rows": ("Франкфурт — Барселона, туда и обратно в неделю", "Франкфурт — Мадрид, туда и обратно в неделю",
                 "Налёт парка, ч/мес.", "Свободный налёт парка, ч/мес.",
                 "Финансовый результат при загрузке 80%, EUR/мес.", "Безубыточная загрузка"),
        "result": ("Дополнительные рейсы занимают {hours} ч налёта и сокращают месячный расчётный убыток на {balance} EUR. "
                   "При той же загрузке дополнительные рейсы покрывают свои расходы и дают вклад в неизменный лизинг парка."),
        "repeat": "Как повторить расчёт",
        "inputs": (
            "В режиме «Маршрут» выберите ноябрь в параметрах рейса и валюту EUR. Вернитесь в режим «Сеть» и оставьте только FRA, BCN и MAD. "
            "Выберите FRA базой и A320 с собственной компоновкой на 180 кресел. Укажите два борта, 200 ч налёта в месяц на борт, "
            "окно базы 17 ч и лизинг {lease} EUR в месяц на борт.",
            "Посчитайте сеть, затем в «Линиях сети» задайте исходные частоты из таблицы. Для BCN–MAD поставьте 0. "
            "Задайте цены в обе стороны, по 110 EUR на каждом плече FRA–BCN и по 115 EUR на каждом плече FRA–MAD.",
            "В «Допущениях рынка» задайте расчётную загрузку 80%, отношение среднего чека к минимальному {conversion} и нашу цену к рынку 100%. "
            "Пересчитайте сеть, затем увеличьте частоту в Барселону с 7 до 10 и пересчитайте снова.",
        ),
        "limits": ("Снимок расчёта на 28 ноября 2026 года. Цены билетов, лизинг и доступный налёт заданы для примера. "
                   "Модель использует ставки из справочника и оценки FlightCost, включая около {fuel} EUR/кг за топливо. "
                   "Свободный налёт — разница между бюджетом парка в 400 блок-часов в месяц и временем рейсов от стоянки до стоянки. "
                   "Строки таблицы могут меняться с обновлением данных. Для расписания по времени суток нужна отдельная проверка слотов, "
                   "запретов на ночные полёты и смен экипажей."),
        "method": "Методика расчёта налёта и маршрутной сети",
    },
    "en": {
        "title": "Airline Route Network Planner | FlightCost",
        "description": "Plan route frequencies, fleet utilisation and airline network economics. A worked FlightCost example uses two Airbus A320s based in Frankfurt.",
        "heading": "Airline route network planner",
        "intro": "The FlightCost calculator estimates how many hours your flights use, how much time the fleet has left and what load factor the network needs to break even.",
        "open": "Open the network calculator",
        "example": "Two Airbus A320s based in Frankfurt",
        "open_example": "Open the worked scenario",
        "setup": ("The two 180-seat aircraft are based at Frankfurt (FRA / EDDF). Each route has one daily round trip, to Barcelona "
                  "(BCN / LEBL) and to Madrid (MAD / LEMD). In the second scenario, we add three weekly round trips to Barcelona."),
        "table": ("Metric", "Baseline", "Extra Barcelona flights"),
        "rows": ("Frankfurt–Barcelona, weekly round trips", "Frankfurt–Madrid, weekly round trips",
                 "Fleet block hours per month", "Unused fleet block hours per month",
                 "Operating result at 80% load factor, EUR/month", "Break-even load factor"),
        "result": ("The extra flights use {hours} block hours and reduce the modelled monthly loss by EUR {balance}. "
                   "At the same load factor, the extra flights cover their own costs and contribute towards the fleet's fixed lease costs."),
        "repeat": "How to reproduce the calculation",
        "inputs": (
            "In Route mode, choose November in the flight settings and select EUR. Return to Network mode and keep only FRA, BCN and MAD. "
            "Set FRA as the base, select the A320 and use a custom layout of 180 seats. Set two aircraft, 200 hours per aircraft per month, "
            "a 17-hour base window and a monthly lease of EUR {lease} per aircraft.",
            "Compute the network, then open Network lines and enter the baseline frequencies from the table. Set BCN–MAD to 0. "
            "Enter EUR 110 for each FRA–BCN leg and EUR 115 for each FRA–MAD leg, in both directions.",
            "In Market assumptions, set the load factor to 80%, the average-to-minimum fare ratio to {conversion} and your fare relative to the market to 100%. "
            "Recalculate, then raise the Barcelona frequency from 7 to 10 and recalculate again.",
        ),
        "limits": ("Model snapshot from 28 November 2026. Ticket prices, lease rates and available block hours are scenario inputs. "
                   "The model uses FlightCost reference rates and estimates, including about EUR {fuel}/kg for fuel. "
                   "Unused block hours are the fleet's monthly allowance of 400 block hours less the gate-to-gate time of the planned flights. "
                   "The results can change as data is updated. A timed schedule requires separate checks for slots, curfews and crew rosters."),
        "method": "How FlightCost models fleet utilisation and route networks",
    },
    "de": {
        "title": "Streckennetz einer Fluggesellschaft planen | FlightCost",
        "description": "Planen Sie Frequenzen, Flottennutzung und Wirtschaftlichkeit im Streckennetz. FlightCost zeigt ein Rechenbeispiel mit zwei Airbus A320 ab Frankfurt.",
        "heading": "Streckennetz einer Fluggesellschaft planen",
        "intro": "Der FlightCost-Rechner zeigt, wie viele Stunden die Flüge beanspruchen, welche Kapazität der Flotte noch frei ist und bei welcher Sitzplatzauslastung das Netz seine Kosten deckt.",
        "open": "Streckennetz-Rechner öffnen",
        "example": "Zwei Airbus A320 ab Frankfurt",
        "open_example": "Beispielszenario öffnen",
        "setup": ("Die beiden Maschinen mit je 180 Sitzen sind in Frankfurt (FRA / EDDF) stationiert. Nach Barcelona (BCN / LEBL) und nach "
                  "Madrid (MAD / LEMD) gibt es jeweils täglich einen Hin- und Rückflug. Im Vergleichsszenario kommen drei Hin- und Rückflüge pro Woche nach Barcelona hinzu."),
        "table": ("Kennzahl", "Ausgangsnetz", "Zusätzliche Barcelona-Flüge"),
        "rows": ("Frankfurt–Barcelona, Hin- und Rückflüge pro Woche", "Frankfurt–Madrid, Hin- und Rückflüge pro Woche",
                 "Blockstunden der Flotte pro Monat", "Freie Blockstunden der Flotte pro Monat",
                 "Betriebsergebnis bei 80 % Sitzplatzauslastung, EUR/Monat", "Kostendeckende Sitzplatzauslastung"),
        "result": ("Die zusätzlichen Flüge benötigen {hours} Blockstunden und senken den errechneten Monatsverlust um {balance} EUR. "
                   "Bei gleicher Sitzplatzauslastung decken die zusätzlichen Flüge ihre eigenen Kosten und tragen zur Deckung der unveränderten Leasingkosten bei."),
        "repeat": "So lässt sich die Rechnung nachvollziehen",
        "inputs": (
            "Wählen Sie im Streckenmodus November in den Flugparametern und EUR als Währung. Wechseln Sie zurück in den Netzmodus "
            "und behalten Sie nur FRA, BCN und MAD bei. Wählen Sie FRA als Basis und den A320 mit einer eigenen Bestuhlung von 180 Sitzen. "
            "Setzen Sie zwei Maschinen, 200 Blockstunden pro Maschine und Monat, ein Basisfenster von 17 Stunden "
            "und eine Leasingrate von {lease} EUR pro Maschine und Monat an.",
            "Berechnen Sie das Netz und geben Sie dann unter „Netzstrecken“ die Frequenzen aus der Ausgangsspalte ein. Setzen Sie BCN–MAD auf 0. "
            "Geben Sie in beiden Richtungen je 110 EUR für FRA–BCN und je 115 EUR für FRA–MAD ein.",
            "Geben Sie unter „Marktannahmen“ eine Sitzplatzauslastung von 80 %, einen Faktor von {conversion} vom Mindestpreis zum Durchschnittspreis "
            "und einen eigenen Preis von 100 % des Marktpreises ein. Berechnen Sie das Netz, erhöhen Sie die Barcelona-Frequenz von 7 auf 10 "
            "und berechnen Sie erneut.",
        ),
        "limits": ("Berechnungsstand vom 28. November 2026. Ticketpreise, Leasingraten und verfügbare Blockstunden sind Annahmen für dieses Beispiel. "
                   "Das Modell verwendet Referenzwerte und Schätzungen von FlightCost, darunter rund {fuel} EUR/kg für Treibstoff. "
                   "Die freien Blockstunden entsprechen dem Monatsbudget von 400 Stunden abzüglich der Zeit der geplanten Flüge vom Abrollen bis zum Anhalten. "
                   "Mit neuen Daten können die Ergebnisse abweichen. Für einen Flugplan mit Uhrzeiten sind Slots, Nachtflugbeschränkungen "
                   "und Crew-Dienstpläne separat zu prüfen."),
        "method": "So berechnet FlightCost Flottennutzung und Streckennetze",
    },
}


def calc_example_data() -> str:
    state = json.dumps(EXAMPLE_STATE, separators=(",", ":")).replace("</", "<\\/")
    return (f'<script type="application/json" id="network-example" data-fragment="#{EXAMPLE_FRAGMENT}">'
            f'{state}</script>')


def page(lang: str, *, probe: bool = False) -> str:
    t = COPY[lang]

    def n(value: float, digits: int = 0) -> str:
        return seo.num(value, lang, digits)

    pct = "%" if lang == "en" else " %"
    bcn = EXAMPLE_STATE["freqs"]["FRA-BCN"]
    mad = EXAMPLE_STATE["freqs"]["FRA-MAD"]
    values = [
        (n(bcn), n(bcn + 3)),
        (n(mad), n(mad)),
        tuple(n(h, 1) for h in BLOCK_HOURS),
        tuple(n(FLEET_HOURS - h, 1) for h in BLOCK_HOURS),
        tuple(n(e) for e in BALANCE_EUR),
        tuple(n(lf, 1) + pct for lf in BREAK_EVEN_LF),
    ]
    header = "".join(f'<th scope="col">{seo.esc(label)}</th>' for label in t["table"])
    rows = "".join(f'<tr><th scope="row">{seo.esc(label)}</th>'
                   f'<td class="r">{seo.esc(a)}</td><td class="r">{seo.esc(b)}</td></tr>'
                   for label, (a, b) in zip(t["rows"], values, strict=True))
    input_values = {"lease": n(EXAMPLE_STATE["lease_eur"]), "conversion": n(EXAMPLE_STATE["fare_conv"], 2)}
    inputs = "".join(f"<li>{seo.esc(step.format(**input_values))}</li>" for step in t["inputs"])
    result = t["result"].format(hours=n(BLOCK_HOURS[1] - BLOCK_HOURS[0], 1),
                                balance=n(BALANCE_EUR[1] - BALANCE_EUR[0]))
    canonical = f"{seo.site()}/{lang}{seo.NETWORK_PATH}"
    metadata = seo.head(lang, t["title"], t["description"], canonical, seo.alternates(seo.NETWORK_PATH))
    calc_url = f"/{lang}/calc?mode=net"
    example_url = f"{calc_url}#{EXAMPLE_FRAGMENT}"
    if probe:
        calc_url = probe_url(calc_url)
        example_url = probe_url(example_url)
    body = f"""
<h1>{seo.esc(t["heading"])}</h1>
<p class="lead">{seo.esc(t["intro"])}</p>
<a class="cta" href="{seo.esc(calc_url)}">{seo.esc(t["open"])}</a>
<h2>{seo.esc(t["example"])}</h2>
<p>{seo.esc(t["setup"])}</p>
<a class="cta" href="{seo.esc(example_url)}">{seo.esc(t["open_example"])}</a>
<div class="tw"><table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table></div>
<p>{seo.esc(result)}</p>
<h2>{seo.esc(t["repeat"])}</h2>
<ol>{inputs}</ol>
<p class="dim">{seo.esc(t["limits"].format(fuel=n(1.2392336453564567, 1)))}</p>
<p><a href="/{lang}/research/network-2026-10">{seo.esc(t["method"])}</a></p>
"""
    return seo.shell(lang, seo.NETWORK_PATH, metadata, body, on="network")
