"""Вычислитель аэропортовых сборов.

Правила НЕ живут в коде. Здесь только механика: ограниченный набор общих
баз начисления и модификаторов, расширяемый по подтверждённым тарифам,
а не отдельными формулами под каждый аэропорт.

Сами ставки приезжают из домена `airport_charge` хранилища, где каждая
строка тарифа лежит отдельным фактом: числовая ставка в поле value (её
проверяют валидаторы гейта), остальное описание правила — в value_text.
Так ставка остаётся под контролем гейта, а условия применения едут вместе
с ней и не требуют отдельной таблицы.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, asdict, replace

# ---------- базы начисления ----------
# Русские подписи баз для разбора. Коды остаются английскими по решению 27.
#
# Отдельно про turnaround: это ОДНО обслуживание борта в аэропорту —
# прилёт плюс вылет, — а не рейс туда-обратно. Русское «оборот» в
# разговоре чаще означает второе, поэтому здесь оно не используется.
BASE_RU = {
    "per_turnaround":    "за обслуживание (прилёт + вылет)",
    "per_gate_turn":     "за обслуживание у выхода (половина за активное прибытие/вылет)",
    "per_movement":      "за движение (отдельно посадка и взлёт)",
    "per_tonne_mtow":    "за тонну максимальной взлётной массы",
    "per_mass":          "по паспортной массе ВС (вид массы и единицы — в тарифе)",
    "per_tonne_above":   "за тонну массы сверх порога полосы",
    "per_departing_pax": "за вылетающего пассажира",
    "per_arriving_pax":  "за прибывающего пассажира",
    "per_quantity":      "за фактически использованные единицы услуги",
    "per_100kg":         "за 100 кг груза и почты",
    "per_hour":          "за час стоянки",
    "per_15min":         "за 15 минут стоянки",
    "per_10min_position": "за начатые 10 минут на позиции, до трёх часов",
    "per_positioning":   "за время позиционирования и начатые сутки стоянки",
    "per_tonne_15min_parking": "за тонну MTOW и 15 минут стоянки",
    "per_hour_above":    "за час стоянки сверх порога",
    "per_tonne_hour_above": "за тонну массы за час стоянки сверх порога",
    "per_day":           "за сутки стоянки",
    "per_day_above":     "за сутки стоянки сверх порога",
    "per_tonne_day_above": "за тонну за начатые сутки сверх порога",
    "per_pax_per_movement": "за пассажира при посадке и при взлёте",
    "per_service_unit":  "за единицу обслуживания",
}
# Подписи кодов статей. Код остаётся английским и идентификатором
# (решение 27), а в разборе стоит подпись: строка «Сбор EDDF: gh_infra_pax»
# посреди русского текста требует знания нашего же словаря.
#
# Словарь НЕПОЛОН намеренно и полным не станет: коды приходят из тарифных
# документов, и новый аэропорт может завести свой. Незнакомый код
# показывается как есть — это честнее выдуманного перевода, и заодно
# видно, что статью стоит подписать.
CODE_RU = {
    "landing":        "посадка",
    "landing_pax":    "посадка, пассажирская часть",
    "landing_invest": "посадка, инвестиционная составляющая",
    "landing_night":  "посадка, ночная надбавка",
    "night_movement": "ночная надбавка за движение",
    "pbb":            "телетрап",
    "bhs":            "багажная система",
    "passenger":      "пассажирский сбор",
    "security":       "авиационная безопасность",
    "prm":            "маломобильные пассажиры",
    "noise":          "шум",
    "noise_program":  "программа снижения шума",
    "parking":        "стоянка",
    "parking_pier":   "стоянка у телетрапа",
    "slot_coordination": "координация слотов",
    "gh_infra":       "инфраструктура наземного обслуживания",
    "gh_infra_pax":   "инфраструктура, пассажирская часть",
    "gh_infra_dg":    "инфраструктура, опасные грузы",
    "aerodrome":      "аэродромное обеспечение",
    "meteo":          "метеообеспечение",
    "border":         "пограничный контроль",
    "demand":         "сбор за спрос",
    "municipal_tax":  "муниципальная надбавка",
    "terminal":       "терминальный сбор",
    "emission":       "выбросы",
    "waiting_area":   "зал ожидания у выхода",
    "deicing_infra":  "инфраструктура противообледенения",
    "water_infra":    "инфраструктура воды и стоков",
    "baggage_processing": "обработка вылетающего багажа",
    "docking":        "система докования",
    "cuss":           "расходники киосков регистрации",
    "lighting":       "светотехническое обеспечение",
    "boarding_bridge": "телетрап",
    "de_icing":       "противообледенительная обработка",
    "fuel_infra":     "инфраструктура заправки",
    "cargo":          "грузовой сбор",
    "transfer":       "трансферные пассажиры",
    "holdroom":       "зал ожидания у выхода",
    "ticket_counter": "общие стойки регистрации",
    "bso":            "общая служба багажа",
    "baggage_claim":  "выдача багажа",
    "baggage_outbound": "отправление багажа",
    "bmu":            "комплектация багажа",
    "fis":            "обработка международных прибытий",
    "custodial":      "уборка общих зон",
    "pfc":            "пассажирский инфраструктурный сбор",
    "gate_turn":      "использование выхода за обслуживание",
    "cargo_apron":    "грузовой перрон",
    "west_side":      "международный комплекс West Side",
    "off_hours":      "обслуживание вне рабочих часов",
    "joint_use":      "совместно используемые площади",
    "customs_facility": "таможенный комплекс",
    "unauthorized_gate": "использование выхода без разрешения",
    "unauthorized_counter": "использование стоек без разрешения",
    "unauthorized_parking": "стоянка без разрешения",
    "ramp_notice":    "просрочка освобождения перрона",
    "irregular_parking": "просрочка освобождения нестандартной стоянки",
    "spill_cleanup":  "уборка разлива топлива",
}

EVENT_RU = {
    "movement":   "отдельно за посадку и за взлёт",
    "landing":    "один раз за посадку",
    "takeoff":    "один раз за взлёт",
    "turnaround": "один раз за обслуживание борта",
}

# Счётчики событий в ОДНОМ аэропорту за одну единицу расчёта. Раньше
# движений было жёстко одно, и при n = 1 признак начисления не различал
# ничего: `movement`, `landing` и `turnaround` давали один и тот же
# множитель. Защита от самой частой ошибки разбора лежала без применения
# и проявилась бы разом на всех аэропортах в день, когда число изменится.
#
# За оборот каждый конец маршрута видит один прилёт и один вылет: два
# движения, одну посадку, одно обслуживание, один вылет с пассажирами.
# Значения здесь — умолчания; расчёт подаёт свои, выведенные из плеч.
EVENT_COUNTS = {"movements": 2, "landings": 1, "turnarounds": 1,
                "departures": 1}

# Значения масс ВС уже хранятся в метрических тоннах. В правилах
# оставляем исходные единицы ставки, не создавая отдельную базу на каждый
# аэропорт, вид массы или единицу (решение 0066).
KG_PER_LB = 0.45359237                # международный фунт, точно
MASS_BASIS = {"mtow": "mtow_t", "mlw": "mlw_t"}
MASS_UNITS_T = {"tonne": 1.0, "1000lb": KG_PER_LB, "100kg": 0.1, "500kg": 0.5, "2000kg": 2.0}
MASS_ROUND = {None, "ceil_unit", "nearest_unit", "floor_unit"}


def _mass_available(c: dict, rule) -> bool:
    field = MASS_BASIS.get(rule.mass_basis)
    mass = c.get(field) if field else None
    return (isinstance(mass, (int, float)) and not isinstance(mass, bool)
            and math.isfinite(mass) and mass > 0)


def _per_mass(c, r):
    """Количество тарифных единиц, умноженное на число начислений.

    Округляется количество единиц (например, тысяч фунтов), НЕ масса в
    тоннах и НЕ готовая сумма. По умолчанию округления нет.
    """
    if r.mass_basis not in MASS_BASIS or r.rate_unit not in MASS_UNITS_T \
            or r.round_mass not in MASS_ROUND:
        raise ValueError(f"некорректная массовая база у {r.code}: "
                         f"{r.mass_basis}/{r.rate_unit}/{r.round_mass}")
    units = max(0.0, c[MASS_BASIS[r.mass_basis]] - r.threshold) / MASS_UNITS_T[r.rate_unit]
    if r.round_mass == "ceil_unit":
        units = math.ceil(units - 1e-10)
    elif r.round_mass == "nearest_unit":
        units = math.floor(units + 0.5 + 1e-10)
    elif r.round_mass == "floor_unit":
        units = math.floor(units + 1e-10)
    if r.mass_bands is not None:
        # Каждая доля действует только между этим и следующим порогом.
        upper = [edge for edge, _ in r.mass_bands[1:]] + [units]
        units = sum(max(0.0, min(units, end) - start) * share
                    for (start, share), end in zip(r.mass_bands, upper, strict=True))
    return units * c["n"]


# Подстановка расчётных пассажиров допустима только для явно размеченной ставки.
ITEM_COUNTS = {"checked_bags", "boarding_passes_printed", "baggage_tags_printed",
               "kiosk_receipts_printed"}
QUANTITY_KEYS = {
    "pfc_pax", "fuel_us_gal", "unauthorized_gate_uses",
    "unauthorized_counter_positions", "unauthorized_parking_uses",
    "ramp_notice_min", "irregular_notice_min", "spill_cleanup_min", "occupied_area_m2",
    "nox_lto_kg",
} | ITEM_COUNTS


def _per_quantity(c, r):
    units = max(0.0, c[r.quantity_key] - r.threshold) / r.quantity_unit
    if r.round_quantity == "ceil_unit":
        units = math.ceil(units - 1e-10)
    elif r.round_quantity == "nearest_unit":
        units = math.floor(units + .5 + 1e-10)
    elif r.round_quantity == "floor_unit":
        units = math.floor(units + 1e-10)
    return units * c["n"]


def _parking_days_above(c, r):
    return math.ceil(max(0.0, c["park_h"] - r.threshold) / 24.0)


def _per_tonne_15min_parking(c, r):
    """Aena §2.3.1: исключить 00:00–06:00, применить потолок каждых 24 часов."""
    minutes = c["park_h"] * 60
    start = c["parking_start_local_minute"]
    quantity = 0.0
    for day in range(math.ceil(minutes / 1440)):
        duration = min(1440, minutes - day * 1440)
        end = start + duration
        free = max(0, min(end, 360) - start) + min(360, max(0, end - 1440))
        quarters = math.ceil((duration - free) / 15 - 1e-10)
        cap = r.parking_caps[min(day, 1)]
        quantity += min(c["mtow_t"] * quarters, cap / r.rate)
    return quantity


def _position_discount(start, minutes, rule):
    if rule.overnight_policy == "half_after_21" and start > 1260 and 1440 <= start + minutes <= 1920:
        return 0.5
    return 1.0


def _per_10min_position(c, r):
    minutes = c["park_h"] * 60
    return math.ceil(min(180, minutes) / 10 - 1e-10) * _position_discount(
        c.get("parking_start_local_minute"), minutes, r)


def _per_positioning(c, r):
    """Positioning bands followed by the published 24-hour parking charge."""
    minutes = c["park_h"] * 60
    start = c["parking_start_local_minute"]
    change_at = 180
    if r.overnight_policy == "daily_after_22" and start + minutes >= 1440:
        change_at = min(change_at, max(0, 1320 - start))
    span = min(minutes, change_at)
    position = 0.0
    previous = 0
    for end, rate in r.position_bands:
        started = math.ceil(max(0, min(span, end) - previous) / 10 - 1e-10)
        position += started * rate
        previous = end
    days = math.ceil(max(0, minutes - change_at) / 1440 - 1e-10)
    return position * _position_discount(start, minutes, r) / r.rate + days


def _noise_units(rule, context, unknown):
    units = None
    for event, clock in (("landing", "arrival_local_minute"), ("takeoff", "departure_local_minute")):
        count = context[EVENT_COUNT_KEY[event]]
        if not count or rule.events not in ("movement", event):
            continue
        minute = context.get(clock)
        if minute is None:
            unknown.setdefault(clock, set()).add(rule.code)
            continue
        factor = 6 if minute < 360 else 1
        if rule.noise_time_rate == "ber_2026" and minute >= 1320:
            factor = 2 if minute < 1380 else 3 if minute < 1410 else 4
        units = (units or 0) + factor * count
    return units


BASES = {
    "per_turnaround":    lambda c, r: 1.0,
    "per_gate_turn":     lambda c, r: c["n"] / 2.0,
    "per_movement":      lambda c, r: c["n"],
    "per_tonne_mtow":    lambda c, r: c["mtow_t"] * c["n"],
    "per_mass":          _per_mass,
    # Накопительная полоса: платится за тонны СВЕРХ её нижней границы, а
    # предыдущие полосы оплачены своими строками. Симметрична
    # `per_hour_above` и пользуется тем же полем `threshold`.
    #
    # Обходилось разложением на ставку за тонну плюс постоянный член со
    # знаком: на Порту 8,93 × 78 − 136,00. Арифметика верна, но её
    # повторяет агент, и ошибка в знаке даёт правдоподобный результат.
    "per_tonne_above":   lambda c, r: max(0.0, c["mtow_t"] - r.threshold) * c["n"],
    "per_departing_pax": lambda c, r: c["pax"] * c["departures"],
    "per_arriving_pax":  lambda c, r: c["pax"] * c["landings"],
    "per_quantity":      _per_quantity,
    "per_100kg":         lambda c, r: math.ceil(c["cargo_kg"] / 100) * c["n"],
    "per_hour":          lambda c, r: math.ceil(c["park_h"]),
    "per_15min":         lambda c, r: math.ceil(c["park_h"] * 4),
    "per_10min_position": _per_10min_position,
    "per_positioning":  _per_positioning,
    "per_tonne_15min_parking": _per_tonne_15min_parking,
    # показатель степени задаётся строкой правила: 0.5 у en-route,
    # 0.70 у терминальных сборов в схеме SES. Дефолта тут быть не должно.
    "per_service_unit":  lambda c, r: (c["mtow_t"] / 50.0) ** r.exponent,
    # Ступенчатая стоянка: базовый сбор покрывает первые threshold часов,
    # эта база считает только часы сверх порога. Встретилась во Франкфурте
    # (43.33 за первые 3 часа, дальше 63.63 за каждый начатый час).
    "per_hour_above":    lambda c, r: max(0, math.ceil(c["park_h"] - r.threshold)),
    # Шереметьево: стоянка иностранных пользователей — «за 1 сутки», а
    # российских — «за 1 час». Одна статья, две единицы времени.
    "per_day":           lambda c, r: math.ceil(c["park_h"] / 24.0),
    # Аэровокзальный сбор в России берётся с прибывающих, убывающих и
    # транзитных: оборот платит за пассажира дважды. `per_departing_pax`
    # дал бы половину и выглядел бы обеспеченным документом.
    "per_pax_per_movement": lambda c, r: c["pax"] * c["n"],
    # Нарита: стоянка «за каждые 24 часа сверх первых шести, неполные —
    # как полные». Сутки считаются от порога, а не от посадки.
    "per_day_above":     _parking_days_above,
    "per_tonne_day_above": lambda c, r: c["mtow_t"] * _parking_days_above(c, r),
    # Индия (ордера AERA): стоянка «в рупиях за тонну МВМ за час», первые
    # два часа бесплатно, начатый час — как полный. Обходилось бы
    # разложением «ставка × масса» в само число ставки, но тогда правило
    # держит массу эталонного типа и врёт на любом другом. Масса
    # округляется полем `round_mtow`, как у посадки.
    "per_tonne_hour_above": lambda c, r: c["mtow_t"] * max(
                             0, math.ceil(c["park_h"] - r.threshold)),
}
# Базы, зависящие от времени стоянки. Для долевого правила (`pct_of`)
# только они умножают долю: «5% от посадочного за каждый час» — это доля
# раз в час, а «5% от посадочного» с базой per_movement — доля один раз,
# как заведено в Барселоне и Дохе до появления этого списка.
TIME_BASES = {"per_hour", "per_15min", "per_hour_above", "per_day", "per_day_above",
              "per_tonne_hour_above", "per_tonne_day_above", "per_tonne_15min_parking",
              "per_10min_position", "per_positioning"}
# `nearest_tonne` — Бангалор: «based on the nearest MT». Не `round()`:
# банковское округление даёт 78,5 → 78, а документ имеет в виду
# арифметическое.
ROUND = {None: lambda x: x, "ceil_tonne": math.ceil, "ceil_hour": math.ceil,
         "nearest_tonne": lambda x: math.floor(x + 0.5)}
# `takeoff` — отдельно от `landing`, потому что аэропорт вправе тарифицировать
# их по РАЗНЫМ категориям: у Франкфурта шум при посадке и при взлёте
# отнесён к разным шкалам (§1.2.6 и §1.2.7), и B738 стоит в категории 3 на
# посадке и 6 на взлёте. «Движение» с одной категорией на оба события
# занижало взлёт почти у всех типов.
EVENTS = ("movement", "landing", "takeoff", "turnaround")

# Сколько раз срабатывает правило с этим признаком начисления.
EVENT_COUNT_KEY = {"movement": "movements", "landing": "landings",
                   "takeoff": "departures",
                   "turnaround": "turnarounds"}

# Закрытый словарь условий применения.
#
# Без него правило с выдуманным ключом — скажем, {"season": "summer"} —
# спокойно проходит гейт, ложится в базу и НИКОГДА не срабатывает: в
# контексте расчёта такого ключа нет, сравнение всегда ложно. Ни ошибки,
# ни предупреждения, просто статья тихо отсутствует в сумме. Тот же класс
# отказа, что и валидатор, который ни разу не срабатывал.
CONDITION_KEYS = {
    "flight",        # EEA | INTL | domestic
    "pax_type",      # local | transfer | transit
    "dest",          # ступень шкалы направлений, см. DOMAINS
    "month",         # 1-12, месяц ВЫЛЕТА, не дата справочника
    "night",         # bool
    "noise_cat",     # int; у аэропортов с раздельными шкалами — при посадке
    "noise_cat_dep", # int, категория шума при взлёте (Франкфурт §1.2.7)
    "cargo",         # bool
    "carrier_type",  # passenger | cargo — вид перевозчика, не груз на борту
    "landing_permit", # permitted | non_permitted — разрешение аэропорта
    "terminal_apron", # bool, использует ли перевозчик терминальный перрон
    "revenue_landing", # bool, платная посадка по определению документа
    "stand",         # apron | pier
    "stand_group",   # int, группа стоянки
    "ac_group",      # int, группа ВС у оператора
    "ac_class",      # int, класс ВС у оператора
    "mtow_t",        # интервал (lo, hi]
    "pax",           # расчётное число пассажиров одного движения
    "pax_per_mtow",  # интервал
    "park_h",        # интервал
    "park_h_over_free",
    "return_technical",
    "operator",      # national | foreign — свой или иностранный эксплуатант
                     # (Россия: два прейскуранта на один аэропорт)
    "terminal",      # буква или цифра терминала: у Шереметьево ставка
                     # аэровокзального сбора своя у B/C/D и у E/F
    "other",         # ИКАО другого конца плеча: Пулково держит отдельный
                     # прейскурант на внутренние линии в Москву и обратно
    "seats",         # число кресел борта: Нарита берёт за багажную систему
                     # по полосам кресел, а не по массе
}

LOCAL_MOVEMENT_TIMES = {
    "arrival_local_minute": "местное время посадки",
    "departure_local_minute": "местное время взлёта",
}
LOCAL_TIMES = {**LOCAL_MOVEMENT_TIMES, "parking_start_local_minute": "местное время начала стоянки"}

# Входы использования услуг. Словарь общий для валидатора, CLI и
# построителя контекста: добавление услуги не создаёт третью схему.
SERVICE_INPUT_DOMAINS = {
    "fee_status": {"signatory", "non_signatory"},
    "body_class": {"narrow", "wide"},
    "terminal_agreement": {"arra_2023", "farra", "tariff"},
    "terminal_facility": {"T1.5", "T5", "T6", "T6_68B", "TBIT", "MSC", "other"},
    "common_use_holdroom": {True, False},
    "common_use_counter": {True, False},
    "common_use_bso": {True, False},
    "common_use_baggage_claim": {True, False},
    "common_use_baggage_outbound": {True, False},
    "common_use_bmu": {True, False},
    "fis_use": {True, False},
    "arrival_type": {"domestic", "precleared", "international"},
    "separate_bridge": {True, False},
    "high_volume_gate": {True, False},
    "gate_turn_billable": {True, False},
    "ferry": {True, False},
    "west_side_use": {True, False},
    "off_hours_use": {True, False},
    "souls_on_board": (0.0, 2000.0),
    "parking_area": {"none", "remote", "contact", "tier1", "tier2"},
    "parking_chargeable": {True, False},
    "landing_standard_rate": {True, False},
    "propulsion": {"jet", "turboprop", "piston"},
    "bridge_billable_h": (0.0, 240.0),
    "runway_turn_h": (0.0, 240.0),
    "parking_standard_rate": {True, False},
    "cuss_supplies_charged": {True, False},
    "docking_fitted": {True, False},
    "waiting_area": {"main", "south", "north", "none"},
    "stand_power_fitted": {True, False},
    "rcs_eligible": {True, False},  # подтверждённая льгота UDAN для конкретного рейса
    "parking_credit": {True, False},
    "cargo_apron_use": {True, False},
    "joint_use": {True, False},
    "customs_facility_use": {True, False},
    "fuel_flowage_separate": {True, False},
    **dict.fromkeys(LOCAL_TIMES, (0, 1439)),
    **{k: (0.0, 1e9) for k in QUANTITY_KEYS},
}
CONDITION_KEYS |= set(SERVICE_INPUT_DOMAINS)

# Кому адресован пропуск значения (решение 78).
#
#   data     величину определяет ТИП: класс ВС, категория шума. Их не
#            знает пользователь и не должен знать — отсутствие есть
#            вопрос к нам, к полноте справочника.
#   input    величину определяет операция дня: перрон, группа стоянки,
#            часы стоянки, месяц, ночь, вид пассажира, груз. Справочного
#            значения не существует: на этапе планирования никто не
#            знает, к какому перрону встанет борт. Отсутствие есть
#            вопрос к пользователю.
#   derived  величину считает сама модель из маршрута и типа. Пропуск
#            здесь не вопрос ни к кому, а дефект расчёта.
#
# Слияние трёх в одно заставило бы разбор винить данные в том, чего не
# ввёл человек, — и наоборот.
KEY_ORIGIN = {
    "ac_class": "data", "noise_cat": "data", "noise_cat_dep": "data",
    "ac_group": "data",

    "stand": "input", "stand_group": "input", "park_h": "input",
    "operator": "input", "terminal": "input",
    "carrier_type": "input", "landing_permit": "input",
    "terminal_apron": "input", "revenue_landing": "input",
    "other": "derived", "seats": "derived",
    "park_h_over_free": "input", "month": "input", "night": "input",
    "pax_type": "input", "cargo": "input", "return_technical": "input",

    "dest": "derived", "flight": "derived", "mtow_t": "derived",
    "pax": "derived", "pax_per_mtow": "derived",
}
KEY_ORIGIN.update({k: "input" for k in SERVICE_INPUT_DOMAINS})
KEY_ORIGIN["occupied_area_m2"] = "data"

# Условие без адресата — тот же тихий отказ, что условие без источника:
# оно попадёт в отчёт о полноте и не будет знать, кому адресовано.
# Проверяется при загрузке модуля, а не при первом промахе.
assert set(KEY_ORIGIN) == CONDITION_KEYS, (
    "у условий нет адресата пропуска: "
    f"{sorted(CONDITION_KEYS - set(KEY_ORIGIN))}; лишние: "
    f"{sorted(set(KEY_ORIGIN) - CONDITION_KEYS)}")


# Величины, которые контекст подаёт помимо условий: они входят в базы
# начисления. `pax` используется и для отбора ставок по загрузке.
CONTEXT_VALUES = {"pax", "cargo_kg", "mlw_t"} | set(EVENT_COUNTS)


def check_context(ctx: dict) -> None:
    """Контекст обязан подавать РОВНО те ключи, что перечислены в словаре.

    Настоящий контракт задаёт не `CONDITION_KEYS`, а тот `dict`, который
    собирает расчёт. Пока эти два списка никем не сверялись, восемь ключей
    из пятнадцати не приходили никогда — правило с таким условием проходило
    `self_check` (ключ в словаре есть, область непуста) и не срабатывало ни
    разу, потому что `ctx.get(k)` возвращал `None`. Во Франкфурте так
    умирали 90 правил из 99 и 85% суммы.

    Это тот же класс отказа, что решение 21, только с другой стороны: там
    выдуманный ключ проходил гейт и не срабатывал, здесь настоящий.

    Падение, а не предупреждение. Иначе ключ можно завести, не научив
    расчёт его подавать, и повторение — вопрос времени.
    """
    keys = set(ctx)
    # Вызов оценщика только с поштучными или массовыми правилами
    # мог обходиться без числа пассажиров. Маршрут передаёт его всегда.
    optional = {"pax", "bridge_billable_h", "runway_turn_h", "parking_standard_rate",
                "cuss_supplies_charged", "docking_fitted", "waiting_area", "nox_lto_kg"} | ITEM_COUNTS
    missing = CONDITION_KEYS - keys - optional - LOCAL_TIMES.keys()
    extra = keys - CONDITION_KEYS - CONTEXT_VALUES - {"n"}
    if missing or extra:
        raise KeyError(
            "контекст расчёта разошёлся с CONDITION_KEYS"
            + (f"; не подаётся: {sorted(missing)}" if missing else "")
            + (f"; лишнее: {sorted(extra)}" if extra else "")
            + ". Условие, которого нет в контексте, не срабатывает молча — "
              "заведи источник значения или убери ключ из словаря")


CONTEXT_PREFIX = "charge_context"


def parse_context_value(key: str, raw):
    """Значение условия из строки, с проверкой по области.

    Тип берётся из `DOMAINS`, отдельной таблицы типов нет: множество
    строк даёт строку, множество целых — целое, интервал — дробное. Это
    не экономия, а то же требование, что к правилам: значение проверяется
    против той же области, по которой проверяется достижимость. Иначе
    появятся два списка допустимого, и они разойдутся.
    """
    if key not in CONDITION_KEYS:
        raise KeyError(f"{key} не является условием применения; "
                       f"допустимы: {sorted(CONDITION_KEYS)}")
    if key == "pax":
        raise ValueError("pax для тарифных условий вычисляется по загрузке рейса")
    if key in LOCAL_TIMES:
        text = str(raw).strip()
        clock = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])", text)
        if clock:
            return 60 * int(clock[1]) + int(clock[2])
        try:
            minute = float(text)
        except ValueError:
            minute = -1
        if 0 <= minute <= 1439 and minute.is_integer():
            return int(minute)
        raise ValueError(f"{LOCAL_TIMES[key]}: ожидается ЧЧ:ММ или целая минута от 0 до 1439")
    dom = DOMAINS.get(key)
    if dom == "icao":                                # открытая область
        v = str(raw).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{4}", v):
            raise ValueError(f"{key}={raw!r} не похоже на код ИКАО")
        return v
    if isinstance(dom, tuple):                       # непрерывная величина
        v = float(raw)
        if not dom[0] <= v <= dom[1]:
            raise ValueError(f"{key}={v} вне области {list(dom)}")
        if key in ITEM_COUNTS and not v.is_integer():
            raise ValueError(f"{key}={v}: ожидается целое количество")
        return v
    sample = next(iter(dom))
    kinds = {type(x) for x in dom}
    if isinstance(sample, bool):
        word = str(raw).strip().lower()
        if word not in {"1", "true", "да", "yes", "0", "false", "нет", "no"}:
            raise ValueError(f"{key}={raw!r}: ожидается true/false")
        v = word in {"1", "true", "да", "yes"}
    elif kinds == {int}:
        v = int(raw)
    elif kinds == {int, str}:                        # смешанная область: 1–16 или A–F
        t = str(raw).strip().upper()
        v = int(t) if t.isdigit() else t
    else:
        v = str(raw).strip()
    if v not in dom:
        raise ValueError(f"{key}={raw!r} вне области "
                         f"{sorted(dom, key=str) if len(dom) < 20 else '...'}")
    return v


def parse_context_sets(pairs) -> dict[str, dict]:
    """`charge_context.EDDF.noise_cat=3` → `{"EDDF": {"noise_cat": 3}}`.

    Аэропорт в ключе обязателен, а не подразумевается на весь расчёт.
    `noise_cat`, `stand_group` и `ac_class` — порядковые номера ВНУТРИ
    аэропорта: тройка означает у Франкфурта категорию 3, у Дублина QC 0,5,
    у Гатвика Chapter 14. Одно значение на оба конца маршрута неверно с
    того момента, как концов стало два.

    Строки сюда пускаются, а в слой переопределения фактов — нет.
    Основание: это не переопределение факта, а ВХОД расчёта, такой же как
    загрузка или месяц. Ставка в хранилище лежит и проверяется гейтом,
    поэтому там число обязательно; категории шума в хранилище нет вовсе,
    и требовать от неё числовой формы не за чем. Числовая проверка
    `parse_set` остаётся нетронутой — расходятся не типы значений, а
    пространства имён.
    """
    out: dict[str, dict] = {}
    for item in (pairs.items() if isinstance(pairs, dict) else
                 (p.split("=", 1) for p in (pairs or []))):
        key, raw = item
        parts = str(key).split(".")
        if len(parts) != 3 or parts[0] != CONTEXT_PREFIX:
            raise ValueError(
                f"{key}: ожидается {CONTEXT_PREFIX}.<ИКАО>.<условие>, "
                f"например {CONTEXT_PREFIX}.EDDF.noise_cat=3")
        _, icao, cond = parts
        out.setdefault(icao.upper(), {})[cond] = parse_context_value(cond, raw)
    return out


@dataclass
class Rule:
    code: str                        # статья: landing, passenger, noise, ...
    base: str                        # одна из BASES
    rate: float
    currency: str = "EUR"
    events: str = "movement"         # movement | landing | turnaround
    when: dict = field(default_factory=dict)
    minimum: float | None = None
    pct_of: str | None = None        # доля от другой статьи; "*" — от суммы
    round_mtow: str | None = None
    exponent: float = 0.5           # для per_service_unit: 0.5 en-route, 0.70 терминальный
    threshold: float = 0.0          # per_mass: тонны; per_hour_above: часы
    source_note: str = ""
    # Достоверность ПРОЧТЕНИЯ — ось, независимая от происхождения
    # (решение 73). Ярус 3 с параметрикой — `estimated` по происхождению и
    # точный по прочтению: мы знаем ровно, что посчитали сами. Доха
    # наоборот: происхождение безупречное, документ настоящий, а прочтение
    # под вопросом, потому что редакция 2015 года. Одна ось не выражает
    # обоих утверждений, и слияние сделало бы «посчитано по параметрике»
    # неотличимым от «списано из негодного документа».
    #
    # Все четыре читаются в `from_fact` из КОЛОНОК и в `value_text` не
    # сериализуются: колонки уже есть, дублирование дало бы два источника
    # правды.
    key: str | None = field(default=None, compare=False)
    certainty: str | None = field(default=None, compare=False)
    error_cost: float | None = field(default=None, compare=False)
    confirm_by: str | None = field(default=None, compare=False)
    # Узел карты данных. Заполняется в `load_rules` из провенанса факта, а
    # не приезжает из файла разбора: файл описывает правило, а карта — то,
    # откуда правило взялось, и второе меняется без первого.
    node: str | None = field(default=None, compare=False)
    # Только у `per_mass`: паспортная масса (mtow/mlw), единица опубликованной
    # ставки и явное округление. У старых правил все три поля отсутствуют.
    mass_basis: str | None = None
    rate_unit: str | None = None
    round_mass: str | None = None
    mass_bands: list[list[float]] | None = None  # [порог в единицах ставки, доля]
    round_amount: str | None = None            # денежная сумма за одно событие
    quantity_key: str | None = None
    quantity_unit: float | None = None
    round_quantity: str | None = None
    quantity_fallback: str | None = None
    resolves_unpriced: str | None = None  # подтверждённая замена конкретного пробела
    parking_caps: list[float] | None = None  # максимум первых и следующих 24 часов
    pct_of_codes: list[str] | None = None   # доля от явно перечисленных начисленных статей
    replaces_rule: str | list[str] | None = None  # прежние ключи той же области начисления
    position_bands: list[list[float]] | None = None
    overnight_policy: str | None = None
    noise_time_rate: str | None = None
    requires_parking_duration: bool | None = None  # не использовать нулевую длительность по умолчанию

    def replacement_keys(self) -> tuple[str, ...]:
        if isinstance(self.replaces_rule, str):
            return (self.replaces_rule,)
        return tuple(self.replaces_rule or ())

    def matches(self, ctx: dict) -> bool:
        for k, want in self.when.items():
            got = ctx.get(k)
            if isinstance(want, (list, tuple)) and len(want) == 2 \
                    and all(isinstance(x, (int, float)) for x in want):
                if got is None or not (want[0] < got <= want[1]):
                    return False
            elif isinstance(want, dict) and set(want) == {"not"}:
                # Отрицание: {"not": [...]} — значение НЕ из списка. Нужно
                # там, где тариф делит «на Москву» и «на всё остальное»:
                # перечислить «всё остальное» нельзя, а два правила без
                # отрицания сработали бы оба.
                if got is None or got in want["not"]:
                    return False
            elif isinstance(want, (set, frozenset, list, tuple)):
                # Список строк — принадлежность. `self_check` читал его так
                # с самого начала, а здесь список сравнивался со значением
                # целиком и не совпадал никогда: правило с
                # {"flight": ["EEA", "INTL"]} проходило достижимость и не
                # срабатывало. Второе прочтение того же поля разошлось с
                # первым молча (решение 102).
                if got not in want:
                    return False
            elif got != want:
                return False
        return True

    def unknown_keys(self, ctx: dict) -> list[str]:
        """Условия, значение которых неизвестно.

        Отличать от несовпадения обязательно. «Правило не подошло, потому
        что борт другой категории» и «правило не подошло, потому что
        категория борта неизвестна» выглядят в сумме одинаково, а значат
        разное: первое верно, второе — потерянная статья.
        """
        unknown = sorted(k for k in self.when if ctx.get(k) is None)
        if not unknown:
            return []
        # Известное несовпадение исключает правило целиком. Например,
        # грузовому перевозчику не нужен terminal_apron пассажирской
        # строки; иначе начисленная посадка ошибочно выглядит неполной.
        known = {k: v for k, v in self.when.items() if k not in unknown}
        return unknown if replace(self, when=known).matches(ctx) else []

    def to_json(self) -> str:
        d = asdict(self)
        d.pop("rate")                 # ставка живёт в числовом поле факта
        d.pop("node")                 # узел — свойство факта, не правила
        # Старые правила сохраняют прежнее представление.
        for f in ("mass_basis", "rate_unit", "round_mass", "mass_bands", "round_amount", "quantity_key",
                  "quantity_unit", "round_quantity", "quantity_fallback", "resolves_unpriced",
                  "parking_caps", "pct_of_codes", "replaces_rule", "position_bands", "overnight_policy",
                  "noise_time_rate", "requires_parking_duration"):
            if d.get(f) is None:
                d.pop(f, None)
        for f in ("key", "certainty", "error_cost", "confirm_by"):
            d.pop(f)                  # колонки факта, не описание правила
        return json.dumps(d, ensure_ascii=False)

    @classmethod
    def from_fact(cls, row) -> "Rule":
        d = json.loads(row["value_text"])
        d["rate"] = row["value"]
        r = cls(**d)
        r.certainty = _row_field(row, "certainty")
        r.confirm_by = _row_field(row, "confirm_by")
        cost = _row_field(row, "error_cost")
        r.error_cost = float(cost) if cost is not None else None
        return r


def _row_field(row, *names):
    """Поле строки хранилища по имени.

    `store.current` возвращает то `dict`, то `sqlite3.Row`; у второго нет
    `.get`, отсюда обёртка.

    Раньше здесь стояла цепочка из четырёх имён — колонки узла в схеме
    ещё не было, и я не знал, как её назовут. Ветка B завела `node`,
    причина цепочки исчерпана, имя прибито. Цепочка была безопасна ровно
    пока не подходило ни одно имя: при переименовании подошло бы
    следующее, и подмена прошла бы бесшумно.
    """
    for n in names:
        try:
            v = row[n]
        except (KeyError, IndexError, TypeError):
            continue
        if v:
            return v
    return None


def _state_covers(store, state: str, icao: str, as_of) -> bool:
    """Действует ли общегосударственная статья на этом аэродроме.

    Область задана ВЫЧИТАНИЕМ: включено государство целиком, исключения
    перечислены поимённо и датированы — Фриули с 2024, Абруццо на
    2025-2027, Сицилия с 2026 кроме четырёх аэродромов. Поэтому проверять
    надо на дату расчёта, а не на дату разбора.

    Факт `_scope` лежит с пустым `value_text` (правилом он не становится),
    а сама область — в `note` строкой JSON.
    """
    row = store.get("airport_charge", f"{state}/_scope", as_of)
    if row is None:
        return False
    try:
        scope = json.loads(row["note"] or "{}")
    except ValueError:
        return False
    at = str(as_of)
    for ex in scope.get("exclude") or []:
        if icao not in (ex.get("icao") or []):
            continue
        since, until = ex.get("since"), ex.get("until")
        if (since is None or since <= at) and (until is None or at < until):
            return False        # исключён на эту дату
    return True


def load_rules(store, icao: str, as_of, report: dict | None = None) -> list[Rule]:
    """Строки тарифа аэропорта из хранилища, действующие на дату.

    `report` — необязательный словарь, куда складывается всё, что не
    доехало до правил. Раньше здесь стоял голый `except: continue`, и
    факт, из которого не удалось собрать правило, исчезал бесшумно: сумма
    получалась меньше, а причина не существовала нигде. Тот же класс, что
    мёртвый валидатор, только на входе.
    """
    by_key: dict[str, Rule] = {}
    broken: list[str] = []
    empty: list[str] = []
    unpriced: list[dict] = []
    not_applicable: list[str] = []
    # Префиксы, которые относятся к этому аэропорту. Кроме собственного
    # тарифа это ОБЩЕГОСУДАРСТВЕННАЯ статья: муниципальная надбавка
    # Италии установлена законом, ключуется государством и действует на
    # аэропортах, перечисленных областью действия.
    #
    # Область раскрывается ЗДЕСЬ, на расчёте, а не при разборе: список
    # аэродромов государства меняется, исключения датированы, и
    # раскрытие на разборе зафиксировало бы состав на дату разбора вместо
    # даты рейса. Без этого шага надбавка не начислялась вовсе — эталонный
    # набор называл это каждым прогоном, а причина была не в данных.
    prefixes = [f"{icao}/"]
    state = icao[:2].upper()
    if _state_covers(store, state, icao, as_of):
        prefixes += [f"{state}/", f"{state}:{icao}/"]
    try:
        rows = store.current("airport_charge", as_of, prefixes=prefixes)
    except TypeError:                     # хранилище-заглушка в тестах без префиксов
        rows = store.current("airport_charge", as_of)
    for key, row in rows.items():
        if not any(key.startswith(p) for p in prefixes):
            continue
        if "/_unpriced/" in key:
            try:
                unpriced.append({**json.loads(row["note"]), "_fact_key": key})
            except (TypeError, ValueError) as e:
                broken.append(f"{key}: {type(e).__name__}: {e}")
            continue
        if "/_na/" in key:
            not_applicable.append(key.rsplit("/", 1)[-1])
        if "/_cat/" in key:
            # Раздел категорий типов — не строка тарифа: его читает
            # categories.py, а здесь он собрался бы в сломанное правило.
            continue
        if not row["value_text"]:
            # Факт с пустым описанием — не мусор: так лежат области
            # действия и датированные исключения (`LI/_scope`). Правилом
            # он не становится, но и потерей не является.
            empty.append(key)
            continue
        try:
            r = Rule.from_fact(row)
        except Exception as e:                     # noqa: BLE001
            broken.append(f"{key}: {type(e).__name__}: {e}")
            continue
        # Узел карты берётся у ФАКТА, а не ставится литералом в месте
        # вызова. Разница проявится в день, когда общегосударственные
        # статьи переедут на AIP GEN 4.1: провенанс факта сменится, и узел
        # сменится вместе с ним, без правки кода и без таблицы
        # соответствий. Литерал пережил бы перенос и продолжил показывать
        # старый источник — то самое расхождение, которое сверка обязана
        # ловить, а не воспроизводить.
        r.node = _row_field(row, "node")
        by_key[key] = r

    replacements: dict[str, list[str]] = {}
    invalid: set[str] = set()
    for key, rule in by_key.items():
        targets = rule.replacement_keys()
        for target in targets:
            old = by_key.get(target)
            same_scope = old is not None and (rule.code, rule.events, rule.currency, rule.when) == (
                old.code, old.events, old.currency, old.when)
            if (not same_scope or key == target or old.replaces_rule
                    or _row_field(rows[key], "source_id") != _row_field(rows[target], "source_id")):
                broken.append(f"{key}: область начисления не совпадает с заменяемым {target}")
                invalid.add(key)
                break
        if key not in invalid:
            for target in targets:
                replacements.setdefault(target, []).append(key)
    for target, keys in replacements.items():
        if len(keys) > 1:
            broken.append(f"{target}: несколько взаимоисключающих замен — {', '.join(keys)}")
            invalid.update(keys)
    replaced = {target for target, keys in replacements.items() if keys[0] not in invalid}
    out = [rule for key, rule in by_key.items() if key not in replaced and key not in invalid]
    if icao == "EDDB":
        documented = {rule.code for rule in out}
        not_applicable = [code for code in not_applicable if code not in documented]

    # Finavia §7.3.1 applies the existing positive charge to equipped
    # stands only. The accepted zero-rate counterpart activates the scope.
    if icao == "EFHK" and any(
        r.code == "electricity_infra" and r.when == {"stand_power_fitted": False} and r.rate == 0
        for r in out
    ):
        for r in out:
            if r.code == "electricity_infra" and not r.when:
                r.when = {"stand_power_fitted": True}

    # Одинаковые правила из разных фактов. Появляются, когда одна и та же
    # строка тарифа заведена дважды под разными ключами — например, после
    # смены схемы ключа, когда старые записи остались с открытым
    # интервалом. `evaluate` сложит обе и удвоит статью, не сказав ни
    # слова: на LOWW это дало 11 296,42 вместо 5 648,21.
    #
    # Чинить это должно закрытие интервалов при записи, а здесь только
    # обнаружение. Но обнаружение обязано быть: удвоение суммы — не тот
    # отказ, который можно оставить на добросовестность другого слоя.
    seen: dict = {}
    twins: list[str] = []
    for r in out:
        sig = (r.code, r.base, r.rate, r.events, r.currency,
               repr(sorted((r.when or {}).items())), r.minimum, r.threshold,
               r.mass_basis, r.rate_unit, r.round_mass, repr(r.mass_bands), r.round_amount,
               r.quantity_key, r.quantity_unit, r.round_quantity, tuple(r.pct_of_codes or ()),
               tuple(r.parking_caps or ()), repr(r.position_bands), r.overnight_policy, r.noise_time_rate)
        if sig in seen:
            twins.append(f"{r.code} ({BASE_RU.get(r.base, r.base)}, "
                         f"ставка {r.rate})")
        seen[sig] = True
    if report is not None:
        report.update(broken=broken, empty_text=empty, duplicates=twins,
                      unpriced=unpriced, not_applicable=sorted(set(not_applicable)))
    return out


def rule_nodes(rules: list[Rule]) -> dict[str, str | None]:
    """Узел карты для каждого кода статьи.

    `evaluate` складывает правила по коду, поэтому в трассировку идёт одно
    число на код — и узел нужен один. Если правила одного кода приехали из
    разных источников, узел неопределён: возвращается `None`, и шаг
    честно попадёт в отчёт сверки как несверенный. Подставлять сюда
    любой из двух значило бы выбрать наугад и промолчать об этом.
    """
    seen: dict[str, set] = {}
    for r in rules:
        seen.setdefault(r.code, set()).add(r.node)
    return {code: (nodes.pop() if len(nodes) == 1 else None)
            for code, nodes in seen.items()}


@dataclass
class Caveat:
    """Оговорка прочтения: что принято на веру и чего это стоит.

    `error_cost` НЕ делится на сумму рейса и не складывается с ней. Она
    измерена на эталонном обороте, а стоит рядом со сборами конкретного
    рейса: отношение «3 905 из 10 713» прочлось бы как «36% расчёта под
    вопросом», а этой доли никто не мерил. Отсюда `basis` — единица, с
    которой величину нельзя перепутать (решение 83).
    """

    certainty: str
    error_cost: float | None
    currency: str
    confirm_by: str | None
    codes: list
    rules: int
    basis: str = "на эталонном обороте"


def charge_caveats(rules: list[Rule], ctx: dict) -> list[Caveat]:
    """Оговорки по СРАБОТАВШИМ правилам, схлопнутые по причине.

    Два свойства обязательны, и оба выведены замером, а не рассуждением.

    **Только сработавшие.** Без фильтра по `matches` тариф Дохи вылезает
    на маршруте Франкфурт-Барселона. Проверка, шумящая пропорционально
    объёму хранилища, выключается — и умирает так же надёжно, как
    молчащая.

    **Схлопывание по причине, а не по факту.** У Дохи пометка стоит на
    ДОКУМЕНТЕ и приезжает на одиннадцати строках с одной и той же ценой.
    Сложение по фактам дало бы 38 665 EUR вместо 3 515, то есть
    одиннадцатикратно завышенную тревогу об одной оговорке. Цена берётся
    один раз на причину.
    """
    groups: dict[tuple, dict] = {}
    for r in rules:
        if not r.certainty or r.certainty == "exact":
            continue
        if not r.matches(ctx) or (r.base == "per_mass" and not _mass_available(ctx, r)):
            continue
        k = (r.certainty, r.error_cost, r.currency, r.confirm_by)
        g = groups.setdefault(k, {"codes": set(), "rules": 0})
        g["codes"].add(r.code)
        g["rules"] += 1
    return [Caveat(certainty=c, error_cost=cost, currency=cur, confirm_by=by,
                   codes=sorted(g["codes"]), rules=g["rules"])
            for (c, cost, cur, by), g in sorted(groups.items(), key=str)]


def evaluate(rules: list[Rule], ctx: dict, fx=None,
             report: dict | None = None,
             expected_codes=None, unpriced=None, *,
             unknown_estimate_inputs=(), not_applicable=()) -> dict[str, float]:
    """Сумма по каждой статье, в евро.

    fx(currency, ...) -> курс к евро; нужен, потому что тарифы вне зоны
    евро публикуются в национальной валюте. Без него правило в чужой
    валюте пропускается, а не пересчитывается по выдуманному курсу.
    """
    ctx = {**EVENT_COUNTS, "cargo_kg": 0.0, "park_h": 0.0, **dict.fromkeys(LOCAL_TIMES), **ctx}
    check_context(ctx)
    out: dict[str, float] = {}
    mins: dict[str, float] = {}
    skipped: list[str] = []
    missing_basis: dict[str, set[str]] = {}
    pax_from_load: set[str] = set()
    calculated: set[str] = set()
    resolved: set[tuple[str, str]] = set()

    def to_eur(v, cur):
        if cur == "EUR":
            return v
        rate = fx(cur) if fx else None
        if not rate:
            skipped.append(cur)
            return None
        return v / rate

    # Нет события — нет и требования указать количество для этого
    # события (например, PFC при одном прибытии без вылета).
    candidates = [r for r in rules
                  if (r.base != "per_quantity" and not r.noise_time_rate
                      and not r.when.keys() & LOCAL_MOVEMENT_TIMES.keys())
                  or ctx[EVENT_COUNT_KEY[r.events]] != 0]
    candidates = [r for r in candidates if not LOCAL_MOVEMENT_TIMES.keys() <= r.when.keys()
                  or (ctx["landings"] and ctx["departures"])]
    active = []

    # Правила, не сработавшие из-за неизвестного значения условия. Молча
    # их терять нельзя: статья исчезает из суммы, а сумма выглядит целой.
    unknown: dict[str, set] = {}
    for r in candidates:
        if r.matches(ctx):
            active.append(r)
            continue
        for k in r.unknown_keys(ctx):
            unknown.setdefault(k, set()).add(r.code)

    for r in active:
        if r.pct_of is not None or r.pct_of_codes is not None:
            continue
        if r.base in TIME_BASES and ctx["park_h"] is None:
            unknown.setdefault("park_h", set()).add(r.code)
            continue
        if (r.base == "per_positioning" or r.overnight_policy == "half_after_21") \
                and ctx.get("parking_start_local_minute") is None:
            unknown.setdefault("parking_start_local_minute", set()).add(r.code)
            continue
        n = ctx[EVENT_COUNT_KEY[r.events]]
        c = {**ctx, "n": n}
        if r.noise_time_rate:
            units = _noise_units(r, ctx, unknown)
            if units is None:
                continue
            c["n"] = units
        estimated_quantity = False
        if r.base == "per_quantity":
            value = ctx.get(r.quantity_key)
            if value is None and r.quantity_fallback == "pax":
                value = ctx.get("pax")
                estimated_quantity = value is not None
            if value is None:
                unknown.setdefault(r.quantity_key, set()).add(r.code)
                continue
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ValueError(f"{r.code}: некорректное количество {r.quantity_key}={value!r}")
            c[r.quantity_key] = value
        if r.base == "per_mass" and not _mass_available(ctx, r):
            # Отсутствие MLW не означает MLW=0 или MLW=MTOW. Эта статья
            # должна попасть в явный отчёт о неполном начислении.
            field = MASS_BASIS.get(r.mass_basis)
            if field is None:
                raise ValueError(f"{r.code}: неизвестная масса {r.mass_basis!r}")
            missing_basis.setdefault(field, set()).add(r.code)
            continue
        if r.round_mtow:
            c["mtow_t"] = ROUND[r.round_mtow](c["mtow_t"])
        if r.round_amount == "nearest_unit":
            # Округление расчёта за движение в валюте публикации, до FX.
            native = r.rate * BASES[r.base]({**c, "n": 1}, r)
            amount = to_eur(math.floor(native + 0.5 + 1e-10), r.currency)
            quantity = n
        else:
            amount = to_eur(r.rate, r.currency)
            quantity = BASES[r.base](c, r) if amount is not None else 0
        if amount is not None:
            out[r.code] = out.get(r.code, 0.0) + amount * quantity
            calculated.add(r.code)
            if r.resolves_unpriced and n:
                resolved.add((r.code, r.resolves_unpriced))
            if estimated_quantity:
                pax_from_load.add(r.code)
        # Минимум — пол над статьёй, а не отдельный сбор, и применяется на
        # ЛЮБОЙ базе. Раньше поле читалось только при `per_movement`, а на
        # прочих игнорировалось молча: в первых разборах Пальмы и Дублина
        # минимумы стояли на `per_tonne_mtow` и не работали.
        #
        # Пол обязан жить под кодом основной статьи. Отдельным кодом он
        # превращается из пола в добавку — на Гатвике это давало +454 EUR
        # на пустом месте.
        if r.minimum is not None:
            m = to_eur(r.minimum, r.currency)
            if m is not None:
                mins[r.code] = max(mins.get(r.code, 0.0), m * n)

    for code, m in mins.items():
        out[code] = max(out.get(code, 0.0), m)

    for r in active:                                # доли от других статей
        if r.pct_of is None:
            continue
        src = sum(out.values()) if r.pct_of == "*" else out.get(r.pct_of, 0.0)
        times = 1.0
        if r.base in TIME_BASES:
            n = ctx[EVENT_COUNT_KEY[r.events]]
            times = BASES[r.base]({**ctx, "n": n}, r)
        out[r.code] = out.get(r.code, 0.0) + r.rate * src * times
        if (r.pct_of == "*" and calculated) or r.pct_of in calculated:
            calculated.add(r.code)
            if r.resolves_unpriced and ctx[EVENT_COUNT_KEY[r.events]]:
                resolved.add((r.code, r.resolves_unpriced))

    # Надбавка берётся с начисленных статей, в том числе с уже
    # рассчитанных процентных сборов. Порядок ключей хранилища не влияет.
    subtotals = [r for r in active if r.pct_of_codes is not None]
    for r in subtotals:
        if calculated.intersection(r.pct_of_codes):
            subtotal = sum(out.get(code, 0.0) for code in r.pct_of_codes)
            out[r.code] = out.get(r.code, 0.0) + r.rate * subtotal
            calculated.add(r.code)

    unresolved = []
    estimate_ctx = {**ctx, **dict.fromkeys(unknown_estimate_inputs)}
    covered = calculated | set(not_applicable)
    for entry in unpriced or []:
        code = entry["code"]
        for_estimate = entry.get("estimate", False)
        if (code, entry.get("_fact_key")) in resolved or (for_estimate and code in covered):
            continue
        scope = Rule(code=code, base="per_turnaround", rate=0, when=entry.get("when") or {})
        inputs = estimate_ctx if for_estimate else ctx
        missing = scope.unknown_keys(inputs)
        if not scope.matches(inputs) and not missing:
            continue
        unresolved.append({k: v for k, v in entry.items() if k != "_fact_key"})
        if not for_estimate:
            for key in missing:
                unknown.setdefault(key, set()).add(code)

    if skipped:
        out["_нет курса"] = 0.0
    for k, codes in sorted(unknown.items()):
        if k not in LOCAL_MOVEMENT_TIMES:
            out[f"_нет значения {k}: пропущены {', '.join(sorted(codes))}"] = 0.0
    missing_times = [label for key, label in LOCAL_MOVEMENT_TIMES.items() if key in unknown]
    if missing_times:
        out[f"_для ночной надбавки нужно {' и '.join(missing_times)}"] = 0.0
    for k, codes in sorted(missing_basis.items()):
        out[f"_нет паспортной {k} для сборов: пропущены {', '.join(sorted(codes))}"] = 0.0
    for entry in unresolved:
        if not entry.get("estimate"):
            out[f"_не рассчитано {entry['code']}: {entry['reason']}"] = 0.0

    # Счёт пропущенного, а не строка о нём. В предупреждениях рейса эта
    # информация растворяется среди восьми других, а вопрос «насколько
    # неполон ответ» требует числа.
    #
    # Долю СУММЫ посчитать нельзя по построению: величина пропущенной
    # статьи неизвестна, иначе она не была бы пропущена. Считается доля
    # статей, и это единственное, что здесь можно утверждать честно.
    if report is not None:
        report.pop("takeoff_base", None)
        if "landing" in calculated and any(
                r.code == "landing" and r.events == "takeoff" and r.mass_bands is not None for r in active):
            report["takeoff_base"] = True
        priced = {c for c, v in out.items()
                  if not c.startswith("_") and abs(v) > 1e-9}
        touched = {c for codes in (*unknown.values(), *missing_basis.values()) for c in codes}
        touched.update(e["code"] for e in unresolved)
        touched.update(r.code for r in subtotals if touched.intersection(r.pct_of_codes))
        by_origin: dict[str, list] = {}
        for k in sorted(unknown):
            by_origin.setdefault(KEY_ORIGIN[k], []).append(k)
        if missing_basis:
            by_origin.setdefault("data", []).extend(sorted(missing_basis))
        report.update(
            total_codes=len({r.code for r in rules} | {e["code"] for e in unresolved}),
            unpriced=unresolved,
            priced_codes=sorted(priced),
            calculated_codes=sorted(calculated),
            lost_codes=sorted(touched - calculated),
            partial_codes=sorted(touched & calculated),
            pax_from_load={"pax": ctx["pax"], "codes": sorted(pax_from_load)} if pax_from_load else None,
            # Решение 78: пропуск справочного значения и пропуск ввода —
            # разные утверждения, и адресованы разным людям. Объединения
            # трёх списков здесь нет намеренно: имя `unknown_keys` не
            # говорило бы, что внутри, и первый, кто возьмёт поле по
            # названию, получил бы не то, что думает. Складывается на
            # месте — вычисленное объединение разойтись не может.
            missing_by_code={code: sorted(k for group in (unknown, missing_basis)
                                          for k, codes in group.items() if code in codes)
                             for code in sorted(touched)},
            missing_data=by_origin.get("data", []),
            missing_input=by_origin.get("input", []),
            missing_derived=by_origin.get("derived", []),
            # Валюты СРАБОТАВШИХ правил. Не всех: валюта в неприменившемся
            # правиле не задействована, и объявлять её покрытой значило бы
            # то же, что показывать оговорку по несработавшему правилу.
            currencies=sorted({r.currency for r in active}),
        )
        # Статья, которой в документе НЕТ ЦЕЛИКОМ.
        #
        # Своими силами это не обнаруживается: знаменатель `total_codes`
        # считается по кодам, встреченным в правилах, и уменьшается
        # вместе с числителем. Документ без пассажирского сбора отчитается
        # «начислено всё» — та же слепота, что у `coverage_check`, только
        # на стороне рейса. У Дохи разбор показал бы полное начисление.
        #
        # Видит это только корпус (решение 88): статья, присутствующая
        # почти у всех и отсутствующая у одного. Вердикт приезжает
        # снаружи, здесь он лишь доносится до разбора — иначе находка на
        # 3 195 EUR останется в отчёте проверки и не дойдёт до того, кто
        # смотрит на сумму рейса.
        if expected_codes is not None:
            report["absent_codes"] = sorted(set(expected_codes)
                                            - {r.code for r in rules})
    return {k: v for k, v in out.items() if abs(v) > 1e-9 or k.startswith("_")}


# Область допустимых значений каждого условия. Достижимость проверяется
# по областям, а не перебором придуманных контекстов: условия независимы,
# поэтому правило достижимо тогда и только тогда, когда каждое его условие
# выполнимо по отдельности. Перебор образцов я пробовал дважды и дважды
# объявлял живые правила мёртвыми, потому что образцы подбирались руками.
DOMAINS = {
    "flight":           {"EEA", "INTL", "domestic"},
    "pax_type":         {"local", "transfer", "transit"},
    # Направление — порядковая шкала, а не ярлык. Документы режут её в
    # разных местах: ANA по Шенгену, ANAC по ЕС, Aena по ЕЭП. Одно
    # значение на каждое деление не годится — Ирландия одновременно ЕС,
    # не Шенген и ЕЭП. Ступени упорядочены по дороговизне, и каждый
    # документ ставит границу там, где ему надо.
    #
    # Врёт на странах, входящих в один клуб против порядка шкалы:
    # Швейцария в Шенгене, но не в ЕЭП. Расхождение в пределах одной
    # ступени пассажирского сбора, принято сознательно.
    "dest":             {"schengen", "eu_non_schengen",
                         "europe_non_eu", "intercontinental"},
    "stand":            {"apron", "pier"},
    "operator":         {"national", "foreign"},
    "carrier_type":     {"passenger", "cargo"},
    "landing_permit":   {"permitted", "non_permitted"},
    "terminal_apron":   {True, False},
    "revenue_landing":  {True, False},
    "terminal":         set("ABCDEFGHJKLMNPRSTUVWXYZ") | set("123456789"),
    # Открытая область: любой код ИКАО. Строка-метка, а не множество —
    # проверка достижимости сверяет форму значения, не принадлежность.
    "other":            "icao",
    "seats":            (0.0, 1000.0),
    "night":            {True, False},
    "cargo":            {True, False},
    "park_h_over_free": {True, False},
    "return_technical": {True, False},
    # Категория шума — местная: у Франкфурта 1–16, у Нариты A–F по индексу
    # к главе 3 Приложения 16. Одна область на оба вида, потому что
    # значение принадлежит аэропорту, а не типу (решение 68).
    "noise_cat":        set(range(1, 17)) | set("ABCDEFGH"),
    "noise_cat_dep":    set(range(1, 17)) | set("ABCDEFGH"),
    "stand_group":      set(range(1, 10)),
    "ac_group":         set(range(1, 7)),
    "ac_class":         set(range(0, 7)),
    # непрерывные: интервал правила должен пересекаться с областью
    "mtow_t":           (0.4, 650.0),
    "pax":              (0.0, 1000.0),
    "pax_per_mtow":     (0.0, 5.0),
    "park_h":           (0.0, 240.0),
    # Месяц интервальный намеренно, хотя значений всего двенадцать: так
    # `coverage_check` его не трогает и не порождает шум на каждом
    # сезонном тарифе. Полноту года проверяет `season_check`.
    "month":            (0, 12),
}
DOMAINS.update(SERVICE_INPUT_DOMAINS)


def coverage_check(rules: list[Rule], scales: dict | None = None) -> list[str]:
    """Неполнота: статья различает значения условия, но покрыты не все.

    Отдельная проверка от достижимости. Достижимость ловит правило,
    которое НИКОГДА не сработает; полнота — набор правил, который
    сработает только для части флота. Второе опаснее: расчёт для A320
    выглядит верным, а для A388 молча теряет статью.

    `scales` — сколько ступеней у этого аэропорта на самом деле, из
    заголовка файла разбора: `{"noise_cat": 8, "ac_class": 6}`. Без него
    полнота мерилась размером словарной области, а она вмещает самую
    подробную шкалу из встреченных: у Дублина восемь ступеней QC, у
    Гатвика шесть категорий, а область `noise_cat` — шестнадцать
    значений, и проверка честно сообщала «заведено 8 из 16» о полных
    данных. При сотне аэропортов человек перестаёт читать такие
    предупреждения и пропускает настоящее.

    Не отказ, а предупреждение: неполнота бывает законной. У Вены нет
    ставки телетрапа для шестой группы ВС, потому что такие борта к
    телетрапу не ставят, и в документе прямо стоит «не применяется».
    Такие случаи человек подтверждает при сверке.
    """
    scales = scales or {}
    ENUMS = {k: v for k, v in DOMAINS.items() if isinstance(v, set)
             and k not in SERVICE_INPUT_DOMAINS
             and k not in ("night", "cargo", "park_h_over_free",
                           "return_technical", "terminal_apron", "revenue_landing")}
    used: dict[tuple, set] = {}
    for r in rules:
        for k, want in r.when.items():
            if k not in ENUMS or isinstance(want, (list, tuple, dict)):
                continue
            used.setdefault((r.code, k), set()).add(want)

    # Одно заведённое значение — не «различения нет», а самый частый вид
    # неполноты: строка вводится для того борта, на котором проверяли,
    # а остальные восемь групп остаются пустыми. Первая версия этой
    # проверки требовала минимум двух значений и ровно этот случай
    # пропускала.
    out = []
    for (code, key), covered in sorted(used.items()):
        declared = scales.get(key)
        if declared is not None:
            if len(covered) >= declared:
                continue
            out.append((declared - len(covered),
                        f"{code}: по условию {key} заведено {len(covered)} "
                        f"ступеней из {declared} объявленных в файле"))
            continue
        dom = ENUMS[key]
        # noise_cat — смешанная область (1–16 и A–H): числовая и буквенная
        # шкалы принадлежат разным аэропортам, и «непокрытые» считаются
        # только внутри той шкалы, которой пользуется файл.
        if key == "noise_cat":
            kinds = {type(v) for v in covered}
            dom = {v for v in dom if type(v) in kinds} if kinds else dom
        missing = sorted(dom - covered, key=str)
        if not missing:
            continue
        shown = missing if len(missing) < 9 else str(missing[:8]) + "..."
        out.append((len(missing),
                    f"{code}: по условию {key} заведено {len(covered)} значений "
                    f"из {len(dom)}, нет {shown}"
                    + ("" if key in scales else
                       " — если у аэропорта столько ступеней и нет, объяви "
                       "их число в заголовке файла")))
    return [msg for _, msg in sorted(out, key=lambda t: -t[0])]


MONTHS = frozenset(range(1, 13))


def _months_of(want) -> set[int]:
    """Месяцы, которые покрывает условие правила.

    Интервал читается как `(lo, hi]` — так же, как его читает `matches`.
    Апрель-октябрь записывается `[3, 10]`.
    """
    if isinstance(want, (list, tuple)) and len(want) == 2:
        return set(range(int(want[0]) + 1, int(want[1]) + 1)) & MONTHS
    if isinstance(want, (set, frozenset)):
        return {int(x) for x in want} & MONTHS
    return {int(want)} & MONTHS


def _rest_key(when: dict) -> tuple:
    """Условия правила без месяца — то, что делает строки сравнимыми."""
    return tuple(sorted((k, repr(list(v) if isinstance(v, (list, tuple, set,
                                                           frozenset)) else v))
                        for k, v in when.items() if k != "month"))


def season_check(rules: list[Rule]) -> list[str]:
    """Год покрыт не целиком: заведён высокий сезон, низкий потерян.

    Нужна отдельно, потому что область `month` намеренно интервальная и
    `coverage_check` её не трогает — иначе каждый сезонный тариф порождал
    бы шум про недостающие месяцы. Но без этой проверки ключ `month`
    закрывает задачу наполовину: незаведённый низкий сезон — самая частая
    неполнота после отсутствия самого ключа. На Дублине разница по посадке
    двукратная, на Палермо 24%.

    Сравниваются строки с ОДИНАКОВЫМИ прочими условиями. Группировать по
    одному коду нельзя: у статьи обычно несколько полос по массе, и полоса
    с одним лишь летним правилом спряталась бы за соседней, где заведены
    оба сезона.

    Зимний сезон через новый год интервалом `(lo, hi]` не выражается:
    ноябрь-март — это `[10, 12]` и `[0, 3]` двумя строками. Пропуск одной
    из них проверка и ловит.
    """
    seasonal: dict[tuple, set] = {}
    year_round: dict[tuple, set] = {}
    for r in rules:
        key = (r.code, _rest_key(r.when))
        if "month" in r.when:
            seasonal.setdefault(key, set()).update(_months_of(r.when["month"]))
        else:
            year_round.setdefault(key, set()).add(r.base)

    out = []
    for (code, rest), covered in sorted(seasonal.items()):
        where = (" при " + ", ".join(f"{k}={v}" for k, v in rest)) if rest else ""
        missing = sorted(MONTHS - covered)
        if missing:
            out.append(f"{code}{where}: заведено {len(covered)} месяцев из 12, "
                       f"нет {missing}")
        if (code, rest) in year_round:
            # Строка без условия на месяц срабатывает и в сезонные месяцы
            # тоже — то есть в них статья начисляется дважды. Молча это
            # выглядит как завышенная ставка высокого сезона.
            out.append(f"{code}{where}: рядом с сезонными строками есть "
                       f"всесезонная — в покрытые месяцы статья начислится "
                       f"дважды")
    return out


def _valid_mass_bands(bands) -> bool:
    if not isinstance(bands, (list, tuple)) or not bands:
        return False
    if not all(isinstance(band, (list, tuple)) and len(band) == 2 and
               all(isinstance(v, (int, float)) and not isinstance(v, bool) and
                   math.isfinite(v) and v >= 0 for v in band)
               for band in bands):
        return False
    starts = [start for start, _ in bands]
    return all(left < right for left, right in zip(starts, starts[1:]))


def self_check(rules: list[Rule]) -> list[str]:
    """Правила, не сработавшие ни в одном эталонном контексте.

    Пустой список — все строки достижимы. Непустой почти всегда означает
    опечатку в условии, а не экзотический тариф: настоящее условие обычно
    выполняется хотя бы для одного из четырёх типовых рейсов.
    """
    dead = []
    for r in rules:
        if r.base == "per_positioning":
            bands = r.position_bands
            well_formed = isinstance(bands, list) and bool(bands) and all(
                isinstance(band, list) and len(band) == 2 and type(band[0]) is int
                and 0 < band[0] <= 180 and band[0] % 10 == 0
                and type(band[1]) in (int, float) and math.isfinite(band[1]) and band[1] >= 0
                for band in bands)
            if (not well_formed or [band[0] for band in bands] != sorted({band[0] for band in bands})
                    or bands[-1][0] != 180 or not math.isfinite(r.rate) or r.rate <= 0
                    or r.overnight_policy not in {"half_after_21", "daily_after_22"}
                    or r.pct_of is not None or r.pct_of_codes is not None):
                dead.append(f"{r.code}: нужны положительная ставка за сутки и непрерывные полосы до 180 минут")
        elif r.position_bands is not None or (
            r.overnight_policy is not None
            and (r.base != "per_10min_position" or r.overnight_policy != "half_after_21")
        ):
            dead.append(f"{r.code}: режим стоянки не соответствует базе начисления")
        if r.noise_time_rate is not None and (
            r.noise_time_rate not in {"ber_2026", "ber_2027"} or r.base != "per_movement"
            or r.events not in {"landing", "takeoff", "movement"} or r.minimum is not None
            or r.pct_of is not None or r.pct_of_codes is not None
        ):
            dead.append(f"{r.code}: почасовая шкала шума требует ставку за движение")
        if r.base == "per_tonne_15min_parking":
            caps = r.parking_caps
            if (not isinstance(caps, list) or len(caps) != 2 or not all(
                    type(v) in (float, int) and math.isfinite(v) and v > 0 for v in caps)
                    or not math.isfinite(r.rate) or r.rate <= 0 or r.events != "turnaround"
                    or r.pct_of is not None or r.pct_of_codes is not None
                    or not {"parking_start_local_minute", "park_h"} <= r.when.keys()):
                dead.append(f"{r.code}: тариф стоянки требует время начала, длительность и два положительных потолка")
        elif r.parking_caps is not None:
            dead.append(f"{r.code}: parking_caps допустим только с per_tonne_15min_parking")
        if r.requires_parking_duration is not None and (
            r.requires_parking_duration is not True or r.code != "parking" or "park_h" not in r.when
        ):
            dead.append(f"{r.code}: requires_parking_duration требует тариф стоянки с условием park_h")
        if r.pct_of_codes is not None:
            codes = r.pct_of_codes
            if (r.pct_of is not None or r.base != "per_movement" or not isinstance(codes, list)
                    or not codes or any(not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]+", code)
                                        or code == r.code for code in codes)
                    or len(codes) != len(set(codes))):
                dead.append(f"{r.code}: pct_of_codes требует список отдельных статей без повторов")
        if r.base in {"per_mass", "per_quantity"} and (
                isinstance(r.threshold, bool) or not isinstance(r.threshold, (int, float))
                or not math.isfinite(r.threshold) or r.threshold < 0):
            dead.append(f"{r.code}: {r.base} требует неотрицательный конечный threshold")
        if r.base == "per_quantity":
            if r.quantity_key not in QUANTITY_KEYS:
                dead.append(f"{r.code}: per_quantity требует quantity_key из {sorted(QUANTITY_KEYS)}")
            if (isinstance(r.quantity_unit, bool) or not isinstance(r.quantity_unit, (int, float))
                    or not math.isfinite(r.quantity_unit) or r.quantity_unit <= 0):
                dead.append(f"{r.code}: per_quantity требует положительную quantity_unit")
            if r.round_quantity not in MASS_ROUND:
                dead.append(f"{r.code}: неизвестное округление round_quantity={r.round_quantity!r}")
            if r.pct_of is not None or r.round_mtow is not None:
                dead.append(f"{r.code}: per_quantity несовместимо с pct_of/round_mtow")
        elif any(getattr(r, f) is not None for f in ("quantity_key", "quantity_unit", "round_quantity")):
            dead.append(f"{r.code}: quantity_key/quantity_unit/round_quantity только для per_quantity")
        if r.quantity_fallback is not None and (
                r.quantity_fallback != "pax" or r.base != "per_quantity"
                or r.quantity_key != "pfc_pax" or r.events != "takeoff"):
            dead.append(f"{r.code}: quantity_fallback=pax требует per_quantity, pfc_pax и takeoff")
        if r.base == "per_gate_turn" and r.events != "movement":
            dead.append(f"{r.code}: per_gate_turn требует events=movement")
        if r.base == "per_mass":
            if r.mass_basis not in MASS_BASIS:
                dead.append(f"{r.code}: per_mass требует mass_basis=mtow|mlw")
            if r.rate_unit not in MASS_UNITS_T:
                dead.append(f"{r.code}: per_mass требует rate_unit из {sorted(MASS_UNITS_T)}")
            if r.round_mass not in MASS_ROUND:
                dead.append(f"{r.code}: неизвестное округление round_mass={r.round_mass!r}")
            if r.round_mtow is not None:
                dead.append(f"{r.code}: round_mtow несовместимо с per_mass; используйте round_mass")
            if r.pct_of is not None:
                dead.append(f"{r.code}: per_mass не используется с pct_of")
            if r.mass_bands is not None and (r.threshold != 0 or not _valid_mass_bands(r.mass_bands)):
                dead.append(f"{r.code}: mass_bands требует возрастающие неотрицательные пороги, "
                            f"неотрицательные доли и threshold=0")
        elif any(getattr(r, f) is not None for f in ("mass_basis", "rate_unit", "round_mass", "mass_bands")):
            dead.append(f"{r.code}: поля массовой шкалы допустимы только с per_mass")
        if r.round_amount is not None and (
                r.round_amount != "nearest_unit" or r.base != "per_mass" or r.minimum is not None or r.rate < 0):
            dead.append(f"{r.code}: round_amount=nearest_unit требует неотрицательную ставку per_mass без минимума")
        for k, want in r.when.items():
            dom = DOMAINS.get(k)
            if dom is None:
                dead.append(f"{r.code}: условие {k} вне словаря")
            elif isinstance(want, dict) and set(want) == {"not"}:
                continue                    # отрицание достижимо всегда
            elif dom == "icao":
                vals = want if isinstance(want, (list, tuple, set)) else [want]
                bad = [v for v in vals if not re.fullmatch(r"[A-Z0-9]{4}", str(v))]
                if bad:
                    dead.append(f"{r.code}: {k}={bad} не похоже на код ИКАО")
            elif isinstance(dom, tuple):
                lo, hi = want if isinstance(want, (list, tuple)) else (want, want)
                if hi <= dom[0] or lo >= dom[1]:
                    dead.append(f"{r.code}: интервал {k}={list(want)} не пересекается "
                                f"с областью {list(dom)}")
            elif isinstance(want, (set, frozenset, list, tuple)):
                if not (set(want) & dom):
                    dead.append(f"{r.code}: ни одно из {sorted(want)} не входит в "
                                f"область {k}")
            elif want not in dom:
                dead.append(f"{r.code}: {k}={want!r} вне области "
                            f"{sorted(dom) if len(dom) < 20 else '...'}")
    return dead
