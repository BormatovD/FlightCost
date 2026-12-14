"""Отчёт по парку в Excel с живыми формулами: объём → рейсы → борты → итог.

Тот же план, что в отчёте (решение 204), но формулами: ядро даёт только
коэффициенты плеча (блок-время, кресла, потолок пассажиров по дальности,
топливо на рейс и на пассажира, сборы на рейс и на пассажира, рыночная
цена), всё остальное считается от листа «Допущения»: доля потока, цена,
эластичность, плановая загрузка, нижняя граница частоты, резерв парка,
топливо, лизинг, ТОиР, экипаж. Поток пары можно вписать или поправить
прямо на листе типа — пара без потока не летается.

Цвета — как принято в финансовых моделях: синий — ввод, чёрный —
формула, зелёный — ссылка на другой лист, серый — коэффициенты ядра.
"""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L

from .network import CONV_BETA, CONV_CACHE_P10, CONV_K, CONV_Q_DEFAULT, CONV_Q_MIN, DIST_RATE

FONT = "Arial"
F_IN = Font(name=FONT, color="0000FF")
F_CALC = Font(name=FONT, color="000000")
F_LINK = Font(name=FONT, color="008000")
F_COEF = Font(name=FONT, color="808080")
F_B = Font(name=FONT, bold=True)
F_H = Font(name=FONT, bold=True, size=13)
F_NOTE = Font(name=FONT, italic=True, color="595959", size=9)
F_RNG = Font(name=FONT, bold=True, color="C55A11")      # предел по дальности — оранжевым
FILL_KEY = PatternFill("solid", fgColor="FFFF00")
FILL_HEAD = PatternFill("solid", fgColor="DDEBF7")
FILL_COEF = PatternFill("solid", fgColor="F2F2F2")
THIN = Border(bottom=Side(style="thin", color="999999"))
WRAP = Alignment(wrap_text=True, vertical="top")

EUR = '#,##0;(#,##0);"-"'
EUR2 = '#,##0.00;(#,##0.00);"-"'
PCT = '0.0%;(0.0%);"-"'
NUM1 = '#,##0.0;(#,##0.0);"-"'
NUM0 = '#,##0;(#,##0);"-"'
NUM3 = '0.000'
MULT = '0.00"×"'

PROV_RU = {"input": "задано", "store": "справочник", "override": "своё", "default": "модель",
           "source": "публикация", "derived": "расчёт",
           None: "—"}

# Колонки листа типа: (заголовок, ширина). Порядок — порядок расчёта.
COLS = [
    ("Пара", 11), ("Откуда", 8), ("Куда", 8), ("Поток пары, пасс./мес", 12),
    ("Наш объём пары, пасс./мес", 12), ("Плеч в паре", 7), ("Спрос на плечо, пасс./мес", 12),
    ("Блок, ч", 7), ("Кресел", 7), ("Поднимет пасс.", 8), ("Пасс. на рейс при плановой загрузке", 11),
    ("Нужно рейсов в неделю", 10), ("Рейсов туда-обратно в неделю", 11), ("Рейсов в месяц", 9),
    ("Пассажиров на рейс", 10), ("Загрузка", 8), ("Рыночная цена, EUR", 10), ("Чек, EUR", 9),
    ("Выручка", 12), ("Дистрибуция", 11), ("Топливо, кг на рейс", 10), ("Цена топлива, EUR/кг", 9),
    ("Топливо", 11), ("ТОиР", 11), ("Экипаж", 11), ("Аэронавигация", 11), ("Аэропорт", 11),
    ("Обслуживание", 11), ("Прочее", 10), ("Итог плеча", 12), ("Км по прямой", 8),
    ("Предел загрузки по дальности", 10),
    # коэффициенты ядра
    ("кг на рейс при 0 пасс.", 10), ("кг на пассажира", 9), ("цена топлива ядра", 9),
    ("аэронавигация на рейс", 10), ("аэронавигация на пасс.", 10), ("аэропорт на рейс", 10),
    ("аэропорт на пасс.", 10), ("обслуживание на рейс", 10), ("обслуживание на пасс.", 10),
    ("прочее на рейс", 10), ("прочее на пасс.", 10),
]
DEMAND_COLS = [
    ("Конкуренты на плече, рейсов в неделю", 13),
    ("Конкуренты по паре, среднее в неделю", 13),
    ("Доступная доля потока пары", 13),
]
COMP_LEG, COMP_PAIR, CAPTURE = (L(len(COLS) + i) for i in range(1, 4))
C = {h: L(i) for i, (h, _) in enumerate(COLS, start=1)}
COEF0 = 33                      # первая колонка коэффициентов


def _sheet_name(icao: str, used: set) -> str:
    base = "Тип " + "".join(c for c in icao.replace("USER:", "") if c not in "[]:*?/\\")[:20]
    name, i = base, 2
    while name in used:
        name, i = f"{base[:27]} {i}", i + 1
    used.add(name)
    return name


def _q(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def build_xlsx(rep: dict, results: dict) -> bytes:
    """Книга по отчёту `fleetreport.build` и ответам сети по типам."""
    from .fleetreport import TypePlan
    from .report_sources import availability_references, lease_references
    wb = Workbook()
    a = rep["assume"]
    ok = sorted([t for t in rep["types"] if t.get("status") == "ok"], key=lambda t: t["rank"])
    ctx = rep.get("context") or {}
    inp = ctx.get("inputs") or {}
    picked = a.get("mode") == "fleet" and inp.get("pick_demand") is not None
    comparison = {"own": "Своя сеть для каждого типа", "fixed": "Единое расписание",
                  "sized": "Заданная сеть, парк по налёту"}.get(
        inp.get("comparison"), "Ограничение спроса")
    # «Мой парк» (решение 221): борты и частоты — заданные на витрине, и
    # формулы книги их не подбирают заново. Прежде книга всегда подбирала
    # парк под долю рынка, и 20 бортов на экране становились 38 в Excel.
    fleet = a.get("mode") == "fleet"
    freq_of = {t["icao"]: {p["key"]: p["freq"] for p in t["plan"]["pairs"]} for t in ok}
    plans = {t["icao"]: TypePlan(t["icao"], results[t["icao"]]) for t in ok}
    has_demand = fleet and any(tp.demand is not None for tp in plans.values())

    # ── Допущения ───────────────────────────────────────────────────────
    A = wb.active
    A.title = "Допущения"
    A["A1"] = "Отчёт по парку — допущения"
    A["A1"].font = F_H
    A["A2"] = (f"Сеть: база {ctx.get('base', '—')}, аэропорты {', '.join(ctx.get('airports') or [])}"
               f"{', месяц ' + str(ctx['month']) if ctx.get('month') else ''}; расчёт "
               f"{rep.get('as_of')}. Деньги — EUR в месяц, если не сказано иначе.")
    A["A2"].font = F_NOTE
    A["A3"] = ("Синий — ввод; чёрный — формула; зелёный — ссылка на другой лист; серый — "
               "коэффициенты плеча из расчётного ядра. Жёлтым — главные рычаги.")
    A["A3"].font = F_NOTE
    if fleet:
        A["A4"] = ("Режим «Мой парк»: борты каждого типа и частоты — как на витрине сети "
                   f"(частоты заданы на {len(inp.get('freqs') or {})} парах, остальные — поровну на "
                   "остаток часов). Доля, эластичность, нижняя граница частоты и резерв в этом "
                   "режиме не участвуют — они для режима «Доля рынка».")
        A["A4"].font = F_B
        if has_demand:
            A["A4"] = ("Режим «Мой парк»: борты и частоты из расчёта сети. Для типов с "
                       "ограничением спроса доля и предел пассажиров указаны рядом со ставками.")
    if picked:
        A["A4"] = f"Сравнение «{comparison}». Листы типов содержат расписания из расчёта."
        if inp.get("robust"):
            A["A4"].value += " План подобран при сниженных тарифах."
        A["A4"].font = F_B
    rows = [
        ("Наша доля потока при рыночной цене", a["share"], PCT, True,
         "доля нынешнего потока каждой пары"),
        ("Наша цена к рыночной", a["price"], MULT, True, "множитель к рыночной цене плеча"),
        ("Эластичность доли по цене", a["elasticity"], "0.0", True,
         "ДОПУЩЕНИЕ: доля × цена^(−эластичность); данных об отклике нет"),
        ("Потолок доли", a["share_cap"], PCT, False, "больше — уже не «отжать», а занять рынок"),
        ("Доля после отклика на цену", "=MIN(B5*B6^(-B7),B8)", PCT, False, "формула"),
        ("Загрузка" if fleet else "Плановая загрузка", a["lf_target"], PCT, True,
         ("предел загрузки с учётом спроса" if has_demand else
          "пассажиров на рейс — эта доля кресел" if fleet else "под неё подбираются частоты")),
        ("Рейсов туда-обратно в неделю, не меньше", a["min_freq"], "0", True,
         "реже — не регулярная линия"),
        ("Резерв парка", a["reserve"], PCT, False, "доля от эксплуатационного парка, не меньше борта"),
        ("Средний чек к минимальному", a.get("fare_conv"), MULT, True,
         "пусто — по потоку пары (две строки ниже); число — всем парам одно (решение 210)"),
        ("Дистрибуция, доля выручки", DIST_RATE, PCT, False, "та же величина, что в ядре"),
        ("Цена топлива, EUR/кг", None, EUR2, False,
         "пусто — у каждого плеча своя цена из ядра (по аэропорту вылета)"),
        ("Недель в месяце", "=365.25/12/7", NUM3, False, "календарная величина"),
        ("Средний чек к 10-му перцентилю: уровень K", CONV_K, MULT, False,
         "когда B13 пусто: чек = минимум × K · поток^β ÷ кэш-к-p10; подбор по билетам США (DB1C 2025)"),
        ("Средний чек к 10-му перцентилю: показатель β", CONV_BETA, NUM3, False,
         "чем толще пара, тем дальше средний чек от дешёвых билетов"),
        ("Медиана минимумов агрегатора к 10-му перцентилю", CONV_CACHE_P10, MULT, False,
         "ДОПУЩЕНИЕ: 13 пар США, слабое звено; поток пары меньше B20 берётся как B20"),
        ("Поток пары не меньше, пасс./мес", CONV_Q_MIN, NUM0, False,
         f"в обе стороны; пара без потока — как {CONV_Q_DEFAULT:,} пасс./мес".replace(",", " ")),
    ]
    for i, (lab, v, fmt, key, note) in enumerate(rows, start=5):
        A.cell(i, 1, lab).font = F_CALC
        c = A.cell(i, 2, v)
        c.number_format = fmt
        c.font = F_CALC if isinstance(v, str) and v.startswith("=") else F_IN
        if key:
            c.fill = FILL_KEY
        A.cell(i, 3, note).font = F_NOTE
    SHARE, LFT, MINF, RES, CONV, DIST, FUEL, WPM = (
        f"Допущения!$B${i}" for i in (9, 10, 11, 12, 13, 14, 15, 16))
    PRICE = "Допущения!$B$6"
    CK, CB, CC, CQ = (f"Допущения!$B${i}" for i in (17, 18, 19, 20))

    A["A21"] = "Ставки типов"
    A["A21"].font = F_B
    head = ["Тип", "Кресел", "Лизинг, EUR/мес на борт", "ТОиР, EUR/ч", "ТОиР, EUR/цикл",
            "Экипаж, EUR/ч", "Экипаж, EUR/цикл", "Налёт борта, ч/мес", "Происхождение ставок"]
    if fleet:
        head.append("Бортов, задано")
    if has_demand:
        head.extend(("Предел доли потока пары", "Предел пассажиров на рейс"))
        A.row_dimensions[22].height = 42
        A.column_dimensions["K"].width = 16
        A.column_dimensions["L"].width = 16
    for j, h in enumerate(head, start=1):
        c = A.cell(22, j, h)
        c.font, c.fill, c.alignment = F_B, FILL_HEAD, WRAP
    type_row = {}
    for i, t in enumerate(ok, start=23):
        type_row[t["icao"]] = i
        rt, pv = t.get("rates") or {}, t.get("prov") or {}
        vals = [t["name"], t.get("seats"), t.get("lease_eur_month"), rt.get("maint_fh"),
                rt.get("maint_fc"), rt.get("crew_fh"), rt.get("crew_fc"), t.get("util_h_month"),
                ", ".join(f"{k} — {PROV_RU.get(pv.get(x), pv.get(x))}" for k, x in
                          (("лизинг", "lease"), ("налёт", "util"), ("ТОиР", "maint"), ("экипаж", "crew")))]
        fmts = [None, "0", EUR, EUR, EUR, EUR, EUR, "0", None]
        if fleet:
            vals.append(t["plan"]["fleet"])
            fmts.append("0")
        demand = plans[t["icao"]].demand if has_demand else None
        if demand is not None:
            vals.extend((demand["share"], demand["pax"]))
            fmts.extend((PCT, NUM0))
        for j, (v, f) in enumerate(zip(vals, fmts), start=1):
            c = A.cell(i, j, v)
            if f:
                c.number_format = f
            c.font = F_COEF if j == 2 else (F_NOTE if j == 9 else F_IN)
            if j >= 10:
                c.fill = FILL_KEY
    A.column_dimensions["A"].width = 40
    A.column_dimensions["B"].width = 13
    A.column_dimensions["C"].width = 16
    for col in "DEFGH":
        A.column_dimensions[col].width = 14
    A.column_dimensions["I"].width = 60
    A.column_dimensions["J"].width = 12

    # ── лист каждого типа ───────────────────────────────────────────────
    used = {"Допущения", "Сводка", "Доступность", "Пояснения"}
    tot = {}
    for t in ok:
        tp = plans[t["icao"]]
        limited = fleet and tp.demand is not None
        S = wb.create_sheet(_sheet_name(t["icao"], used))
        r0 = type_row[t["icao"]]
        LEASE, MFH, MFC, CFH, CFC, UTIL, NGIVEN = (f"Допущения!${c}${r0}" for c in "CDEFGHJ")
        demand_share, pax_limit = (f"Допущения!${c}${r0}" for c in "KL")
        S["A1"] = f"{t['name']} — объём, рейсы, борты"
        S["A1"].font = F_H
        S["A2"] = (("Строка — плечо (направление). Частоты (синие, у первого плеча пары) — как на "
                    "витрине; их можно менять: 0 — пара не летается. Серым справа — коэффициенты ядра.")
                   if fleet else
                   ("Строка — плечо (направление). Поток пары можно вписать или поправить: пустой "
                    "поток — пара не летается. Серым справа — коэффициенты ядра."))
        S["A2"].font = F_NOTE
        if limited:
            S["A3"] = ("Пассажиров на рейс одинаково на обоих плечах. Пределы спроса — "
                       f"на листе «Допущения», расчёт доступной доли — в колонках {COMP_LEG}–{CAPTURE}.")
            S["A3"].font = F_NOTE
        H = 4
        cols = COLS + (DEMAND_COLS if limited else [])
        rate_start = len(cols) + 1
        cols += [("ТОиР при 0 пасс., EUR", 14), ("ТОиР на пасс., EUR", 14),
                 ("Экипаж при 0 пасс., EUR", 14), ("Экипаж на пасс., EUR", 14)]
        rate_end = len(cols)
        if picked:
            cols += [("Стресс-тариф, EUR", 13), ("Стресс-выручка, EUR/мес", 16),
                     ("Потеря при −10% пассажиров, EUR/мес", 17)]
            stress_fare_col, stress_rev_col = L(rate_end + 1), L(rate_end + 2)
            pax_loss_col = L(rate_end + 3)
        for j, (h, w) in enumerate(cols, start=1):
            c = S.cell(H, j, h)
            c.font, c.alignment = F_B, WRAP
            c.fill = FILL_COEF if COEF0 <= j <= len(COLS) + 1 or rate_start <= j <= rate_end else FILL_HEAD
            S.column_dimensions[L(j)].width = w
        S.row_dimensions[H].height = 66 if picked else 58
        r = H + 1
        first = r
        for p in tp.pairs:
            legs = p["legs"]
            pr0, pr1 = r, r + len(legs) - 1
            for lg in legs:
                prt = lg.get("parts") or {}
                has = bool(prt)
                # Block time can vary with payload. Retain both terms from the
                # core and scale the leg's costs when the fleet rates are edited.
                rate_costs, rate_slopes = [], []
                for offset, (article, key, fh, fc) in enumerate((
                        ("maintenance", "maint", MFH, MFC), ("crew", "crew", CFH, CFC))):
                    ref = (tp.rates[key + "_fh"] or 0) * lg["block_h"] + (tp.rates[key + "_fc"] or 0)
                    fixed, slope = prt.get(article, (0, 0))
                    col = rate_start + 2 * offset
                    base = S.cell(r, col, fixed)
                    marginal = S.cell(r, col + 1, slope)
                    for cell in (base, marginal):
                        cell.number_format, cell.font, cell.fill = NUM3, F_COEF, FILL_COEF
                    scale = f"*({fh}*H{r}+{fc})/{ref}" if ref else ""
                    rate_costs.append(f"=({base.coordinate}+{marginal.coordinate}*O{r}){scale}*N{r}")
                    rate_slopes.append(marginal.coordinate + scale)
                nav = prt.get("enroute", [0, 0])
                apt = [prt.get("airport_charges", [0, 0])[0] + prt.get("terminal", [0, 0])[0],
                       prt.get("airport_charges", [0, 0])[1] + prt.get("terminal", [0, 0])[1]]
                hnd = prt.get("ground_handling", [0, 0])
                oth = prt.get("other", [0, 0]) if has else [lg["fixed_eur"], lg["per_pax_eur"]]
                coef = [lg.get("fuel_kg0") or 0, lg.get("fuel_kg_per_pax") or 0,
                        lg.get("fuel_price") or 0, nav[0], nav[1], apt[0], apt[1],
                        hnd[0], hnd[1], oth[0], oth[1]]
                for j, v in enumerate(coef, start=COEF0):
                    c = S.cell(r, j, v)
                    c.font, c.fill = F_COEF, FILL_COEF
                    c.number_format = NUM3 if j in (COEF0 + 1, COEF0 + 2) else EUR2
                AF, AG, AH, AI, AJ, AK, AL, AM, AN, AO, AP = (f"{L(COEF0 + k)}{r}" for k in range(11))
                mk = p["market"] if r == pr0 else f"=D{pr0}"
                # Чек к минимуму: заданный — всем, пустой — по потоку пары.
                factor_conv = (f'IF(ISBLANK({CONV}),'
                               f'ROUND({CK}*MAX(IF(N(D{r})>0,N(D{r}),{CONV_Q_DEFAULT}),{CQ})^{CB}/{CC},3),{CONV})')
                row = {
                    1: p["key"], 2: lg["origin"], 3: lg["destination"], 4: mk,
                    5: f'=IF(D{r}="",0,D{r}*{SHARE})', 6: len(legs), 7: f"=E{r}/F{r}",
                    8: lg.get("block_h"), 9: lg.get("seats"), 10: lg.get("max_pax"),
                    11: f"=MIN({LFT}*I{r},J{r})", 12: f"=IF(K{r}>0,G{r}/({WPM}*K{r}),0)",
                    # Частота — у пары: столько, сколько нужно самому полному
                    # плечу, вверх до целого, но не меньше нижней границы.
                    13: f'=IF(D{r}="",0,MAX({MINF},ROUNDUP(MAX(L{pr0}:L{pr1}),0)))',
                    14: f"=M{r}*{WPM}", 15: f"=IF(N{r}>0,MIN(G{r}/N{r},J{r}),0)",
                    16: f"=IF(I{r}>0,O{r}/I{r},0)", 17: lg.get("fare_eur"),
                    18: f"=Q{r}*{PRICE}*{factor_conv}", 19: f"=O{r}*R{r}*N{r}", 20: f"=S{r}*{DIST}",
                    21: f"={AF}+{AG}*O{r}", 22: f"=IF(ISBLANK({FUEL}),{AH},{FUEL})",
                    # Без статей (старый кэш) топливо, ТОиР и экипаж сидят в
                    # «прочем»: показать их отдельно, не задвоив, нельзя.
                    23: f"=U{r}*V{r}*N{r}" if has else 0,
                    24: rate_costs[0] if has else 0, 25: rate_costs[1] if has else 0,
                    26: f"=({AI}+{AJ}*O{r})*N{r}", 27: f"=({AK}+{AL}*O{r})*N{r}",
                    28: f"=({AM}+{AN}*O{r})*N{r}", 29: f"=({AO}+{AP}*O{r})*N{r}",
                    30: f"=S{r}-T{r}-SUM(W{r}:AC{r})", 31: p["dist"],
                    # Борт по дальности поднимает меньше плановой загрузки —
                    # рейсы подобраны по этому пределу (колонка K).
                    32: f'=IF(J{r}<{LFT}*I{r},J{r}/I{r},"")',
                }
                if fleet:
                    row[5] = f"=SUMPRODUCT(O{pr0}:O{pr1},N{pr0}:N{pr1})"
                    row[13] = freq_of[t["icao"]].get(p["key"], 0) if r == pr0 else f"=M{pr0}"
                    row[15] = f"=MIN({LFT}*I{r},J{r})"
                if limited:
                    comp = S[f"{COMP_LEG}{r}"]
                    comp.value = lg.get("comp_week")
                    comp.number_format, comp.font, comp.fill = NUM1, F_COEF, FILL_COEF
                    if r == pr0:
                        mean_comp = S[f"{COMP_PAIR}{r}"]
                        mean_comp.value = f"=IFERROR(AVERAGE({COMP_LEG}{pr0}:{COMP_LEG}{pr1}),0)"
                        mean_comp.number_format, mean_comp.font = NUM1, F_CALC
                        captured = S[f"{CAPTURE}{r}"]
                        captured.value = (f"=IF(M{r}>0,MIN({demand_share},"
                                          f"M{r}/(M{r}+{mean_comp.coordinate})),0)")
                        captured.number_format, captured.font = PCT, F_CALC
                        row[15] = (f"=IF(AND(M{r}>0,ISNUMBER(D{r})),"
                                   f"MIN({pax_limit},D{r}*{captured.coordinate}/(2*N{r}),K{pr0}:K{pr1}),0)")
                    else:
                        row[15] = f"=O{pr0}"
                fm = {4: NUM0, 5: NUM0, 6: "0", 7: NUM0, 8: "0.00", 9: "0", 10: "0", 11: NUM1,
                      12: "0.00", 13: "0", 14: NUM1, 15: NUM1, 16: PCT, 17: EUR2, 18: EUR2,
                      21: NUM0, 22: NUM3, 31: NUM0, 32: PCT}
                for j, v in row.items():
                    c = S.cell(r, j, v)
                    c.number_format = fm.get(j, EUR)
                    if j == 4 and r == pr0 or j == 17 or (fleet and j == 13 and r == pr0):
                        c.font = F_IN
                    elif j in (6, 8, 9, 10, 31):
                        c.font = F_COEF
                    elif j == 32:
                        c.font = F_RNG
                    else:
                        c.font = F_CALC
                if r == pr0 and p.get("market_src"):
                    S.cell(r, 4).comment = Comment(f"Источник потока: {p['market_src']}"[:900],
                                                   "FlightCostApp")
                if picked:
                    stress_fare = S.cell(r, rate_end + 1, lg.get("stress_fare_eur"))
                    stress_fare.font, stress_fare.number_format = F_IN, EUR2
                    c = S.cell(r, rate_end + 2,
                               f'=IF(N{r}=0,0,IF(ISNUMBER({stress_fare_col}{r}),'
                               f'{stress_fare_col}{r}*{PRICE}*{factor_conv}*O{r}*N{r},""))')
                    c.font, c.number_format = F_CALC, EUR
                    marginal_cost = f"{AJ}+{AL}+{AN}+{AP}"
                    if has:
                        marginal_cost += f"+{AG}*V{r}+" + "+".join(rate_slopes)
                    c = S.cell(r, rate_end + 3, f"=10%*(S{r}-T{r}-O{r}*N{r}*({marginal_cost}))")
                    c.font, c.number_format = F_CALC, EUR
                r += 1
        last = r - 1
        S.cell(r, 1, "Итого за месяц").font = F_B
        for j in (5, 14, 19, 20) + tuple(range(23, 31)):
            col = L(j)
            # Объём пары стоит на каждом плече — сумма по парам, не по плечам.
            f = (f"=SUMPRODUCT(E{first}:E{last}/F{first}:F{last})" if j == 5
                 else f"=SUM({col}{first}:{col}{last})")
            c = S.cell(r, j, f)
            c.font, c.border = F_B, THIN
            c.number_format = NUM1 if j == 14 else (NUM0 if j == 5 else EUR)
        tr = r
        rng = lambda col: f"{col}{first}:{col}{last}"            # noqa: E731
        lines = [
            ("Блок-часов в месяц", f"=SUMPRODUCT({rng('N')},{rng('H')})", NUM1),
            ("Бортов в эксплуатации", f"=IF({UTIL}>0,ROUNDUP(B{tr + 1}/{UTIL},0),0)", "0"),
            ("Резерв, бортов", f"=IF(AND({RES}>0,B{tr + 2}>0),MAX(1,ROUNDUP(B{tr + 2}*{RES},0)),0)", "0"),
            ("Бортов всего", f"=B{tr + 2}+B{tr + 3}", "0"),
            ("Лизинг парка", f"=B{tr + 4}*{LEASE}", EUR),
            ("Результат за месяц", f"=AD{tr}-B{tr + 5}", EUR),
            ("Пассажиров в месяц", f"=SUMPRODUCT({rng('N')},{rng('O')})", NUM0),
            ("Кресло-км в месяц", f"=SUMPRODUCT({rng('N')},{rng('I')},{rng('AE')})", NUM0),
            ("Расходы всего", f"=T{tr}+SUM(W{tr}:AC{tr})+B{tr + 5}", EUR),
            ("Себестоимость пассажира, EUR", f"=IF(B{tr + 7}>0,B{tr + 9}/B{tr + 7},0)", EUR2),
            ("CASK, евроцент на кресло-км", f"=IF(B{tr + 8}>0,B{tr + 9}/B{tr + 8}*100,0)", "0.00"),
            ("RASK, евроцент на кресло-км", f"=IF(B{tr + 8}>0,S{tr}/B{tr + 8}*100,0)", "0.00"),
            ("Загрузка средняя",
             f"=IF(SUMPRODUCT({rng('N')},{rng('I')})>0,B{tr + 7}/SUMPRODUCT({rng('N')},{rng('I')}),0)", PCT),
            ("Рейсов туда-обратно в неделю", f"=SUMPRODUCT({rng('M')}/{rng('F')})", "0"),
            ("Налёт борта в эксплуатации, ч/мес", f"=IF(B{tr + 2}>0,B{tr + 1}/B{tr + 2},0)", NUM0),
        ]
        if fleet:
            lines[1] = ("Бортов нужно по налёту", lines[1][1], "0")
            lines[2] = ("Запас бортов (минус — не хватает)", f"=B{tr + 4}-B{tr + 2}", "0")
            lines[3] = ("Бортов всего (задано)", f"={NGIVEN}", "0")
            lines[14] = ("Налёт борта, ч/мес", f"=IF(B{tr + 4}>0,B{tr + 1}/B{tr + 4},0)", NUM0)
        if picked:
            stress_revenue = f"{stress_rev_col}{tr}"
            c = S[stress_revenue]
            c.value = (f'=IF(COUNT({rng(stress_rev_col)})=ROWS({rng(stress_rev_col)}),'
                       f'SUM({rng(stress_rev_col)}),"")')
            c.font, c.border, c.number_format = F_B, THIN, EUR
            c = S[f"{pax_loss_col}{tr}"]
            c.value = f"=SUM({rng(pax_loss_col)})"
            c.font, c.border, c.number_format = F_B, THIN, EUR
            lines.extend((
                ("Стресс-результат за месяц",
                 f'=IF(ISNUMBER({stress_revenue}),B{tr + 6}+'
                 f'({stress_revenue}-S{tr})*(1-{DIST}),"")', EUR),
                ("Результат при −10% пассажиров", f"=B{tr + 6}-{pax_loss_col}{tr}", EUR),
                ("Результат при +10% к цене топлива", f"=B{tr + 6}-10%*W{tr}", EUR),
            ))
        for k, (lab, fml, fmt) in enumerate(lines, start=1):
            S.cell(tr + k, 1, lab).font = F_B if k in (4, 6) else F_CALC
            c = S.cell(tr + k, 2, fml)
            c.number_format, c.font = fmt, (F_B if k in (4, 6) else F_CALC)
        S.freeze_panes = S.cell(H + 1, 4)
        tot[t["icao"]] = {"sheet": S.title, "vol": f"E{tr}", "freq": f"B{tr + 14}",
                          "n_op": f"B{tr + 2}", "spare": f"B{tr + 3}", "fleet": f"B{tr + 4}",
                          "lf": f"B{tr + 13}", "pax": f"B{tr + 7}", "rev": f"S{tr}",
                          "dist": f"T{tr}", "fuel": f"W{tr}", "mnt": f"X{tr}", "crew": f"Y{tr}",
                          "nav": f"Z{tr}", "apt": f"AA{tr}", "hnd": f"AB{tr}", "oth": f"AC{tr}",
                          "lease": f"B{tr + 5}", "res": f"B{tr + 6}", "cpp": f"B{tr + 10}",
                          "cask": f"B{tr + 11}", "rask": f"B{tr + 12}", "util": f"B{tr + 15}"}
        if picked:
            tot[t["icao"]].update(stress=f"B{tr + len(lines) - 2}",
                                  pax_down=f"B{tr + len(lines) - 1}", fuel_up=f"B{tr + len(lines)}")

    # ── Сводка ──────────────────────────────────────────────────────────
    V = wb.create_sheet("Сводка", 0)
    V["A1"] = "Отчёт по парку — сводка"
    V["A1"].font = F_H
    V["A2"] = (("Борты и частоты — как на витрине сети; деньги, загрузка и налёт — у каждого типа "
                "свои. Все числа — ссылки на листы типов и пересчитываются от «Допущений».") if fleet else
               ("Один объём перевозок на все типы; рейсы, борты и деньги — у каждого свои. "
                "Все числа — ссылки на листы типов и пересчитываются от «Допущений»."))
    V["A2"].font = F_NOTE
    if picked:
        V["A2"] = (f"Сравнение «{comparison}». Итоги пересчитываются по листам типов "
                   "и листу «Допущения». Годовой результат равен 12 расчётным месяцам.")
        V.row_dimensions[4].height = 32
    meas = [("Наш объём, пасс./мес", "vol", NUM0), ("Рейсов туда-обратно в неделю", "freq", "0"),
            ("Бортов нужно по налёту" if fleet else "Бортов в эксплуатации", "n_op", "0"),
            ("Запас бортов" if fleet else "Резерв, бортов", "spare", "0"),
            ("Бортов всего", "fleet", "0"), ("Загрузка средняя", "lf", PCT),
            ("Налёт борта, ч/мес", "util", NUM0),
            ("Выручка", "rev", EUR), ("Дистрибуция", "dist", EUR), ("Топливо", "fuel", EUR),
            ("ТОиР", "mnt", EUR), ("Экипаж", "crew", EUR), ("Аэронавигация", "nav", EUR),
            ("Аэропорт", "apt", EUR), ("Обслуживание", "hnd", EUR), ("Прочее", "oth", EUR),
            ("Лизинг парка", "lease", EUR), ("Результат за месяц", "res", EUR),
            ("Себестоимость пассажира, EUR", "cpp", EUR2),
            ("CASK, евроцент", "cask", "0.00"), ("RASK, евроцент", "rask", "0.00")]
    V.cell(4, 1, "Мера").font = F_B
    V.cell(4, 1).fill = FILL_HEAD
    for j, t in enumerate(ok, start=2):
        c = V.cell(4, j, t["name"])
        c.font, c.fill, c.alignment = F_B, FILL_HEAD, WRAP
    res_row = None
    detail_start = 9 if picked else 5
    for i, (lab, k, fmt) in enumerate(meas, start=detail_start):
        V.cell(i, 1, lab).font = F_B if k in ("res", "fleet") else F_CALC
        if k == "res":
            res_row = i
        for j, t in enumerate(ok, start=2):
            a_ = tot[t["icao"]]
            c = V.cell(i, j, f"={_q(a_['sheet'])}!{a_[k]}")
            c.number_format = fmt
            c.font = Font(name=FONT, color="008000", bold=(k in ("res", "fleet")))
    rk = detail_start + len(meas)
    incomplete = picked and (len(ok) != len(rep["types"]) or rep.get("partial_pairs") or
                             any(t["cut"] or t["plan"]["skipped"] or t["plan"]["overbooked"] for t in ok))
    if incomplete:
        V["A3"] = "Неполное расписание или недостаточно бортов. Места не присвоены."
        V["A3"].font = F_B
    V.cell(rk, 1, "Место по результату").font = F_B
    last_col = L(1 + len(ok))
    for j, _ in enumerate(ok, start=2):
        c = V.cell(rk, j, "—" if incomplete else f"=RANK({L(j)}{res_row},$B${res_row}:${last_col}${res_row})")
        c.font, c.number_format = F_B, "0"
    V.cell(rk + 2, 1, "Модель при выгрузке, EUR/мес").font = F_NOTE
    for j, t in enumerate(ok, start=2):
        c = V.cell(rk + 2, j, t["plan"]["result"])
        c.number_format, c.font = EUR, F_COEF
    V.cell(rk + 3, 1, ("Пока «Допущения» не менялись, результат совпадает с моделью; расхождение "
                       "после правок — это ваши правки.")).font = F_NOTE
    if picked or has_demand:
        annual = 5 if picked else 3
        V.cell(annual, 1, "Результат за год, EUR").font = F_B
        for j, t in enumerate(ok, start=2):
            c = V.cell(annual, j, f"={L(j)}{res_row}*12")
            c.font, c.fill, c.number_format = F_B, FILL_KEY, EUR
            if picked:
                a_ = tot[t["icao"]]
                stress_ref = f"{_q(a_['sheet'])}!{a_['stress']}"
                c = V.cell(annual + 1, j, f'=IF(ISNUMBER({stress_ref}),{stress_ref}*12,"")')
                c.font, c.fill, c.number_format = F_B, FILL_HEAD, EUR
                for offset, key in enumerate(("pax_down", "fuel_up"), start=2):
                    c = V.cell(annual + offset, j, f"={_q(a_['sheet'])}!{a_[key]}*12")
                    c.font, c.fill, c.number_format = F_B, FILL_HEAD, EUR
    if picked:
        V.cell(6, 1, "Стресс-результат за год, EUR").font = F_B
        V.cell(7, 1, "При −10% пассажиров, EUR/год").font = F_B
        V.cell(8, 1, "При +10% к цене топлива, EUR/год").font = F_B
        stress_note_row = rk + 4
        if any(t["plan"].get("stress_result") is not None for t in ok):
            V.cell(stress_note_row, 1, "Стресс-результат при выгрузке, EUR/год").font = F_NOTE
            for j, t in enumerate(ok, start=2):
                stress_result = t["plan"].get("stress_result")
                if stress_result is not None:
                    c = V.cell(stress_note_row, j, stress_result * 12)
                    c.font, c.number_format = F_COEF, EUR
            stress_note_row += 1
        V.cell(stress_note_row, 1, "Пустой стресс-результат означает, что для выполняемого плеча "
               "нужно заполнить стресс-тариф на листе типа.").font = F_NOTE
    V.column_dimensions["A"].width = 44 if picked else 36
    for j in range(2, 2 + len(ok)):
        V.column_dimensions[L(j)].width = 18

    # ── Доступность ─────────────────────────────────────────────────────
    D = wb.create_sheet("Доступность")
    D["A1"] = "Что реально можно получить"
    D["A1"].font = F_H
    D["A2"] = ("Сведения о поставках, сертификации и ценах — не расчёт; данные на "
               f"{rep.get('availability_as_of') or '—'} из обзоров со списками источников.")
    D["A2"].font = F_NOTE
    r = 4
    for t in ok:
        av = t.get("availability")
        D.cell(r, 1, t["name"]).font = F_B
        if not av:
            D.cell(r, 2, "сведений о поставках этого типа нет").font = F_NOTE
            r += 2
            continue
        D.cell(r, 2, av.get("status")).font = F_B
        r += 1
        for pt in av.get("points") or []:
            c = D.cell(r, 2, pt)
            c.alignment, c.font = WRAP, F_CALC
            r += 1
        D.cell(r, 2, f"Цена: {av.get('price')} — {av.get('price_note')}").font = F_CALC
        r += 1
        for ref in availability_references(t) + [item["label"] for item in lease_references(t)]:
            D.cell(r, 2, ref).font = F_NOTE
            r += 1
        r += 1
    D.column_dimensions["A"].width = 22
    D.column_dimensions["B"].width = 120

    # ── Пояснения ───────────────────────────────────────────────────────
    P = wb.create_sheet("Пояснения")
    P["A1"] = "Как устроена книга"
    P["A1"].font = F_H
    text = [
        "Расчёт — FlightCostApp (flightcost.app). Вопрос: мы перевозим такую долю нынешнего "
        "потока на этих парах — сколько рейсов, бортов и денег это стоит на каждом типе.",
        "Объём пары = поток × доля после отклика на цену. Доля после отклика = доля × "
        "цена^(−эластичность), не больше потолка. Эластичность — допущение: открытых данных "
        "об отклике доли на цену по парам нет.",
        "Рейсов туда-обратно в неделю — сколько нужно самому полному плечу пары при плановой "
        "загрузке, вверх до целого, но не меньше нижней границы. Пассажиров на рейс — объём "
        "плеча на рейсы, не больше, чем борт поднимет на этой дальности.",
        "Бортов в эксплуатации — блок-часы расписания на налёт борта, вверх до целого; резерв — "
        "доля от них, не меньше одного борта. Лизинг платится за все борта, включая резерв.",
        "Топливо = (кг при 0 пасс. + кг на пасс. × пассажиров) × цена. ТОиР и экипаж зависят от загрузки. "
        "При правке ставок стоимость на плече меняется пропорционально сумме ставок за блок-часы и цикл. Сборы и обслуживание — коэффициенты ядра на рейс и на "
        "пассажира при этом типе и этих аэропортах; другой аэропорт — новый расчёт ядром.",
        "Выручка = пассажиры × рыночная цена × наша цена к рыночной × средний чек к "
        "минимальному; дистрибуция — доля выручки.",
        "Ставки с пометкой «заготовка» — параметрическая оценка от массы и кресел, не данные.",
        "Расписание проверено только суммой часов: развороты, ночёвки и окна аэропортов не "
        "проверяются.",
    ]
    if picked:
        for i in (5, 7, 8, 9, 11, 12):
            A.row_dimensions[i].hidden = True
        text[:4] = [
            f"Сравнение «{comparison}». Линии, частоты и число бортов перенесены из подбора. "
            "Годовой результат равен выручке за вычетом всех расходов, включая лизинг.",
            "Налёт на борт уже учитывает резерв. Суммарный налёт проверяется для заданного парка."
        ]
    if has_demand:
        text.append(
            "В режиме «Мой парк» с ограничением спроса доступная доля — меньшая из "
            "заданной доли и доли нашей частоты в сумме с частотой конкурентов. "
            "Частота конкурентов — среднее по плечам с наблюдениями, при их отсутствии "
            "используется ноль. Пассажиры на рейс — поток пары × доступная доля ÷ число "
            "рейсов в обе стороны за месяц, в пределах заданного потолка пассажиров "
            "и меньшей вместимости при плановой загрузке на двух плечах."
        )
    if picked:
        text.append(
            "Стресс-сценарий использует сниженные тарифы по плечам из расчёта сети. На листе "
            "типа их можно менять. К обоим наборам тарифов применяются один множитель цены "
            "и один коэффициент перевода в средний чек. Частоты, пассажиры и расходы берутся "
            "из того же расписания. Дистрибуция меняется пропорционально выручке."
        )
        text.append(
            "При уменьшении числа пассажиров на 10% меняются выручка, дистрибуция и расходы, "
            "зависящие от пассажиров. При росте цены топлива на 10% меняются расходы на топливо. "
            "Каждый сценарий рассчитан отдельно при тех же частотах и числе бортов."
        )
    for i, s in enumerate(text, start=3):
        c = P.cell(i, 1, s)
        c.alignment, c.font = WRAP, F_CALC
    if picked:
        for i in range(3, len(text) + 3):
            P.row_dimensions[i].height = 60
    P.column_dimensions["A"].width = 120

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
