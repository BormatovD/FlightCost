"""Recalculate the selected network schedule in Excel from its server snapshot."""

from collections import Counter
from io import BytesIO
from math import ceil

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.worksheet.page import PageMargins

from .arena_xlsx import INVALID_XML, MAX_CELL_LENGTH, _is_web_link
from .network import DIST_RATE

FONT = "IBM Plex Sans"
TEXT = Font(name=FONT, size=10, color="242424")
TITLE = Font(name=FONT, size=14, bold=True, color="242424")
HEAD = Font(name=FONT, size=10, bold=True, color="FFFFFF")
TOTAL = Font(name=FONT, size=10, bold=True, color="242424")
INPUT = Font(name=FONT, size=10, color="205BB9")
LINK = Font(name=FONT, size=10, color="16683D")
SOURCE = Font(name=FONT, size=10, color="595959")
RULE = Border(bottom=Side(style="thin", color="C5CED8"))
HEAD_FILL = PatternFill("solid", fgColor="30363D")
INPUT_FILL = PatternFill("solid", fgColor="FFF4D8")
TOTAL_FILL = PatternFill("solid", fgColor="E5F5EC")
WARN_FILL = PatternFill("solid", fgColor="FCE8D5")
WARN_FONT = Font(name=FONT, size=10, bold=True, color="854300")
BODY_ALIGNMENT = Alignment(vertical="center", wrap_text=True)
HEAD_ALIGNMENT = Alignment(horizontal="center", vertical="center", wrap_text=True)

NUM = "#,##0.0;(#,##0.0);0.0"
COUNT = "#,##0;(#,##0);0"
EUR = COUNT
PCT = "0.0%;(0.0%);0.0%"
RATE = "#,##0.000;(#,##0.000);0.000"
DIFF = "#,##0.00;(#,##0.00);0.00"
FIRST_LINE = 7


def _value(sheet, row, col, value, fmt=None, *, font=TEXT, fill=None):
    cell = sheet.cell(row, col)
    if isinstance(value, str):
        cell.value = INVALID_XML.sub("", value)[:MAX_CELL_LENGTH]
        cell.data_type = "s"
    else:
        cell.value = value
    cell.font, cell.alignment = font, BODY_ALIGNMENT
    if fmt:
        cell.number_format = fmt
    if fill:
        cell.fill = fill
    return cell


def _formula(sheet, row, col, formula, fmt=NUM, *, cross=False, total=False):
    cell = _value(sheet, row, col, None, fmt, font=TOTAL if total else LINK if cross else TEXT,
                  fill=TOTAL_FILL if total else None)
    cell.value = "=" + formula
    return cell


def _source_link(cell):
    if isinstance(cell.value, str) and _is_web_link(cell.value):
        cell.hyperlink = cell.value
        cell.font = Font(name=FONT, size=10, color="157FB0", underline="single")


def _row(sheet, row, values, formats=(), *, start=2, font=TEXT, fill=None):
    lines = 1
    for offset, value in enumerate(values):
        col = start + offset
        _value(sheet, row, col, value, formats[offset] if offset < len(formats) else None,
               font=font, fill=fill)
        if isinstance(value, str):
            width = max(6, sheet.column_dimensions[get_column_letter(col)].width - 3)
            lines = max(lines, sum(max(1, ceil(len(line) / width)) for line in value.split("\n")))
    sheet.row_dimensions[row].height = min(150, lines * 14)


def _heading(sheet, row, labels, *, start=2):
    height = sheet.row_dimensions[row].height or 0
    _row(sheet, row, labels, start=start, font=HEAD, fill=HEAD_FILL)
    sheet.row_dimensions[row].height = max(height, sheet.row_dimensions[row].height)
    for col in range(start, start + len(labels)):
        sheet.cell(row, col).alignment = HEAD_ALIGNMENT


def _sheet(book, name, title, widths):
    sheet = book.create_sheet(name)
    sheet.sheet_view.showGridLines = False
    sheet.sheet_format.defaultRowHeight = 14
    sheet.column_dimensions["A"].width = 2.8
    for col, width in enumerate(widths, 2):
        sheet.column_dimensions[get_column_letter(col)].width = width
    _value(sheet, 2, 2, title, font=TITLE).alignment = Alignment(vertical="center")
    sheet.row_dimensions[2].height = 23
    for col in range(2, 2 + len(widths)):
        sheet.cell(2, col).border = RULE
    _value(sheet, 3, 2, name, font=SOURCE)
    return sheet


def _note(sheet, row, end, value, *, height=28, warning=False):
    # A note spans empty cells so source descriptions remain visible in print.
    sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=end)
    _value(sheet, row, 2, value, font=WARN_FONT if warning else SOURCE)
    sheet.row_dimensions[row].height = height


def _ref(sheet, address):
    return f"{quote_sheetname(sheet.title)}!{address}"


def _plan_kind(plan, t):
    if plan.get("kind") == "robust":
        return t("Подбор по консервативным тарифам", "Optimized at conservative fares")
    if plan.get("kind") == "base":
        return t("Подбор по базовым тарифам", "Optimized at baseline fares")
    return {
        "type": t("Заданная сеть и частоты", "Fixed routes and frequencies"),
        "best": t("Заданный парк", "Fixed fleet"),
        "one": t("Не более одной новой линии", "At most one new route"),
        "existing": t("Только исходные линии", "Existing routes only"),
        "original": t("Исходный план", "Original plan"),
        "unlocked": t("Без фиксации частот", "Without frequency locks"),
    }.get(plan.get("kind"), plan.get("kind"))


def _evidence_mode(cfg, t):
    return {
        "all": (t("Все доступные данные", "All available data"),
                t("Допускаются оценки.", "Estimates are allowed.")),
        "observed": (t("Наблюдаемый рынок", "Observed market"),
                     t("Нужны численный ряд потока и наблюдаемая цена в обе стороны или данные DB1C. "
                       "Допускаются вторичные ряды потока и исторические частоты.",
                       "A traffic series and observed fares in both directions or DB1C data are required. "
                       "Secondary traffic series and historical frequencies are allowed.")),
        "strict": (t("Строгий отбор", "Strict selection"),
                   t("Нужны подтверждённый поток, цены и наблюдения частот в обе стороны.",
                     "Confirmed traffic, fares and observed frequencies in both directions are required.")),
    }.get(cfg.get("evidence"), (t("Режим не записан", "Mode not recorded"), None))


def _competition(line, t):
    count = line.get("comp")
    kind = line.get("compKind")
    if kind is None and (count is None or count == 0) and all(
        leg.get("comp_week") is None for leg in line["legs"]
    ):
        kind = "missing"
    label = {
        "observed": t("Прямые наблюдения", "Direct observations"),
        "historical": t("Исторические частоты", "Historical frequencies"),
        "partial": t("Частичные данные", "Partial coverage"),
        "missing": t("Нет данных", "No data"),
    }.get(kind, t("Статус не записан", "Status not recorded"))
    return (None if kind == "missing" else count), label


def _assumptions(sheet, cfg, plan, t, stress):
    mode, basis = _evidence_mode(cfg, t)
    _row(sheet, 4, (t("Режим отбора", "Evidence mode"), mode))
    sheet.merge_cells("D4:J4")
    _value(sheet, 4, 4, basis, font=SOURCE)
    _heading(sheet, 5, (t("Параметр", "Parameter"), t("Значение", "Value"),
                        t("Пояснение", "Basis")))
    yes_no = {True: t("Да", "Yes"), False: t("Нет", "No")}
    settings = (
        (t("Самолётов", "Aircraft"), plan["n"], COUNT, True, ""),
        (t("Налёт на борт, ч/год", "Hours per aircraft per year"), cfg["hours"], NUM, True,
         t("До вычета резерва", "Before reserve")),
        (t("Резерв налёта", "Hours reserve"), cfg["reserve"] / 100, PCT, True, ""),
        (t("Предел доли рынка", "Maximum market share"), cfg["share"] / 100, PCT, True, ""),
        (t("Предел пассажиров на рейс", "Passenger limit per flight"), None if cfg.get("pax") == 1000 else cfg.get("pax"), NUM, True,
         t("Пустая ячейка снимает этот предел", "Leave blank for no additional limit")),
        (t("Предел загрузки кресел", "Maximum load factor"), cfg["lf"] / 100, PCT, True, ""),
        (t("Лизинг борта, EUR/мес.", "Monthly lease per aircraft, EUR"), plan["lease"], EUR, True,
         plan.get("leaseSrc")),
        (t("Множитель к чеку", "Fare multiplier"), cfg.get("mult") if cfg.get("mult") is not None else 1,
         RATE, True, ""),
        (t("Снижение спроса", "Demand downside"), 0.1, PCT, True,
         t("На эту долю снижается число перевезённых пассажиров, частоты сохраняются",
           "Carried passengers fall by this share and frequencies stay unchanged")),
        (t("Комиссия за дистрибуцию", "Distribution fee"), DIST_RATE, PCT, False,
         t("Доля выручки", "Share of revenue")),
        (t("Месяцев в году", "Months per year"), 12, COUNT, False, ""),
        (t("Недель в году", "Weeks per year"), None, RATE, False,
         t("365,25 дня в году", "365.25 days per year")),
        (t("Мин. оборотов на линию в неделю", "Minimum weekly round trips"), cfg["min"], COUNT, False,
         t("Границы исходного подбора", "Bounds used in the original search")),
        (t("Макс. оборотов на линию в неделю", "Maximum weekly round trips"), cfg["maxFreq"], COUNT, False, ""),
        (t("Макс. бортов при подборе", "Maximum aircraft in search"), cfg["max"], COUNT, False, ""),
        (t("Разрешены оценочные данные", "Estimated data allowed"), yes_no[cfg["estimated"]], None, False, ""),
        (t("Разрешена модель потока", "Demand model allowed"), yes_no.get(cfg.get("model")), None, False, ""),
    )
    mode = cfg.get("mode")
    if mode in ("type", "fleet"):
        settings = list(settings)
        settings[14] = ((t("Минимальный парк по налёту", "Minimum fleet by block hours"), plan["n"], COUNT, False,
                         t("Все линии и частоты заданы", "All routes and frequencies fixed")) if mode == "type" else
                        (t("Задано бортов", "Fixed fleet"), cfg["max"], COUNT, False,
                         t("Лизинг за весь парк", "Lease on the entire fleet")))
    refs = {}
    keys = ("fleet", "hours", "reserve", "share", "pax", "lf", "lease", "mult", "drop",
            "dist", "months", "weeks", "min", "maxFreq", "max", "estimated", "model")
    for row, (key, (name, value, fmt, edit, note)) in enumerate(zip(keys, settings), 6):
        refs[key] = _ref(sheet, f"$C${row}")
        _row(sheet, row, (name, value, note), (None, fmt))
        if edit:
            _value(sheet, row, 3, value, fmt, font=INPUT, fill=INPUT_FILL)
    _row(sheet, 23, (t("Исключить расчётные тарифы", "Exclude modelled fares"),
                     yes_no[cfg.get("noFormulaFares", not cfg["estimated"])],
                     t("При включении исключаются оценки по региону, смеси с моделью и перенос цены с обратного направления",
                       "When enabled, excludes regional estimates, blended fares and mirrored fares")))
    _formula(sheet, 17, 3, "365.25/7", RATE)
    _source_link(sheet["D12"])
    _heading(sheet, 24, (t("Линия", "Route"), t("Оборотов в неделю", "Round trips per week"),
                         t("Перевод тарифа в средний чек", "Fare-to-average conversion"),
                         t("Пасс. рынка в месяц", "Market passengers per month"),
                         t("Конкуренты, рейсов в неделю на сторону", "Competitor flights per week per direction"),
                         t("Источник потока", "Traffic source"), t("Оценка", "Estimated"),
                         t("Покрытие частот", "Frequency coverage"),
                         t("Источник и период частот", "Frequency source and period")))
    for row, line in enumerate(plan["lines"], 25):
        comp, comp_status = _competition(line, t)
        _row(sheet, row, (line["key"], line["f"], line["conv"], line["marketPax"] / 12,
                          comp, line.get("marketSrc"), yes_no.get(line.get("estimated")),
                          comp_status, line.get("compSrc")),
             (None, COUNT, RATE, NUM, NUM))
        for col in (3, 4, 5, 6):
            cell = sheet.cell(row, col)
            cell.font, cell.fill = INPUT, INPUT_FILL
        _source_link(sheet.cell(row, 7))
        _source_link(sheet.cell(row, 10))
    end = 26 + len(plan["lines"])
    _note(sheet, end, 8, t("Однородный парк. Поток указан по обоим направлениям. Расчёт по годовому налёту не проверяет слоты, смены экипажей и расписание по дням.",
                            "Single-type fleet. Traffic covers both directions. Annual block-hour capacity does not validate slots, crew shifts or daily schedules."))
    _note(sheet, end+1, 8, t(
        "Спрос ограничен меньшей из доли частот и предельной доли рынка. При пустой частоте конкурентов действует только предел доли рынка. Ноль обозначает известную нулевую частоту.",
        "Demand is capped by the lesser of frequency share and the market share ceiling. A blank competitor frequency uses the market share ceiling alone. Zero represents a known zero frequency."))
    if stress:
        _note(sheet, end+2, 8, t(
            "Консервативный сценарий сохраняет частоты и пассажиров. К обоим наборам тарифов применяются один коэффициент перевода в средний чек и один множитель. Сведения о ценах по направлениям приведены на листе «Плечи».",
            "The conservative fare scenario keeps frequencies and passenger counts fixed. Both sets of fares use the same conversion to average fare and fare multiplier. Directional price evidence is on Flight legs."))
        _note(sheet, end+3, 8, t(
            "Снижение тарифа в сценарии составляет 10% для введённых, наблюдаемых и фактически оплаченных тарифов, 20% для неполных выборок, 25% для обратного плеча и 30% для формулы. Берём большее снижение до P25 или, при неполной выборке, до региональной оценки. Предел 50%.",
            "Scenario reductions are 10% for user inputs, observed offers and paid fares, 20% for sparse samples, 25% for reverse-direction fares and 30% for formula fares. Use a larger drop of 1 − P25/median or, for sparse data, 1 − region/median. Cap the drop at 50%."),
              height=42)
        _note(sheet, end+4, 8, t(
            "Неполная выборка при охвате менее 20 дат вылета, трёх дат сбора, трёх кварталов или двух интервалов покупки. Для прямых рейсов берём медиану по датам вылета. Пороги и снижение цен заданы для проверки чувствительности.",
            "A sample is limited below 20 departures, three collection days, three quarters or two booking windows. Use the median by departure date for nonstops. Thresholds and cuts are sensitivity assumptions."), height=38)
    sheet.freeze_panes = "C6"
    return refs


def _lease_sources(sheet, plan, observation, t):
    kind = plan.get("leaseSrc")
    labels = {"input": t("Введено в редакторе", "Editor input"),
              "source": t("Рыночные ставки", "Market observations"),
              "store": t("Справочник парка", "Fleet database"),
              "override": t("Задано в настройках", "Settings override"),
              "default": t("Расчётная ставка", "Model assumption")}
    if kind in labels:
        _value(sheet, 12, 4, labels[kind], font=SOURCE)
    if not observation:
        return
    row = 32 + len(plan["lines"])
    fx = observation["fx"]["rate"]
    currency = observation["currency"]
    _note(sheet, row, 8, t(f"Лизинг. Средняя ставка {observation['midpoint']:,.2f} {currency} в месяц. Курс {fx:g} {currency} за EUR.",
                           f"Lease. Monthly midpoint {observation['midpoint']:,.2f} {currency}. Exchange rate {fx:g} {currency} per EUR."))
    _heading(sheet, row+1, (t("Издатель", "Publisher"), t("Период", "Period"), t("Вариант", "Variant"),
                            t("Валюта", "Currency"), t("От", "Low"), t("До", "High"), t("Источник", "Source")))
    for i, item in enumerate(observation.get("sources") or [observation], row+2):
        _row(sheet, i, tuple(item.get(k) for k in ("publisher","month","variant","currency","low","high","source")))
        _source_link(sheet.cell(i, 8))


def _legs(sheet, lines, t, stress):
    _note(sheet, 5, 19, t("Расходы на рейс без лизинга и дистрибуции. Постоянная часть рассчитана при нулевой загрузке. Модельный облёт уже учтён в налёте и расходах.",
                          "Flight costs exclude leasing and distribution. The fixed component is evaluated at zero passengers. Modelled detours are included in hours and costs."),
          height=17)
    _heading(sheet, 6, (t("Линия", "Route"), t("Откуда", "Origin"), t("Куда", "Destination"),
                         t("Блок-часы", "Block hours"), t("Кресел", "Seats"),
                         t("Предел пассажиров", "Passenger limit"), t("Тариф до множителей, EUR", "Fare before multipliers, EUR"),
                         t("Вид тарифа", "Fare class"),
                         t("Учтено рейсов конкурентов/нед.", "Competitor flights/week used"),
                         t("На рейс, EUR", "Per flight, EUR"), t("На пассажира, EUR", "Per passenger, EUR"),
                         t("Источник тарифа", "Fare source"), t("Сумма статей на рейс, EUR", "Components per flight, EUR"),
                         t("Сумма статей на пассажира, EUR", "Components per passenger, EUR"),
                         t("Остаток на рейс, EUR", "Residual per flight, EUR"),
                         t("Остаток на пассажира, EUR", "Residual per passenger, EUR"),
                         t("Облёт, доп. км на рейс", "Detour, extra km per flight"),
                         t("Точки облёта (широта, долгота)", "Detour points (latitude, longitude)")))
    if stress:
        _heading(sheet, 6, (t("Консервативный тариф, EUR", "Conservative fare, EUR"),), start=20)
    kinds = {"input": t("Введённый", "User input"), "market": t("Рыночный", "Observed"),
             "paid": t("Фактически оплаченный", "Observed paid fare"),
             "sparse": t("Неполная выборка", "Limited sample"),
             "paired": t("Из обратного плеча", "From reverse direction"),
             "formula": t("По формуле", "Modelled")}
    costs = {"fuel": t("Топливо", "Fuel"), "maintenance": t("ТОиР", "Maintenance"),
             "crew": t("Экипаж", "Crew"), "enroute": t("Маршрутная аэронавигация", "En-route charges"),
             "terminal": t("Терминальная аэронавигация", "Terminal navigation"),
             "airport_charges": t("Аэропортовые сборы", "Airport charges"),
             "ground_handling": t("Наземное обслуживание", "Ground handling"),
             "other": t("Прочее", "Other")}
    parts = []
    charge_rows = []
    first_part = FIRST_LINE + 2 * len(lines) + 3
    row = FIRST_LINE
    for line in lines:
        for direction, leg in enumerate(line["legs"]):
            via = line.get("via") or []
            if direction:
                via = reversed(via)
            points = " → ".join(f"{lat:.6f}, {lon:.6f}" for lat, lon in via)
            fare_kind = line["fareKinds"][direction] if "fareKinds" in line else leg.get("fare_kind")
            fare_src = line["fareSrc"][direction] if "fareSrc" in line else leg.get("fare_src")
            if fare_kind == "paid":
                fare_src += f" · DB1C / {line['conv']:g}"
            fare = line["fares"][direction] if "fares" in line else leg["fare_eur"]
            _row(sheet, row, (
                line["key"], leg["origin"], leg["destination"], leg["block_h"], leg["seats"],
                leg["max_pax"], fare, kinds.get(fare_kind, fare_kind),
                leg.get("comp_week"), leg["fixed_eur"], leg["per_pax_eur"], fare_src,
                None, None, None, None, line.get("detourKm", 0), points or None,
            ), (None, None, None, NUM, COUNT, COUNT, NUM, None, NUM, NUM, RATE,
                None, None, None, None, None, NUM), font=SOURCE)
            _source_link(sheet.cell(row, 13))
            if stress:
                _value(sheet, row, 20, line["stressFares"][direction], NUM, font=INPUT, fill=INPUT_FILL)
            components = leg.get("parts") or {}
            part_start = first_part + len(parts)
            charge_rows.append({})
            for name, (fixed, variable) in components.items():
                if name in ("airport_charges", "terminal") and fixed is not None and variable is not None:
                    charge_rows[-1][name] = first_part + len(parts)
                parts.append((line["key"], leg["origin"], leg["destination"],
                              costs.get(name, name), fixed, variable))
            if components:
                part_end = first_part + len(parts) - 1
                _formula(sheet, row, 14, f"SUM(F{part_start}:F{part_end})")
                _formula(sheet, row, 15, f"SUM(G{part_start}:G{part_end})", RATE)
                _formula(sheet, row, 16, f"K{row}-N{row}", DIFF)
                _formula(sheet, row, 17, f"L{row}-O{row}", DIFF)
            row += 1
    sheet.freeze_panes = "C7"
    if parts:
        _note(sheet, row + 1, 17, t("Статьи расходов по данным расчётного ядра, где доступны. Остаток показывает разницу между суммой статей и расчётной ставкой плеча.",
                                   "Cost components come from the calculation engine where available. The residual is the leg cost less the sum of listed components."),
              height=17)
        _heading(sheet, row + 2, (t("Линия", "Route"), t("Откуда", "Origin"), t("Куда", "Destination"),
                                   t("Статья", "Component"), t("На рейс, EUR", "Per flight, EUR"),
                                   t("На пассажира, EUR", "Per passenger, EUR")))
        for part_row, item in enumerate(parts, first_part):
            _row(sheet, part_row, item, (None, None, None, None, NUM, RATE), font=SOURCE)
    return charge_rows


def _charges(book, annual, legs, charge_rows, t):
    """Break out costs already included in the annual plan, using the same two leg coefficients."""
    if not any(charge_rows):
        return  # Historical snapshots may have no charge coefficients at all.
    sheet = _sheet(book, t("Сборы", "Charges"),
                   t("Начисленные сборы по линиям, EUR", "Charges included by route, EUR"),
                   (17, 15, 15, 16, 20, 20, 20, 21, 20))
    _note(sheet, 5, 10, t(
        "Эти суммы уже учтены в расходах. За оборот складываются оба плеча с учётом пассажиров на рейс. За год результат умножается на число оборотов.",
        "These charges are included in costs. Each round trip includes both legs at the modelled passenger count. Annual amounts use the number of round trips."))
    _heading(sheet, 6, (t("Линия", "Route"), t("Оборотов в неделю", "Round trips/week"),
                        t("Пассажиров на рейс", "Pax per flight"), t("Оборотов в год", "Round trips/year"),
                        t("Аэропортовые за оборот", "Airport per round trip"),
                        t("Терминальная навигация за оборот", "Terminal navigation per round trip"),
                        t("Аэропортовые за год", "Annual airport charges"),
                        t("Терминальная навигация за год", "Annual terminal navigation"),
                        t("Всего за год", "Annual total")))
    sheet.row_dimensions[6].height = 44
    missing = t("нет данных", "n/a")
    for i in range(0, len(charge_rows), 2):
        row = FIRST_LINE + i // 2
        for col, (letter, fmt) in enumerate((("B", None), ("C", COUNT), ("H", NUM), ("I", NUM)), 2):
            _formula(sheet, row, col, _ref(annual, f"{letter}{row}"), fmt, cross=True)
        for col, key in enumerate(("airport_charges", "terminal"), 6):
            component_rows = [leg.get(key) for leg in charge_rows[i:i+2]]
            if None in component_rows:
                _value(sheet, row, col, missing, font=WARN_FONT, fill=WARN_FILL)
                _formula(sheet, row, col + 2, f'IF(E{row}=0,0,"{missing}")', EUR)
                continue
            fixed, variable = ("+".join(_ref(legs, f"{letter}{r}") for r in component_rows)
                               for letter in ("F", "G"))
            _formula(sheet, row, col, f"{fixed}+D{row}*({variable})", DIFF, cross=True)
            _formula(sheet, row, col + 2, f"E{row}*{get_column_letter(col)}{row}", EUR)
        _formula(sheet, row, 10, f'IF(COUNT(H{row}:I{row})=2,SUM(H{row}:I{row}),"{missing}")', EUR)
    last = FIRST_LINE + len(charge_rows) // 2 - 1
    total = last + 1
    _row(sheet, total, (t("Всего", "Total"),) + (None,) * 8, font=TOTAL, fill=TOTAL_FILL)
    for col in (3, 5, 8, 9, 10):
        letter = get_column_letter(col)
        cells = f"{letter}{FIRST_LINE}:{letter}{last}"
        expr = f"SUM({cells})"
        if col >= 8:
            expr = f'IF(COUNT({cells})=ROWS({cells}),{expr},"{missing}")'
        _formula(sheet, total, col, expr, COUNT if col == 3 else NUM if col == 5 else EUR, total=True)
    _note(sheet, total + 2, 10, t(
        "Ставки на листе «Плечи» включают сезонность по числу дней действия. В аэропортовые сборы могут входить региональные оценки. Разбивка по услугам и доля оценок в плане не сохранены.",
        "Rates on Flight legs are weighted by days in each season. Airport charges may include regional estimates. The plan does not store individual services or the estimated share."), height=36)
    _note(sheet, total + 3, 10, t(
        "Ноль отражает начисленную сумму и не подтверждает освобождение от сбора. Если у одного из плеч нет коэффициентов, для активной линии и соответствующего итога показано «нет данных».",
        "Zero is the amount included and does not confirm an exemption. Missing coefficients on either leg give n/a for the active route and its affected totals."), height=36, warning=True)
    sheet.freeze_panes = "C7"
    sheet.print_title_rows = "6:6"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = sheet.ORIENTATION_LANDSCAPE
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.page_margins = PageMargins(left=.25, right=.25, top=.25, bottom=.25, header=.1, footer=.1)


def _annual(sheet, inputs, legs, lines, refs, t, stress):
    _note(sheet, 5, 18, t("Годовые потоки и расходы каждой линии. Пассажиров на рейс ограничивают спрос, вместимость и плановая загрузка.",
                          "Annual traffic and costs by route. Demand, capacity and load-factor limits determine passengers per flight."),
          height=17)
    _heading(sheet, 6, (t("Линия", "Route"), t("Оборотов в неделю", "Round trips/week"),
                         t("Пасс. рынка в год", "Market pax/year"), t("Доля рынка", "Market share"),
                         t("Спрос, пасс./рейс", "Demand, pax/flight"), t("Предел по борту, пасс./рейс", "Aircraft limit, pax/flight"),
                         t("Пасс. на рейс", "Pax per flight"), t("Оборотов в год", "Round trips/year"),
                         t("Часов в год", "Annual hours"), t("Пасс. в год", "Annual passengers"),
                         t("Выручка, EUR", "Revenue, EUR"), t("Дистрибуция, EUR", "Distribution, EUR"),
                         t("Постоянные расходы рейсов, EUR", "Flight fixed costs, EUR"),
                         t("Расходы на пассажиров, EUR", "Passenger costs, EUR"),
                         t("Вклад до лизинга, EUR", "Contribution before lease, EUR"),
                         t("Снижение вклада при падении спроса, EUR", "Contribution lost in downside, EUR"),
                         t("Частота вне границ", "Frequency outside bounds")))
    if stress:
        _heading(sheet, 6, (t("Выручка при консервативных тарифах, EUR", "Conservative fare revenue, EUR"),
                             t("Дистрибуция при консервативных тарифах, EUR", "Conservative fare distribution, EUR"),
                             t("Вклад при консервативных тарифах, EUR", "Conservative fare contribution, EUR"),
                             t("Изменение вклада из-за тарифов, EUR", "Fare effect on contribution, EUR"),
                             t("Консервативный вклад при подборе, EUR", "Conservative contribution at search, EUR"),
                             t("Разница с подбором, EUR", "Difference from search, EUR")), start=19)
    for i, line in enumerate(lines):
        row, input_row, first = FIRST_LINE + i, 25 + i, FIRST_LINE + 2 * i
        last = first + 1
        freq = _ref(inputs, f"C{input_row}")
        conv = _ref(inputs, f"D{input_row}")
        market = _ref(inputs, f"E{input_row}")
        comp = _ref(inputs, f"F{input_row}")
        hour = _ref(legs, f"E{first}:E{last}")
        seats = [_ref(legs, f"F{r}") for r in (first, last)]
        limits = _ref(legs, f"G{first}:G{last}")
        fare = _ref(legs, f"H{first}:H{last}")
        fixed = _ref(legs, f"K{first}:K{last}")
        variable = _ref(legs, f"L{first}:L{last}")
        pax_demand = f"D{row}*E{row}/(2*I{row})"
        _formula(sheet, row, 2, _ref(inputs, f"B{input_row}"), cross=True)
        for col, (expr, fmt) in enumerate((
            (freq, COUNT),
            (f"{market}*{refs['months']}", NUM),
            (f"IF(C{row}=0,0,IF(ISNUMBER({comp}),MIN({refs['share']},C{row}/(C{row}+{comp})),{refs['share']}))",
             PCT),
            (f'IF(C{row}=0,0,IF({refs["pax"]}="",{pax_demand},MIN({refs["pax"]},{pax_demand})))', NUM),
            (f"MIN({limits},{refs['lf']}*MIN({','.join(seats)}))", NUM),
            (f"MIN(F{row},G{row})", NUM),
            (f"C{row}*{refs['weeks']}", NUM),
            (f"I{row}*SUM({hour})", NUM),
            (f"2*I{row}*H{row}", NUM),
            (f"I{row}*H{row}*SUM({fare})*{conv}*{refs['mult']}", EUR),
            (f"L{row}*{refs['dist']}", EUR),
            (f"I{row}*SUM({fixed})", EUR),
            (f"I{row}*H{row}*SUM({variable})", EUR),
            (f"L{row}-SUM(M{row}:O{row})", EUR),
            (f"(L{row}-M{row}-O{row})*{refs['drop']}", EUR),
            (f"IF(C{row}=0,0,IF(OR(C{row}<{refs['min']},C{row}>{refs['maxFreq']},MOD(C{row},1)<>0),1,0))",
             COUNT),
        ), 3):
            _formula(sheet, row, col, expr, fmt, cross="!" in expr)
        if stress:
            stress_fares = _ref(legs, f"T{first}:T{last}")
            _formula(sheet, row, 19, f"I{row}*H{row}*SUM({stress_fares})*{conv}*{refs['mult']}", EUR, cross=True)
            _formula(sheet, row, 20, f"S{row}*{refs['dist']}", EUR, cross=True)
            _formula(sheet, row, 21, f"S{row}-T{row}-SUM(N{row}:O{row})", EUR)
            _formula(sheet, row, 22, f"U{row}-P{row}", EUR)
            if line.get("stressV") is not None:
                _value(sheet, row, 23, line["stressV"], EUR, font=SOURCE)
                _formula(sheet, row, 24, f"U{row}-W{row}", DIFF)
    last = FIRST_LINE + len(lines) - 1
    total = last + 1
    _value(sheet, total, 2, t("Всего", "Total"), font=TOTAL, fill=TOTAL_FILL)
    for col in range(3, 19):
        letter = get_column_letter(col)
        if col == 3 or col >= 9:
            fmt = COUNT if col in (3, 18) else NUM if col < 12 else EUR
            _formula(sheet, total, col, f"SUM({letter}{FIRST_LINE}:{letter}{last})", fmt, total=True)
        else:
            _value(sheet, total, col, None, fill=TOTAL_FILL)
    if stress:
        for col in range(19, 23):
            letter = get_column_letter(col)
            _formula(sheet, total, col, f"SUM({letter}{FIRST_LINE}:{letter}{last})", EUR, total=True)
        if all(line.get("stressV") is not None for line in lines):
            _formula(sheet, total, 23, f"SUM(W{FIRST_LINE}:W{last})", EUR, total=True)
            _formula(sheet, total, 24, f"U{total}-W{total}", DIFF, total=True)
    sheet.freeze_panes = "C7"
    return total


def _comparison(sheet, payload, index, t):
    mode = payload["config"].get("mode")
    if mode == "type":
        note = t("Заданы линии, частоты и спрос. Для каждого типа рассчитан минимальный парк по налёту.",
                 "Routes, frequencies and demand are fixed. Fleet size is based on block hours.")
    elif mode == "fleet":
        locked = payload["config"].get("locks", [])
        note = t("Парк фиксирован. Закреплённые линии", "Fixed fleet. Locked routes") + " · " + (", ".join(locked) or "—")
    else:
        note = t("При одинаковых линиях и частотах показан минимальный парк. Заданный максимум сохранён для сравнения.",
                          "Identical schedules are shown for the smallest fleet. The requested maximum is retained for comparison.")
    _note(sheet, 5, 11, note, height=28)
    _heading(sheet, 6, (t("Вариант", "Option"), t("Тип", "Type"), t("Бортов", "Aircraft"), t("Линий", "Routes"),
                         t("Оборотов в неделю", "Round trips/week"), t("Часов в год", "Annual hours"),
                         t("Лизинг за год, EUR", "Annual lease, EUR"), t("Итог за год, EUR", "Annual result, EUR"),
                         t("При −10% спроса, EUR", "Result at −10% demand, EUR"), t("Статус", "Status"),
                         t("Критерий подбора", "Optimization objective"),
                         t("При консервативных тарифах, EUR", "Result at conservative fares, EUR"),
                         t("Изменение из-за тарифов, EUR", "Fare effect on result, EUR")))
    for i, plan in enumerate(payload["rows"]):
        selected = i == index
        feasible = not plan.get("why")
        v, risk = (plan.get("v"), plan.get("risk")) if feasible else (None, None)
        stress_v = plan.get("stressV") if feasible and plan.get("lines") else None
        lease = plan.get("lease")
        status = (plan.get("why") or (t("Выбран", "Selected") if selected else
                  t("Допустим", "Feasible") if plan.get("lines") else t("Без рейсов", "No flights")))
        row = FIRST_LINE + i
        _row(sheet, row, (i + 1, plan["ac"], plan["n"], len(plan.get("lines") or []),
                                  plan.get("f"), plan.get("h"), None if lease is None else lease * plan["n"] * 12,
                                  v, None if v is None or risk is None else v - risk, status,
                                  _plan_kind(plan, t) if feasible else None, stress_v, None),
             (COUNT, None, COUNT, COUNT, COUNT, NUM, EUR, EUR, EUR, None, None, EUR, EUR),
             font=TOTAL if selected else TEXT, fill=TOTAL_FILL if selected else None)
        if stress_v is not None and v is not None:
            _formula(sheet, row, 14, f"M{row}-I{row}", EUR, total=selected)
    sheet.freeze_panes = "D7"
    sheet.auto_filter.ref = f"B6:N{6 + len(payload['rows'])}"


def _exclusions(sheet, payload, t):
    rows = payload.get("excluded") or []
    counts = Counter(item["ac"] for item in rows)
    _note(sheet, 5, 5, t(f"Всего исключений {len(rows):,}.", f"{len(rows):,} exclusions in total."), height=17)
    _heading(sheet, 6, (t("Тип ВС", "Aircraft type"), t("Исключено линий", "Routes excluded")))
    for row, (ac, count) in enumerate(counts.items(), FIRST_LINE):
        _row(sheet, row, (ac, count), (None, COUNT))
    row = FIRST_LINE + len(counts) + 1
    if not rows:
        _note(sheet, row, 5, t("Список исключений пуст.", "No exclusion records."), height=17)
        return
    row += 1
    _heading(sheet, row, (t("Тип ВС", "Aircraft type"), t("Линия", "Route"), t("Причина", "Reason")))
    for detail_row, item in enumerate(rows, row + 1):
        _value(sheet, detail_row, 2, item["ac"])
        _value(sheet, detail_row, 3, item["key"])
        reason = item["why"]
        _value(sheet, detail_row, 4, reason)
        if len(reason) > 85 or "\n" in reason:
            lines = sum(max(1, ceil(len(line) / 85)) for line in reason.split("\n"))
            sheet.row_dimensions[detail_row].height = min(150, lines * 14)
    sheet.auto_filter.ref = f"B{row}:D{row + len(rows)}"
    sheet.freeze_panes = "D7"


def _boundary_warning(sheet, row, end, payload, t):
    if (payload.get("reasons") or {}).get("boundaries"):
        _note(sheet, row, end, t("Расчёт неполный. Для части линий не загружены границы закрытых зон.",
                                 "Incomplete search. Closed airspace boundaries were missing for some routes."),
              warning=True)


def _summary(sheet, payload, plan, annual, total, refs, t, stress):
    cfg = payload["config"]
    _note(sheet, 5, 5, t(f"{plan['ac']} из базы {cfg['base']}. Годовой расчёт в EUR.",
                         f"{plan['ac']} from base {cfg['base']}. Annual figures in EUR."), height=17)
    routes = ", ".join(f"{line['k']} × {line['f']}" for line in plan["lines"][:7])
    route_count = len(plan["lines"])
    remaining = route_count - 7
    if remaining > 0:
        routes += t(f" и ещё {remaining} на листе «Расчёт»", f" and {remaining} more on Annual model")
    kind = _plan_kind(plan, t)
    _note(sheet, 6, 5, t(f"{kind or 'План подбора'}. Оборотов в неделю. {routes}",
                         f"{kind or 'Search schedule'}. Round trips per week. {routes}"), height=28)
    _heading(sheet, 7, (t("Показатель", "Metric"), t("Модель Excel", "Excel model"),
                         t("На дату подбора", "Search snapshot"), t("Разница", "Difference")))
    _row(sheet, 14, (t("Режим отбора", "Evidence mode"), _evidence_mode(cfg, t)[0]))
    def totals(col):
        return _ref(annual, f"{col}{total}")

    revenue, dist, fixed, variable = (totals(col) for col in "LMNO")
    _row(sheet, 8, (t("Самолётов", "Aircraft"), None, plan["n"]), (None, COUNT, COUNT))
    _formula(sheet, 8, 3, refs["fleet"], COUNT, total=True)
    metrics = (
        (9, t("Выполняемых линий", "Active routes"), f'COUNTIFS({_ref(annual, f"C{FIRST_LINE}:C{total-1}")},">0")',
         len(plan["lines"]), COUNT),
        (10, t("Оборотов в неделю", "Round trips per week"), totals("C"), plan["f"], COUNT),
        (11, t("Налёт парка, ч", "Fleet block hours"), totals("J"), plan["h"], NUM),
        (12, t("Бюджет налёта после резерва, ч", "Fleet hours after reserve"),
         f"{refs['fleet']}*{refs['hours']}*(1-{refs['reserve']})", None, NUM),
        (13, t("Остаток бюджета налёта, ч", "Remaining fleet hours"), "C12-C11", None, NUM),
        (15, t("Перевезено пассажиров", "Passengers carried"), totals("K"), None, NUM),
        (16, t("Выручка, EUR", "Revenue, EUR"), revenue, None, EUR),
        (17, t("Дистрибуция, EUR", "Distribution, EUR"), dist, None, EUR),
        (18, t("Постоянные расходы рейсов, EUR", "Flight fixed costs, EUR"), fixed, None, EUR),
        (19, t("Расходы на пассажиров, EUR", "Passenger costs, EUR"), variable, None, EUR),
        (20, t("Вклад до лизинга, EUR", "Contribution before lease, EUR"), totals("P"), None, EUR),
        (21, t("Лизинг, EUR", "Lease, EUR"), f"{refs['lease']}*{refs['months']}*{refs['fleet']}",
         plan["lease"] * 12 * plan["n"], EUR),
        (22, t("Итог после лизинга, EUR", "Result after lease, EUR"), "C20-C21", plan["v"], EUR),
        (23, t("Итог при падении спроса, EUR", "Result under lower demand, EUR"), f"C22-{totals('Q')}",
         plan["v"] - plan["risk"], EUR),
    )
    if stress:
        stress_v = plan.get("stressV")
        metrics += (
            (24, t("Итог при консервативных тарифах, EUR", "Result at conservative fares, EUR"),
             f"{totals('U')}-C21", stress_v, EUR),
            (25, t("Изменение итога из-за тарифов, EUR", "Fare effect on result, EUR"),
             "C24-C22", None if stress_v is None else stress_v - plan["v"], EUR),
        )
    frequency_row = 26 if stress else 25
    metrics += ((frequency_row, t("Линий вне границ частоты", "Routes outside frequency bounds"),
                 totals("R"), None, COUNT),)
    for row, label, formula, snapshot, fmt in metrics:
        key = row in (11, 20, 22, 23, 24)
        _row(sheet, row, (label, None, snapshot, None), (None, fmt, fmt, DIFF),
             font=TOTAL if key else TEXT, fill=TOTAL_FILL if key else None)
        _formula(sheet, row, 3, formula, fmt, total=key)
        if snapshot is not None:
            _formula(sheet, row, 5, f"C{row}-D{row}", DIFF, total=key)
    _formula(sheet, 8, 5, "C8-D8", DIFF, total=True)
    result_range = "C22:C24" if stress else "C22:C23"
    for cell, op, bound in (("C13", "lessThan", "-0.000001"), (result_range, "lessThan", "0"),
                            (f"C{frequency_row}", "greaterThan", "0")):
        sheet.conditional_formatting.add(cell, CellIsRule(operator=op, formula=[bound],
                                                          fill=WARN_FILL, font=WARN_FONT))
    estimated = sum(bool(line.get("estimated")) for line in plan["lines"])
    fare_classes = (set(line.get("fareKinds") or [leg.get("fare_kind") for leg in line["legs"]])
                    for line in plan["lines"])
    fare_classes = list(fare_classes)
    paired = sum("paired" in kinds for kinds in fare_classes)
    mixed = sum("formula" in kinds and bool(kinds & {"market", "paid"}) for kinds in fare_classes)
    _note(sheet, 27, 5, t(f"Линий с оценками {estimated}/{route_count}. Наблюдаемая цена в одну сторону и модельная в другую — {mixed}. Перенос цены с обратной стороны — {paired}.",
                          f"Routes with estimates {estimated}/{route_count}. Observed fare one way and modelled fare the other way — {mixed}. Mirrored fares — {paired}."),
          height=28, warning=bool(estimated or mixed))
    progress = payload.get("progress") or {}
    _note(sheet, 28, 5, t(f"Проверено {progress.get('done', '—')} из {progress.get('total', '—')} сочетаний типа и линии. "
                          f"Исключения и причины приведены в отдельной вкладке.",
                          f"Search evaluated {progress.get('done', '—')} of {progress.get('total', '—')} aircraft–route combinations. "
                          "See the Exclusions sheet for reasons."), height=28)
    if payload.get("approximate"):
        _note(sheet, 29, 5, t("Поиск изучил ограниченный набор сочетаний. Итоги выбранных частот рассчитаны полностью.",
                             "The search evaluated a bounded set of combinations. The selected schedule is fully costed."),
              warning=True)
    _note(sheet, 30, 5, t(
        "Для проверки сценария выбранных линий меняйте выделенные ячейки. Повторный подбор вариантов выполняется в FlightCost.",
        "Edit the highlighted cells to test the selected routes. Run the search again in FlightCost to rank new alternatives."))
    _note(sheet, 31, 5, t(f"Дата данных {payload.get('as_of', '—')}. Версия {payload.get('version', '—')}.",
                          f"Data date {payload.get('as_of', '—')}. Version {payload.get('version', '—')}."), height=17)
    _note(sheet, 32, 5, t(f"Расчёт {payload.get('created', '—')}", f"Run at {payload.get('created', '—')}"), height=17)
    _boundary_warning(sheet, 4, 5, payload, t)
    sheet.print_area = "B2:E32"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = sheet.ORIENTATION_LANDSCAPE
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = sheet.page_setup.fitToHeight = 1
    sheet.print_options.horizontalCentered = True
    sheet.page_margins = PageMargins(left=.25, right=.25, top=.25, bottom=.25, header=.1, footer=.1)


def _average_fare_check(book, selected, alternative, t):
    sheet = _sheet(book, t("Проверка среднего чека", "Average fare check"),
                   t("Проверка консервативного среднего чека", "Conservative average fare check"),
                   (47, 24, 25, 23, 24))
    _note(sheet, 5, 6, t(
        "По данным на момент подбора. Для каждой линии берём меньший из исходного коэффициента перевода тарифа в средний чек и 1,25. Фактически оплаченные тарифы DB1C сохраняем.",
        "Search snapshot. Each route uses the lower of its original fare-to-average conversion and 1.25. Observed paid fares from DB1C are kept at their original values."),
        height=28)
    chosen_title = t("Выбранный план", "Selected plan")
    rerun_title = t("Лучший повторный подбор", "Best plan from rerun")
    _heading(sheet, 7, (t("Показатель", "Metric"), chosen_title, rerun_title))
    for row, label in enumerate((
        t("Тип самолёта", "Aircraft type"),
        t("Самолётов", "Aircraft"),
        t("Оборотов в неделю", "Round trips per week"),
        t("Налёт парка за год, ч", "Annual fleet block hours"),
        t("Лизинг борта в месяц, EUR", "Monthly lease per aircraft, EUR"),
        t("Вклад линий за год до лизинга, EUR", "Annual route contribution before lease, EUR"),
        t("Лизинг парка за год, EUR", "Annual fleet lease, EUR"),
        t("Годовой итог после лизинга, EUR", "Annual result after lease, EUR"),
        t("Годовой итог при подборе, EUR", "Annual result from search, EUR"),
        t("Разница с итогом при подборе, EUR", "Difference from search result, EUR"),
    ), 8):
        _row(sheet, row, (label, None, None), font=TOTAL if row == 15 else TEXT,
             fill=TOTAL_FILL if row == 15 else None)

    route_row = 19
    for col, title, plan, score, conversion in (
        (3, chosen_title, selected, "checkV", "checkConv"),
        (4, rerun_title, alternative, "v", "conv"),
    ):
        if not plan:
            _value(sheet, 8, col, t("Нет допустимого варианта", "No feasible plan"), font=SOURCE)
            sheet.row_dimensions[8].height = 28
            continue
        for row, key, fmt in ((8, "ac", None), (9, "n", COUNT), (10, "f", COUNT),
                              (11, "h", NUM), (12, "lease", EUR), (16, score, EUR)):
            _value(sheet, row, col, plan.get(key), fmt, font=SOURCE)
        _note(sheet, route_row, 6, title, height=17)
        _heading(sheet, route_row + 1, (t("Линия", "Route"),
                                         t("Оборотов в неделю", "Round trips per week"),
                                         t("Исходный коэффициент", "Original conversion"),
                                         t("Коэффициент проверки", "Check conversion"),
                                         t("Вклад за год до лизинга, EUR", "Annual contribution before lease, EUR")))
        first = route_row + 2
        lines = plan.get("lines") or []
        for row, line in enumerate(lines, first):
            _row(sheet, row, (line["key"], line["f"], line.get("conv") if col == 3 else None,
                              line.get(conversion), line.get(score)),
                 (None, COUNT, RATE, RATE, EUR), font=SOURCE)
        route_row = first + len(lines) + 1
        letter = get_column_letter(col)
        if plan.get("lease") is not None and plan.get("n") is not None:
            _formula(sheet, 14, col, f"{letter}9*{letter}12*12", EUR)
            if lines and all(line.get(score) is not None for line in lines):
                _formula(sheet, 13, col, f"SUM(F{first}:F{route_row-2})", EUR)
                _formula(sheet, 15, col, f"{letter}13-{letter}14", EUR, total=True)
                if plan.get(score) is not None:
                    _formula(sheet, 17, col, f"{letter}15-{letter}16", DIFF)
    sheet.freeze_panes = "C8"


def _initial_schedule(book, cfg, t):
    if cfg.get("mode") not in ("type", "fleet"):
        return
    sheet = _sheet(book, t("Исходный план", "Initial plan"), t("Условия подбора", "Search settings"),
                   (26, 26, 26))
    _row(sheet, 5, (t("Типы ВС", "Aircraft types"), ", ".join(cfg["types"]) or t("Все", "All")))
    _heading(sheet, 7, (t("Линия", "Route"), t("Оборотов в неделю", "Weekly round trips"),
                        t("Частота закреплена", "Frequency locked")))
    for i, (key, freq) in enumerate(cfg["initial"].items(), 8):
        locked = cfg["mode"] == "type" or key in cfg["locks"]
        _row(sheet, i, (key, freq, t("Да", "Yes") if locked else t("Нет", "No")))
    sheet.freeze_panes = "B8"


def _diagnostic(payload, lang):
    """The absence of a viable service is itself an auditable result."""
    def t(ru, en):
        return ru if lang == "ru" else en

    cfg, progress = payload["config"], payload["progress"]
    book = Workbook()
    book.remove(book.active)
    sheet = _sheet(book, t("Итог", "Summary"), t("Подбор сети FlightCost", "FlightCost network selection"),
                   (44, 26, 42))
    mode = cfg.get("mode")
    message = t("Не найдено ни одной допустимой линии с положительным вкладом до лизинга.",
                "No eligible route has a positive contribution before lease costs.")
    if mode == "type":
        message = t("Ни один тип не выполняет все заданные частоты при указанном спросе.",
                    "No type meets demand across the full schedule.")
    elif mode == "fleet":
        message = t("Заданный парк не может выполнить план при выбранных ограничениях.",
                    "The fixed fleet cannot operate this plan under the selected constraints.")
    _note(sheet, 5, 4, message, warning=True)
    _boundary_warning(sheet, 6, 4, payload, t)
    _heading(sheet, 7, (t("Условия подбора", "Search settings"), t("Значение", "Value")))
    for i, (ru, en, value) in enumerate((
        ("База", "Base", cfg["base"]), ("Дата", "As of", payload["as_of"]),
        ("Версия", "Version", payload["version"]),
        ("Направлений", "Destinations", progress["markets"]), ("Типов ВС", "Types", progress["types"]),
        ("Проверено сочетаний", "Combinations checked", progress["done"]),
        (("Задано бортов", "Fixed fleet", cfg["max"]) if mode == "fleet" else
         ("Максимум бортов", "Aircraft limit", "—" if mode == "type" else cfg["max"])),
        ("Часов на борт в год", "Annual hours", cfg["hours"]),
        ("Резерв, %", "Reserve, %", cfg["reserve"]), ("Доля рынка, %", "Market share, %", cfg["share"]),
        ("Загрузка, %", "Load factor, %", cfg["lf"]), ("Пассажиров до", "Passenger cap", cfg["pax"]),
        ("Мин. оборотов в неделю", "Minimum weekly round trips", cfg["min"]),
        ("Макс. оборотов в неделю", "Maximum weekly round trips", cfg["maxFreq"]),
        ("Множитель к чеку", "Fare multiplier", cfg["mult"]),
        ("Перевод в средний чек", "Fare conversion", cfg["conv"] or t("По потоку","By market")),
        ("Оценочные данные разрешены", "Estimates allowed", cfg["estimated"]),
        ("Включены новые линии", "Include unobserved routes", cfg["model"]),
        ("Исключить расчётные тарифы", "Exclude modelled fares", cfg.get("noFormulaFares", not cfg["estimated"])),
    ), 8):
        _row(sheet, i, (t(ru,en), value))
    label, basis = _evidence_mode(cfg, t)
    _row(sheet, 27, (t("Режим отбора", "Evidence mode"), label, basis))
    _note(sheet, 28, 4, t("На листе «Исключения» приведены причины по каждой линии и типу ВС.",
                           "See Exclusions for each route and aircraft type."))
    _exclusions(_sheet(book, t("Исключения", "Exclusions"), t("Причины исключения", "Exclusions"),
                       (15, 18, 88, 12)), payload, t)
    _initial_schedule(book, cfg, t)
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def report(payload: dict, index: int, lang: str = "ru") -> bytes:
    """Return one workbook for a feasible selection in a completed server snapshot."""
    rows = payload["rows"]
    if not rows and index == 0:
        return _diagnostic(payload, lang)
    if type(index) is not int or not 0 <= index < len(rows):
        raise ValueError("Invalid network pick index")
    plan = rows[index]
    if plan.get("why") or not plan.get("lines"):
        raise ValueError("Network plan has no feasible schedule")

    def t(ru, en):
        return ru if lang == "ru" else en

    stress = all(len(line.get("stressFares") or ()) == 2 for line in plan["lines"])
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "FlightCost"
    book.properties.title = t("Подбор сети FlightCost", "FlightCost network selection")
    summary = _sheet(book, t("Итог", "Summary"), book.properties.title, (46, 22, 22, 21))
    inputs = _sheet(book, t("Допущения", "Assumptions"), t("Параметры выбранного плана", "Selected plan inputs"),
                    (43, 23, 43, 21, 23, 55, 46, 26, 55))
    annual = _sheet(book, t("Расчёт", "Annual model"), t("Годовой расчёт линий", "Annual route calculation"),
                    (15, 14, 17, 13, 16, 20, 15, 16, 16, 16, 19, 17, 20, 20, 21, 24, 17)
                    + ((22, 22, 23, 22, 23, 22) if stress else ()))
    legs = _sheet(book, t("Плечи", "Flight legs"), t("Тарифы и расходы по направлениям", "Fares and costs by direction"),
                   (15, 13, 13, 20, 15, 17, 16, 17, 20, 18, 19, 65, 20, 20, 18, 18, 18, 55)
                   + ((22,) if stress else ()))
    comparison = _sheet(book, t("Варианты", "Alternatives"), t("Варианты парка и сети", "Fleet and network alternatives"),
                         (12, 12, 11, 11, 17, 17, 22, 22, 23, 55, 27, 24, 23))
    exclusions = _sheet(book, t("Исключения", "Exclusions"), t("Исключённые сочетания типа и линии", "Excluded aircraft–route combinations"),
                         (15, 18, 88, 12))
    refs = _assumptions(inputs, payload["config"], plan, t, stress)
    _lease_sources(inputs, plan, payload.get("leaseSources", {}).get(plan["ac"]), t)
    charge_rows = _legs(legs, plan["lines"], t, stress)
    total = _annual(annual, inputs, legs, plan["lines"], refs, t, stress)
    _charges(book, annual, legs, charge_rows, t)
    _comparison(comparison, payload, index, t)
    _exclusions(exclusions, payload, t)
    _summary(summary, payload, plan, annual, total, refs, t, stress)
    _initial_schedule(book, payload["config"], t)
    if "conservative" in payload or plan.get("checkV") is not None:
        _average_fare_check(book, plan, payload.get("conservative"), t)
    book.calculation.calcMode = "autoNoTable"
    book.calculation.iterate = False
    book.calculation.fullCalcOnLoad = True
    content = BytesIO()
    book.save(content)
    return content.getvalue()
