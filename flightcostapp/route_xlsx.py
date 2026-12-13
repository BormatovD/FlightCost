"""Export the calculated route in the same EUR basis as the network report."""
from io import BytesIO

from .charges import CODE_RU
from .pickreport import (COUNT, DIFF, NUM, PCT, INPUT, INPUT_FILL, TOTAL,
                         Workbook, _formula, _heading, _note, _ref, _row, _sheet, _value)


def _charges(sheet, result, t):
    """Show each airport once per rotation. Keep the two types of fee separate."""
    labels = {
        "landing": t("Посадка", "Landing"), "passenger": t("Пассажиры", "Passengers"),
        "security": t("Безопасность", "Security"), "parking": t("Стоянка", "Parking"),
        "prm": "PRM", "approach": t("Заход на посадку", "Approach"),
        "api": t("Передача данных пассажиров (API)", "Advance passenger information"),
        "pfc": "PFC", "municipal_tax": t("Муниципальная надбавка", "Municipal tax"),
    }
    states = {"tariff": t("По тарифу", "Tariff"), "estimate": t("Оценка", "Estimate"),
              "zero": t("Начислено 0", "Confirmed zero"), "missing": t("Нет данных", "Missing"),
              "excluded": t("Вне расчёта", "Excluded"), "partial": t("Частично", "Partial")}
    _note(sheet, 5, 7, t("Суммы за оборот в EUR. В стоимость рейса входит половина сборов обоих аэропортов. "
                         "Пропуски не означают бесплатного обслуживания.",
                         "EUR per round trip. One flight bears half of the two airports’ fees. "
                         "Missing charges may still be payable."))
    _heading(sheet, 6, [t("Аэропорт", "Airport"), t("Статья", "Charge"), t("Статус", "Status"),
                        t("Тариф, EUR", "Tariff, EUR"), t("Оценка, EUR", "Estimate, EUR"),
                        t("Условия и пробелы", "Conditions and gaps")])
    sheet.freeze_panes = "D7"
    row = 7
    inputs = result["inputs"]
    for airport in (inputs["origin_icao"], inputs["dest_icao"]):
        report = result["charge_gaps"][airport]
        covered = report["coverage"]
        lines = {k.split("/", 1)[1]: amount for k, amount in result["charge_lines"].items()
                 if k.startswith(airport + "/")}
        estimates = result["charge_estimates"].get(airport, {})
        codes = dict.fromkeys([*covered, *lines, *report.get("lost_codes", [])])
        for code in codes:
            item = covered.get(code, {})
            amount = item.get("eur", lines.get(code))
            state = item.get("status", "missing" if amount is None else
                             "partial" if code in report["partial_codes"] else "tariff" if amount else "zero")
            known, estimate = lines.get(code), estimates.get(code)
            if state == "estimate":
                estimate = amount
            elif state == "zero":
                known = 0
            reason = {"ticket": t("Платёж в билете", "Paid with ticket"),
                      "not_applicable": t("Не применяется", "Not applicable"),
                      "seasonal": t("Меняется по месяцам", "Varies by month"),
                      "no_tariff": t("Региональная модель", "Regional model"),
                      "no_rate": t("Нет ставки", "No rate"),
                      "regional": t("Оценка по региону", "Regional estimate")}.get(item.get("reason"), "")
            keys = report.get("missing_by_code", {}).get(code, item.get("inputs", []))
            label = labels.get(code, t(CODE_RU.get(code, code), code.replace("_", " ")))
            _row(sheet, row, [airport, label, states[state], known, estimate,
                              ", ".join(filter(None, [reason, *keys]))], [None]*3 + [DIFF, DIFF])
            row += 1
    _value(sheet, row, 2, t("Итого", "Total"), font=TOTAL)
    for col, letter in ((5, "E"), (6, "F")):
        _formula(sheet, row, col, f"SUM({letter}7:{letter}{row-1})", DIFF, total=True)
    total = row
    row += 2
    _heading(sheet, row, [t("Аэропорт", "Airport"), t("Аэронавигация", "Air navigation"),
                          t("Статус", "Status"), "EUR", "", t("Пояснение", "Note")])
    for airport, fee in inputs["terminal_charges"].items():
        row += 1
        amount = fee.get("eur_per_rotation")
        state = "missing" if amount is None else "tariff" if amount else "zero"
        _row(sheet, row, [airport, t("Терминальный сбор", "Terminal charge"), states[state],
                          amount, None, fee.get("warning", "")], [None]*3 + [DIFF])
    return {"airport_charges": f"SUM({_ref(sheet, f'E{total}:F{total}')})/2",
            "terminal": f"SUM({_ref(sheet, f'E{total+3}:E{row}')})/2"}


def _conditions(sheet, result, t):
    _heading(sheet, 5, [t("Аэропорт", "Airport"), t("Условие", "Condition"),
                        t("Значение", "Value"), t("Источник", "Source")])
    sheet.freeze_panes = "C6"
    row = 6
    for ap, data in result["charge_gaps"].items():
        for fields, source in ((data.get("assumptions", {}), t("Допущение", "Assumption")),
                               (result["inputs"]["charge_ctx"].get(ap, {}), t("Задано", "Specified"))):
            for key, value in fields.items():
                _row(sheet, row, [ap, key, value, source])
                row += 1
        for option in data.get("landing_options", []):
            details = ", ".join(f"{key}={value}" for key, value in option["conditions"].items())
            _row(sheet, row, [ap, t("Вариант посадки, EUR", "Landing option, EUR"), option["eur"], details],
                 [None, None, DIFF])
            row += 1
    row += 1
    _note(sheet, row, 5, t("Среднее по дням типового года. При указанном месяце берутся его ставки. "
                           "Суммы за оборот без терминальной аэронавигации.",
                           "Typical year weighted by days, or the selected month. "
                           "Round-trip fees exclude terminal navigation."))
    row += 1
    _heading(sheet, row, [t("Аэропорт", "Airport"), t("Месяцы", "Months"),
                          t("Дней", "Days"), t("За оборот, EUR", "Round trip, EUR")])
    for ap, data in result["charge_gaps"].items():
        periods = data.get("seasonal", {}).get("periods", [])
        start = row + 1
        for period in periods:
            row += 1
            _row(sheet, row, [ap, ", ".join(map(str, period["months"])), period["days"], period["eur"]],
                 [None, None, DIFF, DIFF])
        if periods:
            _row(sheet, row+1, [ap, t("Среднее", "Mean")], font=TOTAL)
            _formula(sheet, row+1, 5, f"SUMPRODUCT(D{start}:D{row},E{start}:E{row})/SUM(D{start}:D{row})",
                     DIFF, total=True)
            row += 1
        else:
            row += 1
            _row(sheet, row, [ap, result["inputs"]["month"] or t("Одна ставка весь год", "No seasonal split")])


def build_xlsx(result, lang="ru"):
    """Build from the server result only. User text is written as literal strings."""
    def t(ru, en):
        return ru if lang == "ru" else en

    book = Workbook()
    book.remove(book.active)
    route, inp, answer = (result[k] for k in ("route", "inputs", "answer"))
    title = f"{route['origin']} – {route['destination']}    {route['aircraft']}    {inp['as_of']}"
    main = _sheet(book, t("Рейс", "Flight"), title, [37, 19, 51])
    fees = _sheet(book, t("Сборы", "Charges"), t("Начисления за оборот", "Round-trip charges"),
                  [15, 32, 21, 17, 17, 42])
    conditions = _sheet(book, t("Условия", "Conditions"), t("Условия рейса и сезонность", "Flight conditions and seasons"),
                        [17, 38, 24, 50])
    trace = _sheet(book, t("Разбор", "Calculation"), t("Расчёт и источники", "Calculation and sources"),
                   [9, 33, 38, 46, 18, 14, 53])
    refs = _charges(fees, result, t)
    _conditions(conditions, result, t)
    _heading(trace, 5, ["№", t("Показатель", "Item"), t("Формула", "Formula"), t("Подстановка", "Calculation"),
                        t("Значение", "Value"), t("Ед.", "Unit"), t("Источник", "Source")])
    trace.freeze_panes = "D6"
    for row, step in enumerate(result["trace"], 6):
        _row(trace, row, [step[k] for k in ("n", "label", "formula", "subst", "value", "unit", "src")],
             [None]*4 + [NUM])
    _heading(main, 5, [t("Параметр", "Parameter"), t("Значение", "Value"), t("Условия", "Conditions")])
    valid = answer["feasible"] and route["pax"] > 0
    _row(main, 6, [t("Пассажиры", "Passengers"), route["pax"],
                   f'{route["seats"]} '+t("кресел", "seats")], [None, COUNT])
    _row(main, 7, [t("Загрузка", "Load factor"), inp["load_factor"],
                   t("Месяц ", "Month ") + str(inp["month"]) if inp["month"] else t("Среднее за год", "Annual mean")],
         [None, PCT])
    _row(main, 8, [t("Дистрибуция", "Sales commission"), inp["distribution_rate"]], [None, PCT])
    _row(main, 9, [t("Заданный чек, EUR", "Fare, EUR"), inp["fare_eur"],
                   t("Можно изменить для проверки", "Change to test another fare")])
    _value(main, 9, 3, inp["fare_eur"], DIFF, font=INPUT, fill=INPUT_FILL)
    _heading(main, 14, [t("Статья затрат", "Cost item"), "EUR", t("Происхождение", "Basis")])
    row = 15
    for cost in result["cost"]:
        key = cost["item"]
        if key == "distribution":
            continue
        source = {"default": t("Модель", "Model"), "derived": t("Расчёт", "Calculated"),
                  "source": t("Справочник", "Reference"), "override": t("Задано", "Specified")}.get(cost["prov"], cost["prov"])
        if key in refs:
            source = t("Половина суммы за оборот, см. «Сборы»", "Half the round trip, see Charges")
        _row(main, row, [t(cost["label"], key.replace("_", " ")), cost["eur"], source], [None, DIFF])
        if key == "terminal" and not any(
                data.get("eur_per_rotation") is not None for data in inp["terminal_charges"].values()):
            _value(main, row, 3, None)
            _value(main, row, 4, t("Нет ставки. Не включено в итог.", "No rate. Excluded from total."))
        elif key in refs:
            _formula(main, row, 3, refs[key], DIFF, cross=True)
        row += 1
    _value(main, row, 2, t("До дистрибуции", "Before commission"), font=TOTAL)
    _formula(main, row, 3, f"SUM(C15:C{row-1})", DIFF, total=True)
    _value(main, 10, 2, t("Безубыточный чек, EUR", "Break-even fare, EUR"))
    _value(main, 11, 2, t("Итог за рейс, EUR", "Flight result, EUR"), font=TOTAL)
    _value(main, 12, 2, t("Стоимость рейса, EUR", "Flight cost, EUR"))
    _value(main, 12, 4, t("При безубыточном чеке", "At break-even fare"))
    if valid:
        _formula(main, 10, 3, f"C{row}/C6/(1-C8)", DIFF)
        _formula(main, 11, 3, f'IF(C9="","",(C9-C10)*C6*(1-C8))', DIFF, total=True)
    else:
        _note(main, 13, 4, t("Рейс невыполним или нет пассажиров. Итог не рассчитывается.",
                             "Infeasible flight or no passengers. Result unavailable."), warning=True)
    _formula(main, 12, 3, f"C{row}/(1-C8)" if route["pax"] else f"C{row}", DIFF)
    _row(main, row+2, [t("Стоимость в приложении, EUR", "Application cost, EUR"), answer["cost_total"]],
         [None, DIFF])
    _value(main, row+3, 2, t("Расхождение, EUR", "Difference, EUR"))
    _formula(main, row+3, 3, f"C12-C{row+2}", DIFF)
    _note(main, row+5, 4, t("Возможны оценочные начисления. Статусы и пропуски приведены на листе «Сборы». "
                             "Условия, источники и расчётные шаги соответствуют исходному сценарию.",
                             "See Charges for estimates and missing amounts. Conditions and calculation steps "
                             "refer to the original scenario."))
    for i, warning in enumerate(result["warnings"], row+6):
        _note(main, i, 4, warning, height=42, warning=True)
    for sheet in book:
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()
