"""Frozen Frankfurt fleet search. Keep the preset separate from the November editor example."""
from . import seo
from .pickbase import DEFAULT_HOURS
from .probe import probe_url

# 2026-12-26, mode=fleet, kind=best. Annual hours, EUR after lease, same plan under fare stress.
RESULTS = {
    "all": (21, 68, 10798.59527885236, 142785152.70927632, 31694348.571112193),
    "observed": (21, 68, 10798.51890800486, 130049296.41295691, 27156121.899739385),
    "strict": (20, 66, 10794.136504130041, 128762170.97122817, 27303383.099566974),
}
FREQUENCIES = {
    "BRU": 5, "ARN": 4, "BUD": 4, "OSL": 4, "ZRH": 4, "BLQ": 3, "DRS": 3, "DUS": 3,
    "EDI": 3, "GOT": 3, "GRZ": 3, "GVA": 3, "HAJ": 3, "KRK": 3, "LUX": 3, "LYS": 3,
    "MRS": 3, "NCE": 3, "TLL": 3, "VCE": 3,
}
CITIES = {
    "ru": (
        "Брюссель", "Стокгольм", "Будапешт", "Осло", "Цюрих", "Болонья", "Дрезден",
        "Дюссельдорф", "Эдинбург", "Гётеборг", "Грац", "Женева", "Ганновер", "Краков",
        "Люксембург", "Лион", "Марсель", "Ницца", "Таллин", "Венеция",
    ),
    "en": (
        "Brussels", "Stockholm", "Budapest", "Oslo", "Zurich", "Bologna", "Dresden",
        "Düsseldorf", "Edinburgh", "Gothenburg", "Graz", "Geneva", "Hanover", "Kraków",
        "Luxembourg", "Lyon", "Marseille", "Nice", "Tallinn", "Venice",
    ),
    "de": (
        "Brüssel", "Stockholm", "Budapest", "Oslo", "Zürich", "Bologna", "Dresden",
        "Düsseldorf", "Edinburgh", "Göteborg", "Graz", "Genf", "Hannover", "Krakau",
        "Luxemburg", "Lyon", "Marseille", "Nizza", "Tallinn", "Venedig",
    ),
}
CASE = "fra-3-a320"


def preset():
    return dict(base="FRA", ac="A320", fleet=3, layout="*", hub_only=True, util=DEFAULT_HOURS / 12,
                lf=.9, fare_conv=1.25, fare_mult=1,
                freqs={"FRA-" + k: v for k, v in FREQUENCIES.items()})


TEXT = {
    "ru": {
        "intro": "Выберите базу, задайте парк или укажите готовые линии. FlightCost сравнит варианты по годовому результату после лизинга и покажет, что изменится при снижении тарифов.",
        "tasks": [
            ("Подобрать сеть из базы", "Выбрать направления, частоты и состав парка для одного аэропорта."),
            ("Подобрать линии под парк", "Найти направления и частоты для трёх A320 во Франкфурте или задать свой парк."),
            ("Сравнить типы ВС", "Узнать, сколько самолётов каждого типа нужно для 20 линий из примера."),
        ],
        "title": "Куда летать из Франкфурта на трёх A320?",
        "lead": "Из 468 направлений модель выбрала 20 при строгом отборе. Три самолёта выполняют 66 оборотов в неделю. Один оборот — это рейс из Франкфурта и обратный рейс.",
        "results": "Как меняется план при разных требованиях к данным",
        "headers": ("Данные", "Линий", "Об./нед.", "Часы/год", "Итог", "При снижении тарифов"),
        "modes": ("Все доступные данные", "Наблюдаемый рынок", "Строгий отбор"),
        "unit": "Срез на 26 декабря 2026 года. Итог после лизинга за типовой год, млн EUR. Нажмите на название режима, чтобы повторить подбор на текущих данных.",
        "routes": "Обороты в неделю из FRA при строгом отборе",
        "explain": "В строгом режиме три A320 используют 10 794 из 10 800 доступных часов. При таком плотном плане особенно важно проверить слоты, время на земле и смены экипажей.",
        "risk": "На 17 из 20 линий выборка цен неполная хотя бы в одну сторону. При снижении тарифов на 10–50% с теми же частотами и спросом итог падает со 128,8 до 27,3 млн EUR. Три линии дают отрицательный вклад до лизинга — Эдинбург, Ганновер и Дюссельдорф.",
        "action": "Повторить строгий отбор",
        "notes": "Исходные данные и расчёт",
        "details": [
            "По 170 кресел на борт. Годовой лимит до резерва — 4 000 ч. После резерва 10% остаётся 3 600 ч на самолёт и 10 800 ч на парк. Свободно 5,9 ч сверх резерва.",
            "Ищем от 3 до 14 оборотов в неделю на линию без закреплённых рейсов. Ограничиваем загрузку 90%, долю рынка 15%. Для оценки среднего чека умножаем минимальный тариф на 1,25. Совокупный вклад линий за вычетом лизинга даёт 136 408 516 − 7 646 345 = 128 762 171 EUR за год.",
            "Все данные допускают модельные цены и спрос. Для наблюдаемого рынка нужны поток по паре аэропортов и цены в обе стороны или средний оплаченный тариф. Строгий отбор требует подтверждённого потока и наблюдаемых частот в обоих направлениях. После расчёта план и допущения можно скачать в Excel.",
        ],
        "range": "Почему в плане нет Бостона и Монреаля?",
        "reason": "У A320-214 со штатными баками 24 209 л топлива при плотности 0,785 кг/л дают 19 004 кг. В контрольном расчёте без пассажиров требуется 19 686 кг до Бостона и 19 558 кг до Монреаля с учтённым резервом. Обе линии превышают вместимость баков. При строгом отборе Монреаль отсеивается ещё раньше из-за нехватки цен.",
        "limits": "Это модельный сценарий. Ветер и топливо до запасного аэродрома не заданы. Слоты, расписание и смены экипажей требуют отдельной проверки.",
    },
    "en": {
        "intro": "Start with a hub, an existing fleet or a fixed route network. FlightCost compares annual results after leasing costs and shows how lower fares would affect each plan.",
        "tasks": [
            ("Plan from a hub", "Compare aircraft types, fleet sizes, destinations and weekly frequencies from one airport."),
            ("Find routes for a fleet", "Choose routes for three A320s in Frankfurt or enter your own fleet."),
            ("Compare aircraft types", "Keep the 20 routes and frequencies in the example and see how many aircraft each type needs."),
        ],
        "title": "Where should three A320s fly from Frankfurt?",
        "lead": "With strict selection, the model picked 20 of 468 destinations and 66 round trips per week. Each round trip includes one flight from Frankfurt and a return flight.",
        "results": "How data requirements change the plan",
        "headers": ("Data", "Routes", "Trips/week", "Hours/year", "Result", "Lower fares"),
        "modes": ("All available data", "Observed market", "Strict selection"),
        "unit": "26 December 2026. Annual result after leasing costs, EUR million. Select a data option to rerun the search with current data.",
        "routes": "Weekly round trips from FRA under strict selection",
        "explain": "With strict selection the three A320s use 10,794 of 10,800 available hours. Check slots, turnaround times and crew rosters before committing to this schedule.",
        "risk": "On 17 of 20 routes the fare sample is incomplete in at least one direction. Cutting fares by 10–50% at the same frequencies and demand reduces the annual result from EUR 128.8 million to EUR 27.3 million. Edinburgh, Hanover and Düsseldorf make a loss before leasing costs in this scenario.",
        "action": "Rerun strict selection",
        "notes": "Inputs and calculation",
        "details": [
            "Each aircraft has 170 seats. A 10% reserve against 4,000 annual hours leaves 3,600 hours per aircraft and 10,800 hours for the fleet. Only 5.9 hours remain outside the reserve.",
            "Each route gets 3 to 14 weekly round trips with no preassigned flights. Load factor is capped at 90% and market share at 15%. We multiply minimum fares by 1.25 to estimate average fares. Annual result equals route contribution less fleet lease costs, or EUR 136,408,516 − 7,646,345 = 128,762,171.",
            "All available data allows modelled fares and demand. Observed market requires airport-pair traffic and fares in both directions or an average paid fare. Strict selection requires confirmed traffic and observed frequencies in both directions. Download the plan and assumptions in Excel after running the calculation.",
        ],
        "range": "Why are Boston and Montreal missing?",
        "reason": "The A320-214’s standard tanks hold 24,209 litres, or 19,004 kg at 0.785 kg/litre. Even with no passengers, the model requires 19,686 kg to Boston and 19,558 kg to Montreal including reserves. Both exceed tank capacity. Strict selection filters out Montreal earlier because fare data is insufficient.",
        "limits": "This is a model scenario. Wind and fuel to an alternate airport are unspecified. Slots, timetables and crew rosters require separate checks.",
    },
    "de": {
        "intro": "Starten Sie mit einer Basis, einer Flotte oder festen Strecken. FlightCost vergleicht das Jahresergebnis nach Leasingkosten und zeigt, wie sich niedrigere Tarife auf den Plan auswirken.",
        "tasks": [
            ("Netz ab einer Basis planen", "Flugzeugtypen, Flottengröße, Ziele und Frequenzen ab einem Flughafen vergleichen."),
            ("Strecken für eine Flotte finden", "Drei A320 ab Frankfurt einsetzen oder eine eigene Flotte angeben."),
            ("Flugzeugtypen vergleichen", "Die Frequenzen der 20 Beispielstrecken beibehalten und den Flottenbedarf je Typ ermitteln."),
        ],
        "title": "Welche Ziele lohnen sich für drei A320 ab Frankfurt?",
        "lead": "Bei strenger Auswahl ergeben sich 20 von 468 Zielen und 66 Umläufe pro Woche. Ein Umlauf umfasst den Hinflug ab Frankfurt und den Rückflug.",
        "results": "Wie die Datenanforderungen das Netz verändern",
        "headers": ("Daten", "Strecken", "Umläufe/Woche", "Stunden/Jahr", "Ergebnis", "Niedrigere Tarife"),
        "modes": ("Alle verfügbaren Daten", "Beobachteter Markt", "Strenge Auswahl"),
        "unit": "26. Dezember 2026. Jahresergebnis nach Leasingkosten in Mio. EUR. Wählen Sie einen Modus für eine neue Berechnung mit aktuellen Daten.",
        "routes": "Wöchentliche Umläufe ab FRA bei strenger Auswahl",
        "explain": "Bei strenger Auswahl nutzen die drei A320 10.794 von 10.800 verfügbaren Stunden. Slots, Bodenzeiten und Dienstpläne müssen gesondert geprüft werden.",
        "risk": "Bei 17 der 20 Strecken ist die Tarifstichprobe in mindestens einer Richtung unvollständig. Bei 10–50 % niedrigeren Tarifen und gleichen Frequenzen und Passagierzahlen sinkt das Jahresergebnis von 128,8 auf 27,3 Mio. EUR. Edinburgh, Hannover und Düsseldorf verursachen dann schon vor Leasingkosten Verluste.",
        "action": "Strenge Auswahl wiederholen",
        "notes": "Annahmen und Berechnung",
        "details": [
            "Jedes Flugzeug hat 170 Sitze. Von 4.000 Blockstunden pro Jahr bleiben nach 10 % Reserve 3.600 Stunden pro Flugzeug und 10.800 für die Flotte. Über die Reserve hinaus bleiben 5,9 Stunden frei.",
            "Je Strecke sind 3 bis 14 Umläufe pro Woche möglich. Es gibt keine vorgegebenen Flüge. Die Auslastung ist auf 90 % und der Marktanteil auf 15 % begrenzt. Für den Durchschnittstarif multiplizieren wir den Mindestpreis mit 1,25. Nach Abzug des Leasings ergibt sich ein Jahresergebnis von 136.408.516 − 7.646.345 = 128.762.171 EUR.",
            "Alle verfügbaren Daten erlauben geschätzte Tarife und Nachfrage. Der beobachtete Markt erfordert Passagierzahlen für das Flughafenpaar und Tarife in beiden Richtungen oder einen bezahlten Durchschnittspreis. Die strenge Auswahl verlangt bestätigte Passagierzahlen und beobachtete Frequenzen in beiden Richtungen. Plan und Annahmen stehen nach der Berechnung als Excel-Datei bereit.",
        ],
        "range": "Warum fehlen Boston und Montreal?",
        "reason": "Die Standardtanks des A320-214 fassen 24 209 Liter, bei 0,785 kg/l also 19 004 kg. Selbst ohne Passagiere benötigt das Modell einschließlich Reserven 19 686 kg nach Boston und 19 558 kg nach Montreal. Beide Werte überschreiten die Tankkapazität. Bei strenger Auswahl entfällt Montreal bereits wegen fehlender Tarifdaten.",
        "limits": "Modellrechnung ohne Windangabe und ohne Treibstoff zum Ausweichflughafen. Slots, Flugzeiten und Dienstpläne sind gesondert zu prüfen.",
    },
}


def render(lang, *, probe):
    t = TEXT[lang]

    def link(mode, evidence="strict"):
        url = f"/{lang}/calc?mode=net&pick={mode}&cur=EUR"
        if mode != "base":
            url += f"&case={CASE}"
        if mode == "fleet":
            url += "&evidence=" + evidence
        return seo.esc(probe_url(url) if probe else url)

    aircraft_url = f"/{lang}/type/A320"
    if probe:
        aircraft_url = probe_url(aircraft_url)
    tasks = "".join(
        f'<a href="{link(mode)}"><b>{title} ↗</b><span>{desc}</span></a>'
        for mode, (title, desc) in zip(("base", "fleet", "type"), t["tasks"], strict=True))
    heads = "".join(f'<th scope="col">{s}</th>' for s in t["headers"])
    rows = []
    for name, (key, (count, trips, hours, result, stress)) in zip(t["modes"], RESULTS.items(), strict=True):
        cells = [count, trips, seo.num(hours, lang, 0), seo.num(result / 1e6, lang, 1),
                 seo.num(stress / 1e6, lang, 1)]
        values = "".join(f'<td data-label="{label}">{v}</td>'
                         for label, v in zip(t["headers"][1:], cells, strict=True))
        rows.append(f'<tr><th scope="row"><a href="{link("fleet", key)}">{name} ↗</a></th>{values}</tr>')
    routes = "".join(f"<span><small>{code}</small> {city} <b>× {freq}</b></span>"
                     for (code, freq), city in zip(FREQUENCIES.items(), CITIES[lang], strict=True))
    details = "".join(f"<p>{p}</p>" for p in t["details"])
    return f"""
<p class="lead">{t["intro"]}</p>
<div class="planner-tasks">{tasks}</div>
<section id="{CASE}">
<h2>{t["title"]}</h2>
<p>{t["lead"]}</p>
<h3>{t["routes"]}</h3>
<div class="planner-lines">{routes}</div>
<h3>{t["results"]}</h3>
<p class="dim">{t["unit"]}</p>
<div class="tw"><table class="planner-table"><thead><tr>{heads}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<p>{t["explain"]}</p><p>{t["risk"]}</p>
<a class="cta" href="{link('fleet')}">{t["action"]}</a>
<details><summary>{t["notes"]}</summary>{details}</details>
<details><summary>{t["range"]}</summary><p>{t["reason"]}</p>
<a href="{seo.esc(aircraft_url)}">Airbus A320-214 · WV017</a></details>
<p class="dim">{t["limits"]}</p>
</section>"""
