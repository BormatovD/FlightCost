"""Server-rendered guides and published examples for the Industry Arena."""

from datetime import date
from functools import lru_cache
import json
from math import isfinite
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from . import arena_aircraft_example, seo
from .probe import probe_url


SECTIONS = ("airlines", "manufacturers", "lessors", "mro", "aircraft")
PATHS = tuple(f"/arena/{section}" for section in SECTIONS)
SNAPSHOT = Path(__file__).with_name("web") / "arena-data.json"
EXAMPLES = {
    "airlines": ("revenue", ("ryanair", "wizz-air", "aeroflot-group")),
    "manufacturers": ("deliveries", ("airbus", "boeing", "embraer")),
    "lessors": ("owned_aircraft", ("aercap", "avolon", "boc-aviation")),
    "mro": ("revenue", ("lufthansa-technik", "afi-klm-em", "sia-engineering")),
}
AIRCRAFT_LINKS = (("A320", "Airbus A320"), ("A21N", "Airbus A321neo"))
CASK_ANCHOR = "cask-comparison"
CASK_PATH = f"/arena/airlines#{CASK_ANCHOR}"
CASK_CARRIERS = ("ryanair", "wizz-air")
CASK_PERIOD = ("2025-04-01", "2026-03-31")
# Wizz Air F26 Final Results, p. 9, Operating expenses table.
WIZZ_F26_CASK_SOURCE = "https://s204.q4cdn.com/169340705/files/doc_news/Final-Results-2026.pdf#page=9"
WIZZ_F26_REPORTED_CASK = (4.35, 3.02)
WIZZ_F26_FINANCE_EUR_M = 194.2
CASK_INPUTS = {
    "operating_expense": ("currency", "EUR"),
    "fuel_expense": ("currency", "EUR"),
    "capacity_ask": ("ASK", None),
}

# Each guide gives the result and the reporting boundaries behind it. The
# interactive controls and workbook downloads remain on the existing hub.
COPY = {
    "ru": {
        "hub": "Арена FlightCost — авиационные бенчмарки",
        "sections": "Разделы Арены и первоисточники",
        "organization": "Организация", "period": "Отчётный период", "source": "Первоисточник",
        "as_of": "Данные на", "aircraft_unit": "ВС", "aircraft_cards": "Карточки типов ВС",
        "cask_heading": "CASK Ryanair и Wizz Air с топливом и без топлива",
        "cask_period": ("Данные двух групп за один финансовый год, с {start} по {end}. "
                        "Значения в евроцентах за предложенный кресло-километр (ASK)."),
        "cask_basis": "База расчёта",
        "cask_operating": "Операционные расходы",
        "cask_reported": "По отчёту Wizz Air",
        "cask_columns": ("CASK с топливом", "CASK без топлива"),
        "cask_report": "Отчёт FY2026",
        "cask_method": ("Делим операционные расходы на предложенные кресло-километры. "
                        "Для CASK без топлива сначала вычитаем расходы на топливо по отчёту."),
        "cask_scope": ("Для Ryanair пересчитываем в километры округлённые кресло-мили из отчёта. "
                       "В оба отчётных показателя CASK Wizz Air входит разница между финансовыми расходами "
                       "и финансовыми доходами. За FY2026 эта разница составила {finance} млн евро."),
        "cask_guide": "Методика сравнения авиакомпаний",
        "airlines": (
            "Сравнение авиакомпаний по отчётности",
            "Сравните CASK, выручку, операционную маржу, пассажиропоток, загрузку и парк авиакомпаний по опубликованным отчётам.",
            "Годовая выручка в валюте отчёта",
            "Финансовый год авиакомпании может заканчиваться в марте или в декабре. Для каждой цифры указываем точные даты отчётности. В Арене можно выбрать до четырёх перевозчиков, построить тренд по одному показателю и выгрузить сравнение в XLSX.",
        ),
        "manufacturers": (
            "Сравнение производителей самолётов",
            "Поставки, портфель заказов, выручка и рентабельность гражданского авиастроения. Отчётность Airbus, Boeing, Embraer и других производителей.",
            "Годовые поставки коммерческих самолётов",
            "Поставки приводятся по официальным раскрытиям каждого производителя. Портфель заказов, поставленные самолёты и планы выпуска помогают ответить на разные вопросы. В Арене планы вынесены отдельно от фактических поставок и сопровождаются датой публикации.",
        ),
        "lessors": (
            "Сравнение авиационных лизинговых компаний",
            "Парк в собственности и под управлением, самолёты в заказе и финансовые раскрытия AerCap, Avolon и BOC Aviation.",
            "Самолёты в собственности на конец отчётного периода",
            "Численность парка в собственности приводится на отчётную дату. Для парка под управлением и обязательств по покупке в Арене есть свои показатели. Выбор нескольких компаний позволяет проверить динамику и перейти к соответствующим разделам первоисточников.",
        ),
        "mro": (
            "Сравнение компаний ТОиР воздушных судов",
            "Выручка, операционная прибыль и маржа организаций ТОиР. Финансовая отчётность Lufthansa Technik, AFI KLM E&M и SIA Engineering.",
            "Годовая выручка в валюте отчёта",
            "Границы отчётности различаются. Сегмент авиагруппы может показывать выручку от внутренних заказов, а консолидированная группа учитывает продажи по собственному периметру. В Арене раскрыты определения показателей и финансовые периоды, по которым построены тренды.",
        ),
        "aircraft": (
            "Сравнение самолётов на маршруте",
            "Сравните до четырёх типов ВС по расходу топлива, себестоимости рейса, CASK, годовому результату и пассажиро-километрам на вложенный капитал.",
            "Как сравнивать экономику самолётов",
            "Задайте предельную загрузку кресел. При одинаковом числе рейсов Арена рассчитывает, сколько пассажиров перевезёт каждый тип за год. При одинаковом годовом пассажиропотоке она подбирает минимальное число рейсов с учётом вместимости и предельной загрузки. Последний рейс может быть заполнен частично. По заданному тарифу рассчитываются годовая выручка, операционный результат и маржа, а по цене борта — выработка на вложенный капитал. Рядом с результатами указаны модель расхода топлива и происхождение параметров.",
        ),
        "open": "Открыть сравнение",
    },
    "en": {
        "hub": "FlightCost Arena — aviation benchmarks",
        "sections": "Arena sections and reporting sources",
        "organization": "Organisation", "period": "Reporting period", "source": "Primary source",
        "as_of": "Data as of", "aircraft_unit": "aircraft", "aircraft_cards": "Aircraft type profiles",
        "cask_heading": "Ryanair and Wizz Air CASK with and without fuel",
        "cask_period": ("Both groups report for the same financial year, from {start} to {end}. "
                        "Figures are in euro cents per available seat-kilometre (ASK)."),
        "cask_basis": "Calculation basis",
        "cask_operating": "Operating expenses",
        "cask_reported": "As reported by Wizz Air",
        "cask_columns": ("CASK with fuel", "CASK excluding fuel"),
        "cask_report": "FY2026 report",
        "cask_method": ("We divide operating expenses by available seat-kilometres. "
                        "For ex-fuel CASK, we first subtract reported fuel expenses."),
        "cask_scope": ("Ryanair reports rounded available seat-miles, which we convert to kilometres. "
                       "Both CASK figures published by Wizz Air include finance expenses less finance income. "
                       "That difference was EUR {finance} million in FY2026."),
        "cask_guide": "How we compare airlines",
        "airlines": (
            "Airline financial and operating comparisons",
            "Compare airline CASK, revenue, operating margin, passengers, load factor and fleet size using published reports.",
            "Annual revenue in reporting currency",
            "Airlines may close their financial year in March or December. The dates next to each figure identify the underlying report. In the Arena you can choose up to four carriers, plot a metric over time and download the comparison as an XLSX workbook.",
        ),
        "manufacturers": (
            "Commercial aircraft manufacturer comparison",
            "Explore aircraft deliveries, order backlogs, revenue and margins for Airbus, Boeing, Embraer and other commercial aircraft manufacturers.",
            "Annual commercial aircraft deliveries",
            "Delivery figures come from the manufacturers' own disclosures. The Arena shows actual deliveries, backlogs and production plans with their relevant dates. Plans are identified by their publication date and kept separate from deliveries already reported.",
        ),
        "lessors": (
            "Aircraft leasing company comparison",
            "Compare owned and managed aircraft portfolios, order commitments and financial disclosures for AerCap, Avolon and BOC Aviation.",
            "Aircraft owned at the reporting date",
            "Owned fleet counts are measured at the close of the stated reporting period. Managed aircraft and purchase commitments have their own metrics in the Arena. Select several lessors to see their reported trends and open the relevant sections of their primary reports.",
        ),
        "mro": (
            "Aircraft maintenance organisation comparison",
            "Compare aircraft maintenance, repair and overhaul revenue and margins using reports from Lufthansa Technik, AFI KLM E&M and SIA Engineering.",
            "Annual revenue in reporting currency",
            "Reporting boundaries matter in maintenance. An airline-group segment may include internal work, while a consolidated maintenance group reports sales within its own reporting perimeter. The Arena gives the metric definitions and financial periods behind the trends.",
        ),
        "aircraft": (
            "Compare aircraft economics on a route",
            "Compare up to four aircraft types by fuel burn, flight cost, cost per available seat-kilometre, annual result and passenger-kilometres per unit of aircraft investment.",
            "How to compare aircraft operating economics",
            "Set a seat load limit. With a fixed flight count, the Arena calculates how many passengers each aircraft type will carry over the year. With a fixed annual passenger volume, it finds the minimum flight count for each type based on its seating capacity and the load limit. The last flight may be partly filled. Enter a fare to estimate annual revenue, operating result and margin, and an aircraft price to estimate output per unit of investment. Results include the underlying fuel model and the basis of the inputs.",
        ),
        "open": "Open comparison",
    },
    "de": {
        "hub": "FlightCost Arena — Kennzahlen der Luftfahrt",
        "sections": "Arena-Bereiche und Quellen",
        "organization": "Organisation", "period": "Berichtszeitraum", "source": "Primärquelle",
        "as_of": "Datenstand", "aircraft_unit": "Flugzeuge", "aircraft_cards": "Flugzeugtypen im Profil",
        "cask_heading": "CASK von Ryanair und Wizz Air mit und ohne Treibstoff",
        "cask_period": ("Beide Konzerne berichten über dasselbe Geschäftsjahr vom {start} bis zum {end}. "
                        "Die Werte sind in Eurocent je angebotenem Sitzplatzkilometer (ASK) angegeben."),
        "cask_basis": "Berechnungsbasis",
        "cask_operating": "Betriebliche Aufwendungen",
        "cask_reported": "Laut Wizz Air",
        "cask_columns": ("CASK mit Treibstoff", "CASK ohne Treibstoff"),
        "cask_report": "Bericht zum GJ 2026",
        "cask_method": ("Wir teilen die betrieblichen Aufwendungen durch die angebotenen Sitzplatzkilometer. "
                        "Für den CASK ohne Treibstoff ziehen wir vorher die ausgewiesenen Treibstoffkosten ab."),
        "cask_scope": ("Ryanair meldet gerundete angebotene Sitzplatzmeilen, die wir in Kilometer umrechnen. "
                       "Beide von Wizz Air veröffentlichten CASK-Werte enthalten die Differenz aus "
                       "Finanzierungsaufwendungen und Finanzerträgen. Im Geschäftsjahr 2026 betrug sie {finance} Mio. EUR."),
        "cask_guide": "Methodik des Airline-Vergleichs",
        "airlines": (
            "Fluggesellschaften im Kennzahlenvergleich",
            "CASK, Umsatz, operative Marge, Passagierzahlen, Sitzauslastung und Flotte anhand veröffentlichter Berichte vergleichen.",
            "Jahresumsatz in Berichtswährung",
            "Geschäftsjahre von Fluggesellschaften enden zum Beispiel im März oder im Dezember. Die genauen Daten neben den Werten geben den jeweiligen Berichtszeitraum an. In der Arena lassen sich bis zu vier Fluggesellschaften auswählen, Kennzahlen als Zeitreihe anzeigen und Vergleiche als XLSX-Datei herunterladen.",
        ),
        "manufacturers": (
            "Verkehrsflugzeughersteller im Vergleich",
            "Auslieferungen, Auftragsbestände, Umsatz und Margen von Airbus, Boeing, Embraer und weiteren Verkehrsflugzeugherstellern.",
            "Jährliche Auslieferungen von Verkehrsflugzeugen",
            "Die Auslieferungszahlen stammen aus den Veröffentlichungen der Hersteller. Die Arena zeigt tatsächliche Auslieferungen, Auftragsbestände und Produktionspläne mit den jeweiligen Daten. Bei Plänen ist der Zeitpunkt der Veröffentlichung angegeben.",
        ),
        "lessors": (
            "Flugzeugleasinggesellschaften im Vergleich",
            "Eigene und verwaltete Flugzeuge, Bestellverpflichtungen und Finanzberichte von AerCap, Avolon und BOC Aviation.",
            "Eigene Flugzeuge am Berichtsstichtag",
            "Der eigene Flugzeugbestand wird zum angegebenen Stichtag gemessen. Verwaltete Flugzeuge und Kaufverpflichtungen sind eigene Kennzahlen in der Arena. Mehrere Unternehmen lassen sich über die Zeit vergleichen. Die Quellen führen zu den Angaben in den Geschäftsberichten.",
        ),
        "mro": (
            "Unternehmen für Flugzeugwartung im Vergleich",
            "Umsatz und operative Margen in der Flugzeugwartung (MRO). Berichte von Lufthansa Technik, AFI KLM E&M und SIA Engineering.",
            "Jahresumsatz in Berichtswährung",
            "Ein Geschäftssegment eines Airline-Konzerns kann interne Leistungen im Umsatz ausweisen. Ein konsolidiertes Wartungsunternehmen verwendet seinen eigenen Konsolidierungskreis. Die Arena zeigt die Definitionen und Geschäftsjahre hinter den Zeitreihen.",
        ),
        "aircraft": (
            "Flugzeugtypen auf einer Strecke vergleichen",
            "Bis zu vier Flugzeugtypen nach Treibstoffverbrauch, Flugkosten, CASK, Jahresergebnis und Passagierkilometern je investiertem Euro vergleichen.",
            "So lassen sich Flugzeugkosten vergleichen",
            "Geben Sie die maximale Sitzauslastung vor. Bei gleicher Flugzahl berechnet die Arena, wie viele Passagiere jeder Flugzeugtyp im Jahr befördert. Bei gleichem jährlichem Passagieraufkommen berechnet sie anhand der Sitzplatzkapazität und der Auslastungsgrenze die kleinste nötige Flugzahl je Typ. Der letzte Flug kann geringer ausgelastet sein. Mit dem Tarif lassen sich Jahresumsatz, operatives Ergebnis und Marge berechnen. Der Kaufpreis dient zur Berechnung der Verkehrsleistung je investiertem Euro. Die Ergebnisse nennen das Verbrauchsmodell und die Grundlage der Eingabewerte.",
        ),
        "open": "Vergleich öffnen",
    },
}


def _web_source(row: dict) -> bool:
    url = urlsplit(row.get("source", {}).get("url") or "")
    return url.scheme == "https" and bool(url.hostname) and url.username is None


def _airline_cask_rows(organizations: list[dict]) -> tuple:
    by_id = {org["id"]: org for org in organizations}
    result = []
    for key in CASK_CARRIERS:
        org = by_id.get(key, {})
        observations = [row for row in org.get("observations", ())
                        if row.get("period") == "year" and not row.get("family")
                        and (row.get("start"), row.get("end")) == CASK_PERIOD
                        and row.get("series") == key
                        and CASK_INPUTS.get(row.get("metric")) == (row.get("unit"), row.get("currency"))
                        and type(row.get("value")) in (int, float) and isfinite(row["value"])
                        and _web_source(row)]
        inputs = {row["metric"]: row["value"] for row in observations}
        sources = {(row.get("scope"), row["source"]["url"]) for row in observations}
        if inputs.keys() != CASK_INPUTS.keys() or len(observations) != len(inputs) or len(sources) != 1:
            return ()
        costs, fuel, ask = (inputs["operating_expense"], inputs["fuel_expense"], inputs["capacity_ask"])
        if not (ask > 0 and 0 <= fuel <= costs):
            return ()
        _, source_url = sources.pop()
        result.append((key, org["name"], 100 * costs / ask, 100 * (costs - fuel) / ask, source_url))
    return tuple(result)


@lru_cache(maxsize=1)
def _published_examples() -> tuple[str, dict, tuple]:
    # Only the small public examples survive in the process cache. The
    # snapshot changes when a new release is started.
    payload = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if payload.get("schema") != 1:
        raise ValueError("unsupported Industry Arena data schema")
    choices = {}
    for section, (metric, featured) in EXAMPLES.items():
        organizations = [org for org in payload["organizations"] if org["category"] == section]
        by_id = {org["id"]: org for org in organizations}
        ordered_ids = dict.fromkeys((*featured, *by_id))
        pairs = []
        for key in ordered_ids:
            org = by_id.get(key)
            if org is None:
                continue
            accepted = [row for row in org["observations"]
                        if row.get("metric") == metric and row.get("period") == "year"
                        and not row.get("family") and row.get("end")
                        and isinstance(row.get("value"), (int, float)) and isfinite(row["value"])
                        and _web_source(row)]
            if accepted:
                names = {language: org.get("names", {}).get(language) or org["name"] for language in seo.LANGS}
                pairs.append((key, names, max(accepted, key=lambda row: row["end"])))
            if len(pairs) == len(featured):
                break
        choices[section] = tuple(pairs)
    return payload["asOf"], choices, _airline_cask_rows(payload["organizations"])



AIRCRAFT_ROUTE_COPY = {
    "ru": {
        "heading": "Airbus A321neo и Boeing 737-800 на маршруте Ханэда — Саппоро (HND → CTS)",
        "inputs": ("Один и тот же участок в одну сторону и одинаковый годовой объём — {pax} пассажирских сегментов. "
                   "Предельная загрузка {load}%, возраст обоих бортов {age} лет, месяц расчёта — ноябрь."),
        "date": "Дата снимка расчёта",
        "metric": "Показатель",
        "rows": ("Кресла в модели", "Топливо на рейс, кг", "Себестоимость рейса, EUR",
                 "Рейсы в одну сторону за год", "Годовые затраты, EUR"),
        "result": ("В этом сценарии 737-800 требует на {extra_flights} рейсов больше, "
                   "а годовые затраты ниже на {annual_saving} млн EUR."),
        "scope": ("Годовой расчёт повторяет один и тот же участок HND → CTS и включает 12 месяцев лизинга "
                  "одного борта для каждого типа. Аэропортовые сборы Ханэды и Саппоро оценены моделью. "
                  "При повторе Арена использует актуальную базу FlightCost."),
        "repeat": "Повторить сравнение",
        "route": "Карточка маршрута Ханэда — Саппоро",
    },
    "en": {
        "heading": "Airbus A321neo vs Boeing 737-800 on Haneda–Sapporo (HND → CTS)",
        "inputs": ("Same one-way sector and annual volume of {pax} passenger segments. "
                   "Load factor cap {load}%, both aircraft aged {age} years, with November inputs."),
        "date": "Calculation snapshot",
        "metric": "Metric",
        "rows": ("Seats in the model", "Fuel per flight, kg", "Cost per flight, EUR",
                 "One-way flights per year", "Annual costs, EUR"),
        "result": ("In this scenario the 737-800 needs {extra_flights} more flights, "
                   "and its annual costs are EUR {annual_saving} million lower."),
        "scope": ("The annual calculation repeats the HND → CTS sector and includes 12 months of leasing "
                  "one aircraft of each type. Haneda and Sapporo airport charges are model estimates. "
                  "Repeating the comparison uses FlightCost’s current data."),
        "repeat": "Repeat comparison",
        "route": "Haneda–Sapporo route profile",
    },
    "de": {
        "heading": "Airbus A321neo und Boeing 737-800 auf der Strecke Haneda–Sapporo (HND → CTS)",
        "inputs": ("Dieselbe Strecke in einer Richtung und dasselbe Jahresvolumen von {pax} Passagiersegmenten. "
                   "Die maximale Sitzplatzauslastung beträgt {load}%. Beide Flugzeuge sind {age} Jahre alt. "
                   "Die Berechnung verwendet Novemberwerte."),
        "date": "Berechnungsstand",
        "metric": "Kennzahl",
        "rows": ("Sitzplätze im Modell", "Treibstoff pro Flug, kg", "Kosten pro Flug, EUR",
                 "Flüge pro Jahr in einer Richtung", "Jahreskosten, EUR"),
        "result": ("Die 737-800 benötigt in diesem Szenario {extra_flights} Flüge mehr. "
                   "Ihre Jahreskosten liegen um {annual_saving} Mio. EUR niedriger."),
        "scope": ("Die Jahresrechnung wiederholt den Flugabschnitt HND → CTS und enthält je Flugzeugtyp "
                  "zwölf Monate Leasing für eine Maschine. Die Flughafengebühren für Haneda und Sapporo "
                  "sind Modellschätzungen. Ein erneuter Vergleich verwendet die aktuellen Daten von FlightCost."),
        "repeat": "Vergleich wiederholen",
        "route": "Streckenprofil Haneda–Sapporo",
    },
}


def _link(path: str, text: str, *, probe: bool = False, attributes: str = "") -> str:
    href = probe_url(path) if probe else path
    return f'<a href="{seo.esc(href)}"{attributes}>{seo.esc(text)}</a>'


def section_links(lang: str, *, current: str | None = None, probe: bool = False) -> str:
    text = COPY[lang]
    links = "".join(_link(f"/{lang}/arena/{key}", text[key][0], probe=probe,
                          attributes=' aria-current="page"' if key == current else "")
                    for key in SECTIONS)
    return f'<nav class="chips" aria-label="{seo.esc(text["sections"])}">{links}</nav>'


def cask_comparison_link(lang: str, *, probe: bool = False) -> str:
    return _link(f"/{lang}{CASK_PATH}", COPY[lang]["cask_heading"], probe=probe)


def _time(value: str, lang: str) -> str:
    day = date.fromisoformat(value)
    label = day.isoformat() if lang == "en" else day.strftime("%d.%m.%Y")
    return f'<time datetime="{day.isoformat()}">{label}</time>'


def _cask_row(lang: str, carrier: str, basis: str, costs: tuple[float, float], source: str,
              lowest: tuple[bool, bool] = (False, False)) -> str:
    figures = "".join(f'<td class="{"r cask-lower" if lower else "r"}">{seo.num(cost, lang, 2)}</td>'
                      for cost, lower in zip(costs, lowest, strict=True))
    return (f'<tr><th scope="row" class="tx">{carrier}</th><td class="tx">{seo.esc(basis)}</td>'
            f'{figures}<td class="tx">{source}</td></tr>')


def _airline_cask_example(lang: str, *, probe: bool) -> str:
    text = COPY[lang]
    _, _, rows = _published_examples()
    if not rows:
        return ""
    start, end = (_time(value, lang) for value in CASK_PERIOD)
    period = seo.esc(text["cask_period"]).format(start=start, end=end)
    headings = "".join(f'<th scope="col">{seo.esc(label)}</th>'
                       for label in (text["organization"], text["cask_basis"], *text["cask_columns"], text["source"]))
    lowest_total = min(total for _, _, total, _, _ in rows)
    lowest_ex_fuel = min(ex_fuel for _, _, _, ex_fuel, _ in rows)
    entries = []
    for key, name, total, ex_fuel, url in rows:
        carrier = _link(f"/{lang}/arena?" + urlencode({"org": key}), name, probe=probe)
        source = _link(url, text["cask_report"])
        entries.append(_cask_row(lang, carrier, text["cask_operating"], (total, ex_fuel), source,
                                 (total == lowest_total, ex_fuel == lowest_ex_fuel)))
        if key == "wizz-air":
            reported_source = _link(WIZZ_F26_CASK_SOURCE, text["cask_report"])
            entries.append(_cask_row(lang, carrier, text["cask_reported"], WIZZ_F26_REPORTED_CASK, reported_source))
    method = _link(f"/{lang}/research/benchmarks-2026-10", text["cask_guide"], probe=probe)
    scope = seo.esc(text["cask_scope"]).format(finance=seo.num(WIZZ_F26_FINANCE_EUR_M, lang, 1))
    return (f'<section aria-labelledby="{CASK_ANCHOR}"><h2 id="{CASK_ANCHOR}">{seo.esc(text["cask_heading"])}</h2>'
            f'<p>{period}</p><div class="tw"><table><thead><tr>{headings}</tr></thead>'
            f'<tbody>{"".join(entries)}</tbody></table></div>'
            f'<p>{seo.esc(text["cask_method"])}</p>'
            f'<p class="dim">{scope}</p><p>{method}</p></section>')



def _aircraft_route_example(lang: str, *, probe: bool) -> str:
    example = arena_aircraft_example
    text = AIRCRAFT_ROUTE_COPY[lang]
    rows = tuple(example.AIRCRAFT.values())
    inputs = text["inputs"].format(pax=seo.num(example.ANNUAL_PAX, lang, 0), load=example.LOAD_PCT, age=example.AGE)
    columns = "".join(
        f'<th scope="col">{_link(seo.type_url(lang, icao), row["name"], probe=probe)}</th>'
        for icao, row in example.AIRCRAFT.items()
    )
    metrics = ("seats", "fuel_kg", "cost_total", "annual_flights", "annual_cost_eur")
    entries = []
    for metric, label in zip(metrics, text["rows"], strict=True):
        figures = "".join(f'<td class="r">{seo.num(row[metric], lang, 0)}</td>' for row in rows)
        entries.append(f'<tr><th scope="row">{seo.esc(label)}</th>{figures}</tr>')
    a321neo, b738 = rows
    result = text["result"].format(
        extra_flights=seo.num(b738["annual_flights"] - a321neo["annual_flights"], lang, 0),
        annual_saving=seo.num((a321neo["annual_cost_eur"] - b738["annual_cost_eur"]) / 1_000_000, lang, 2),
    )
    repeat = _link(example.repeat_href(lang, probe=probe), text["repeat"], attributes=' class="cta"')
    route = _link(f"/{lang}{seo.ROUTES_PATH}/{example.ROUTE_SLUG}", text["route"], probe=probe)
    return (f'<section aria-labelledby="{example.ANCHOR}">'
            f'<h2 id="{example.ANCHOR}">{seo.esc(text["heading"])}</h2><p>{seo.esc(inputs)}</p>'
            f'<p class="dim">{seo.esc(text["date"])} · {_time(example.AS_OF, lang)}</p>'
            f'<div class="tw"><table><thead><tr><th scope="col">{seo.esc(text["metric"])}</th>{columns}</tr>'
            f'</thead><tbody>{"".join(entries)}</tbody></table></div>'
            f'<p>{seo.esc(result)}</p><p class="dim">{seo.esc(text["scope"])}</p>{repeat}<p>{route}</p></section>')


def _organization_examples(lang: str, section: str, *, probe: bool) -> str:
    text = COPY[lang]
    as_of, examples, _ = _published_examples()
    entries = []
    for org, names, row in examples[section]:
        amount = seo.num(row["value"], lang, 0 if float(row["value"]).is_integer() else 1)
        unit = row.get("currency") or text["aircraft_unit"]
        period = _time(row["end"], lang)
        if row.get("start") and row["start"] != row["end"]:
            period = _time(row["start"], lang) + " — " + period
        evidence = row["source"]
        source = _link(evidence["url"], evidence.get("title") or text["source"])
        if evidence.get("locator"):
            source += f'<br><small class="dim">{seo.esc(evidence["locator"])}</small>'
        name = _link(f"/{lang}/arena?" + urlencode({"org": org}), names[lang], probe=probe)
        entries.append(f'<tr><td class="tx">{name}</td><td class="r">{amount}&nbsp;{seo.esc(unit)}</td>'
                       f'<td>{period}</td><td class="tx">{source}</td></tr>')
    if not entries:
        return ""
    headings = "".join(f'<th scope="col">{seo.esc(label)}</th>'
                       for label in (text["organization"], text[section][2], text["period"], text["source"]))
    return (f'<p class="dim">{seo.esc(text["as_of"])} {_time(as_of, lang)}</p>'
            f'<div class="tw"><table><thead><tr>{headings}</tr></thead><tbody>{"".join(entries)}</tbody></table></div>')


def page(lang: str, section: str, *, probe: bool = False) -> str:
    text = COPY[lang]
    title, description, heading, guide = text[section]
    tail = f"/arena/{section}"
    head = seo.head(lang, f"{title} | FlightCost", description, f"{seo.site()}/{lang}{tail}", seo.alternates(tail))
    cta = _link(f"/{lang}/arena?" + urlencode({"tab": section}), text["open"], probe=probe, attributes=' class="cta"')
    example = ""
    if section == "aircraft":
        example = _aircraft_route_example(lang, probe=probe)
        aircraft = (*AIRCRAFT_LINKS, ("T204", "Ту-214" if lang == "ru" else "Tupolev Tu-214"))
        links = "".join(_link(f"/{lang}/type/{icao}", name, probe=probe) for icao, name in aircraft)
        extra = f'<h2>{seo.esc(text["aircraft_cards"])}</h2><p class="chips">{links}</p>'
    else:
        extra = _organization_examples(lang, section, probe=probe)
    if section == "airlines":
        head += '<style>.cask-lower{background:var(--select);font-weight:600}</style>'
        example = _airline_cask_example(lang, probe=probe)
    body = (f'<p class="crumbs">{_link(f"/{lang}/arena", seo.T[lang]["nav_arena"], probe=probe)}</p>'
            f'<h1>{seo.esc(title)}</h1><p class="lead">{seo.esc(description)}</p>{cta}{example}'
            f'<h2>{seo.esc(heading)}</h2><p>{seo.esc(guide)}</p>{extra}'
            f'<h2>{seo.esc(text["sections"])}</h2>{section_links(lang, current=section, probe=probe)}')
    return seo.shell(lang, tail, head, body, on="arena")
