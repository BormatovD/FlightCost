"""Build all three reports from the checked FlightCost calculation snapshot."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import _report as report  # noqa: E402
from _report import T, e, money, n  # noqa: E402

SLUG = "fra-bcn-a320"
SNAPSHOT = f"/research/assets/{SLUG}/calculation.json"
MARKET = json.loads((HERE.parent / "routes-2026-11/verify/network_hint_examples.json").read_text())
CASE = next(row for row in MARKET["cases"] if row["id"] == "europe_fra_bcn")


def build():
    data = json.loads((HERE / "calculation.json").read_text())
    s, r = data["scenario"], data["route"]
    eur = s["currency"]
    load = f'{n(s["load_factor"] * 100)}%'
    period = T("Ноябрь 2026 года", "November 2026", "November 2026")
    cost = money(data["cost_total_eur"], eur)
    fare = money(data["breakeven_fare_eur"], eur, d=2)
    cask = money(data["cask_euro_cents"] / 100, eur, d=3)
    cask_cents = n(data["cask_euro_cents"], 1)
    km = n(data["distance_km"], 1)
    seats, pax = n(r["seats"]), n(r["pax"])
    hours, fuel = n(r["block_h"], 2), n(r["fuel_kg"] / 1000, 2)
    default_share = n(data["default_share"] * 100, 1)
    market_pax = n(CASE["result"]["market_pax"])
    year = e(CASE["period"]["key"])
    title = report.article_title(SLUG).removesuffix(" · FlightCost")
    calculator = (f'/{report.LANG}/calc?o={s["origin"]}&d={s["destination"]}'
                  f'&ac={s["aircraft"]}&load={s["load_factor"] * 100:.0f}'
                  f'&month={s["month"]}&cur={eur}')
    source = report.Sources(HERE)
    source.step.update({
        "calc": (SNAPSHOT, T("Снимок расчёта FlightCost", "FlightCost calculation snapshot", "FlightCost-Berechnungssnapshot")),
        "fuel": (f"/{report.LANG}/research/fuel-2026-10", T("Методика цены топлива", "Fuel-price methodology", "Methodik für Kraftstoffpreise")),
        "lease": (data["lease"]["source"], "IBA / ICLG · A320-200 · 2026 Q1"),
        "toir": (f"/{report.LANG}/research/toir", T("ТОиР по Form 41", "Form 41 maintenance", "Wartung nach Form 41")),
        "market": (f"/{report.LANG}/research/routes-2026-11", T("Рейтинг пар аэропортов FlightCost", "FlightCost airport-pair ranking", "FlightCost-Rangliste der Flughafenpaare")),
        "eurostat": ("https://ec.europa.eu/eurostat/cache/metadata/en/avia_pa_esms.htm",
                     "Eurostat · Air transport measurement"),
    })
    cite = source.cite
    calc_ref = cite("calc")
    scope = T(
        f"При загрузке {load} рейс Франкфурт — Барселона в ноябре 2026 года обходится по модели в {cost}. При {pax} пассажирах средняя выручка на человека должна составить {fare}, чтобы покрыть затраты рейса.",
        f"At {load} load, the model puts a Frankfurt–Barcelona flight in November 2026 at {cost}. With {pax} passengers, average revenue of {fare} per passenger covers that flight's costs.",
        f"Bei {load} Auslastung kostet der Flug Frankfurt–Barcelona im November 2026 laut Modell {cost}. Bei {pax} Passagieren deckt ein durchschnittlicher Erlös von {fare} pro Person die Flugkosten.",
    )
    cards = (
        (cost, T("Затраты на рейс в одну сторону", "Cost of one flight", "Kosten eines einfachen Flugs")),
        (fare, T("Выручка на пассажира для покрытия затрат", "Revenue per passenger to break even", "Kostendeckender Erlös pro Passagier")),
        (cask, T("Затраты на предлагаемое кресло на километр", "Cost per available seat kilometre", "Kosten pro angebotenem Sitzplatzkilometer")),
    )
    kpis = '<div class="verdict">' + "".join(
        f'<div><b>{value}</b><span>{e(label)}</span></div>' for value, label in cards
    ) + "</div>"
    setup = T(
        f"Мы считаем вылет из аэропорта Франкфурта (FRA / EDDF) в Барселону–Эль-Прат (BCN / LEBL) на A320 с {seats} креслами. Модель округляет {load} загрузки до {pax} пассажиров. Расчётная дистанция — {km} км, время от стоянки до стоянки — {hours} ч, расход топлива — {fuel} т.",
        f"We model an A320 with {seats} seats flying from Frankfurt (FRA / EDDF) to Barcelona–El Prat (BCN / LEBL). The model rounds {load} load to {pax} passengers. Modelled distance is {km} km, gate-to-gate time is {hours} hours and fuel burn is {fuel} tonnes.",
        f"Wir rechnen mit einem A320 mit {seats} Sitzen von Frankfurt (FRA / EDDF) nach Barcelona–El Prat (BCN / LEBL). Das Modell rundet {load} Auslastung auf {pax} Passagiere. Die berechnete Strecke beträgt {km} km, die Zeit von Position zu Position {hours} Stunden und der Kraftstoffverbrauch {fuel} Tonnen.",
    )
    cost_text = T(
        f"Тариф безубыточности делит затраты на число летящих пассажиров. Затраты на кресло-километр (CASK) делят ту же сумму на все предложенные кресла и километры маршрута. При этих входах CASK составляет {cask_cents} евроцента.",
        f"The break-even fare divides flight cost by passengers on board. Cost per available seat kilometre (CASK) divides the same cost by all seats offered and the route distance. Here CASK is {cask_cents} euro cents.",
        f"Der kostendeckende Tarif teilt die Flugkosten durch die Anzahl der Passagiere an Bord. Die Kosten pro angebotenem Sitzplatzkilometer (CASK) teilen denselben Betrag durch alle angebotenen Sitze und die Streckenlänge. Hier beträgt der CASK {cask_cents} Eurocent.",
    )
    formulas = (
        T("Затраты на рейс", "Flight cost", "Flugkosten") + " = " +
        T("сумма статей ниже", "sum of the items below", "Summe der folgenden Positionen"),
        T("Тариф безубыточности", "Break-even fare", "Kostendeckender Tarif") + f" = {cost} ÷ {pax} = {fare}",
        f"CASK = {cost} ÷ ({seats} × {km} km) ≈ {cask}",
    )
    formula = '<p class="formula">' + "<br>".join(formulas) + "</p>"
    labels = {
        "fuel": ("Топливо", "Fuel", "Kraftstoff"),
        "airport_charges": ("Аэропортовые сборы", "Airport charges", "Flughafenentgelte"),
        "maintenance": ("Техническое обслуживание и ремонт", "Maintenance and repair", "Wartung und Instandhaltung"),
        "crew": ("Экипаж", "Crew", "Besatzung"),
        "ownership": ("Владение самолётом", "Aircraft ownership", "Flugzeugbereitstellung"),
        "distribution": ("Дистрибуция и продажи", "Distribution and sales", "Vertrieb und Verkauf"),
        "ground_handling": ("Наземное обслуживание", "Ground handling", "Bodenabfertigung"),
        "enroute": ("Маршрутная аэронавигация", "En-route navigation", "Streckennavigation"),
        "terminal": ("Терминальная аэронавигация", "Terminal navigation", "Terminalnavigation"),
    }
    references = {"fuel": "fuel", "ownership": "lease", "maintenance": "toir"}
    provenance = {
        "source": T("Опубликованная ставка", "Published rate", "Veröffentlichter Satz"),
        "derived": T("Расчёт", "Calculated", "Berechnet"),
        "default": T("Допущение", "Default assumption", "Standardannahme"),
    }
    table_rows = "".join(
        f'<tr><td>{e(T(*labels[item["item"]]))}</td><td>{money(item["eur"], eur)}</td>'
        f'<td>{e(provenance[item["prov"]])}{cite(references.get(item["item"], "calc"))}</td></tr>'
        for item in data["cost"]
    )
    table = (
        '<div class="tw"><table><thead><tr>'
        + "".join(f"<th>{e(label)}</th>" for label in (
            T("Статья затрат", "Cost item", "Kostenposition"), T("На рейс", "Per flight", "Pro Flug"),
            T("Основа", "Basis", "Grundlage"),
        )) + f"</tr></thead><tbody>{table_rows}</tbody></table></div>"
    )
    market_text = T(
        f"В европейском ряду FlightCost за {year} год у пары аэропортов FRA–BCN было {market_pax} пассажирских сегментов в обе стороны. Один сегмент — один перелёт пассажира между этими аэропортами. Годовой объём даёт масштаб рынка, а загрузку отдельного рейса мы задаём в сценарии.",
        f"The FlightCost European series records {market_pax} passenger segments in both directions for FRA–BCN in {year}. A segment is one passenger flight between these airports. The annual count gives the scale of the market. We set the load of the individual flight in the scenario.",
        f"Die europäische FlightCost-Reihe weist für FRA–BCN im Jahr {year} in beiden Richtungen {market_pax} Passagiersegmente aus. Ein Segment entspricht dem einzelnen Flug einer Person zwischen diesen Flughäfen. Die Jahreszahl zeigt die Marktgröße. Die Auslastung des einzelnen Flugs ist eine Szenarioannahme.",
    )
    check = T(
        f'Снимок от {s["as_of"]}, месяц вылета — {period.lower()}. Расчёт использует типовую компоновку, средний налёт парка {n(data["monthly_hours"])} ч в месяц и общие условия начисления. {default_share}% затрат относятся к статьям с параметрами по умолчанию. Для цены топлива в Европе модель использует прокси по споту Мексиканского залива. Запасной аэродром не задан, поэтому расчёт предельной нагрузки следует уточнять перед планированием рейса.',
        f'Snapshot dated {s["as_of"]}, departure month {period}. The run uses a standard layout, {n(data["monthly_hours"])} hours of monthly aircraft use and default charging conditions. {default_share}% of costs come from items with default assumptions. The European fuel price uses a Gulf Coast spot proxy. The alternate airport is unspecified, so the payload limit needs a separate check for flight planning.',
        f'Snapshot vom {s["as_of"]}, Abflugmonat {period}. Die Rechnung verwendet eine Standardbestuhlung, {n(data["monthly_hours"])} monatliche Einsatzstunden und allgemeine Entgeltbedingungen. {default_share}% der Kosten entfallen auf Positionen mit Standardannahmen. Für den europäischen Kraftstoffpreis nutzt das Modell den Spotpreis an der US-Golfküste als Näherung. Ein Ausweichflughafen ist nicht angegeben. Für die Flugplanung muss die Nutzlastgrenze separat geprüft werden.',
    )
    how_to = T(
        "Кнопка задаёт маршрут, тип самолёта, загрузку, месяц и EUR. Онлайн-калькулятор берёт актуальные справочники и настройки рабочего места, поэтому его сумма может отличаться от датированного снимка.",
        "The link sets the route, aircraft, load, month and EUR. The live calculator uses current reference data and workspace settings, so its total can differ from the dated snapshot.",
        "Der Link setzt Strecke, Flugzeugtyp, Auslastung, Monat und EUR. Der Rechner verwendet aktuelle Referenzdaten und Einstellungen des Arbeitsbereichs. Das Ergebnis kann daher vom datierten Snapshot abweichen.",
    )
    conclusion = T(
        "Для оценки своего рейса начните с числа кресел, загрузки и цены топлива. При тех же расходах меньшее число пассажиров повышает тариф безубыточности.",
        "For your own route, start with seat count, load and fuel price. With the same flight cost, fewer passengers raise the break-even fare.",
        "Für Ihre eigene Strecke sind Sitzanzahl, Auslastung und Kraftstoffpreis die wichtigsten Eingaben. Bei gleichen Flugkosten steigt der kostendeckende Tarif, wenn weniger Passagiere mitfliegen.",
    )
    cta = T("Открыть пример в калькуляторе", "Open this example in the calculator", "Beispiel im Rechner öffnen")
    report_label = T("Проверка расчёта и источники", "Calculation check and sources", "Rechenprüfung und Quellen")
    market_ref = cite("market", "eurostat")
    code = (f'fca --db snapshot.db econ {s["origin"]} {s["destination"]} --ac {s["aircraft"]}'
            f' --lf {s["load_factor"]} --as-of {s["as_of"]} --month {s["month"]}')
    reproducible = T(
        "Команда для повтора на том же снимке базы FlightCost",
        "Command to reproduce against the same FlightCost database snapshot",
        "Befehl zur Wiederholung mit demselben FlightCost-Datenbanksnapshot",
    )
    body = (
        report.ARTICLE_CSS + f'<h1>{e(title)}</h1>{report.calc_badge(SLUG)}'
        f'<p class="lead">{scope}{calc_ref}</p>{kpis}'
        f'<section><h2>{T("Как считаем один рейс", "How we calculate one flight", "So berechnen wir einen Flug")}</h2>'
        f'<p>{e(setup)}{calc_ref}</p><p>{e(cost_text)}</p>{formula}{table}</section>'
        f'<section><h2>{T("Размер рынка FRA–BCN", "Size of the FRA–BCN market", "Größe des Marktes FRA–BCN")}</h2>'
        f'<p>{e(market_text)}{market_ref}</p></section>'
        f'<section><h2>{T("Повторить сценарий", "Try this scenario", "Szenario ausprobieren")}</h2>'
        f'<p>{report.mark("in_calc")} {e(conclusion)}</p>'
        f'<p>{e(how_to)}</p><p><a href="{e(calculator)}">{e(cta)}</a></p></section>'
        f'<details><summary>{e(report_label)}</summary><p>{e(check)}{calc_ref}</p>'
        f'<p>{e(reproducible)} <code>{e(code)}</code></p>{source.html()}</details>'
    )
    return report.page(report.article_title(SLUG), body)


if __name__ == "__main__":
    report.write_all(HERE, SLUG, build)
