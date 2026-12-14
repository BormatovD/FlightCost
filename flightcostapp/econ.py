"""Экономика маршрута.

Сознательно построено вокруг ТОЧКИ БЕЗУБЫТОЧНОСТИ, а не прибыли.
Затраты считаются детерминированно с точностью порядка ±10%. Спрос,
загрузка и yield — не считаются вообще, они задаются рукой. Модель,
которая выдаёт "маржа 8.4%", маскирует три догадки сорока параметрами.
Модель, которая выдаёт "выходит в ноль при LF 74% и среднем чеке 142 EUR",
говорит ровно то, что знает.

Каждый результат несёт с собой список источников, из которых он собран,
и их свежесть. Если хоть один пробил SLA — result.degraded = True.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from datetime import date
from pathlib import Path

from .airspace import billing_zones, crossing
from . import charge_coverage as coverage
from .charge_components import ESTIMATABLE_CODES, component_estimates
from .charges import (CODE_RU, evaluate, load_rules, rule_nodes, parse_context_sets,
                      charge_caveats)
from .navcharge import FORMULA_RU, charge as nav_charge
from .fleet import load as load_fleet
from . import categories as _cat
from . import fx as exchange
from .overrides import Resolver, split_context
from .fuel import (Airframe, BurnRef, ReserveSpec, airframe_from_openap, fit_burn,
                   required_runway_m, trip_fuel)
from .passenger_fees import (EXACT_TICKET_EVENTS, estimate_ticket_fees, legacy_ticket_code,
                             passenger_charge_is_ticket_only, ticket_charge_replacement)
from .store import Store

R_EARTH_NM = 3440.065
TCZ_PATH = Path(__file__).resolve().parents[1] / "config" / "tcz.yaml"


_TCZ_CACHE: dict = {}


def _tcz_map() -> dict:
    """Аэродром -> терминальная зона. Ярус 1: список ведётся вручную.

    Файл читается один раз и перечитывается, только когда изменился: до
    кэша его разбор стоил ~11 мс на КАЖДЫЙ расчёт рейса — в сети это сотни
    разборов одного и того же файла."""
    try:
        mt = TCZ_PATH.stat().st_mtime
    except OSError:
        return {}
    hit = _TCZ_CACHE.get("v")
    if hit and hit[0] == mt:
        return hit[1]
    try:
        import yaml
        with open(TCZ_PATH, encoding="utf-8") as fh:
            val = (yaml.safe_load(fh) or {}).get("tcz", {}) or {}
    except Exception:                                   # noqa: BLE001
        return {}
    _TCZ_CACHE["v"] = (mt, val)
    return val


# Оценка сборов аэропорта без тарифа — по региону (решение 234). Медианы
# контрольного оборота A320 по тарифам с документом; файл собирает
# research/charges-2026-10/bin/regional.py. Форма прежняя (9,5·MTOW +
# 11·пасс. за оборот аэропорта), уровень — множитель региона k.
REGIONAL_PATH = Path(__file__).resolve().parents[1] / "data" / "charges" / "_regional.yaml"
_REG_CACHE: dict[Path, tuple[int, dict]] = {}
APT_EST_MTOW, APT_EST_PAX = 9.5, 11.0


def _regional_charge_data(path: Path) -> dict | None:
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        return None
    hit = _REG_CACHE.get(path)
    if not hit or hit[0] != modified:
        import yaml
        with path.open(encoding="utf-8") as fh:
            hit = (modified, yaml.safe_load(fh) or {})
        _REG_CACHE[path] = hit
    return hit[1]


def regional_charge_k(icao: str) -> tuple[float, str, dict]:
    """(k, код региона, запись региона) для исходной оценки и отдельных статей."""
    doc = _regional_charge_data(REGIONAL_PATH)
    if doc is None:
        return 1.0, "none", {"name": "без региональной оценки", "n": 0}
    regs = doc.get("regions") or {}
    for two in (True, False):
        for code, r in regs.items():
            for p in r.get("prefixes") or []:
                if (len(p) == 2) == two and icao.upper().startswith(p):
                    return float(r["k"]), code, r
    w = doc.get("world") or {"k": 1.0, "name": "мир", "n": 0}
    return float(w["k"]), "world", w


def regional_no_tariff_k(icao: str, as_of: str | date) -> tuple[float, str, dict]:
    """Уточнённая оценка для аэропорта без действующих эксплуатационных ставок."""
    k, code, region = regional_charge_k(icao)
    calibrations = _regional_charge_data(REGIONAL_PATH.with_name("_regional_no_tariff.yaml")) or {}
    calibration = calibrations.get(code)
    if calibration is None or str(as_of) < str(calibration["valid_from"]):
        return k, code, region

    reference = calibration["reference"]
    base = APT_EST_MTOW * reference["mtow_t"] + APT_EST_PAX * reference["passengers"]
    k = calibration["median_eur"] / base
    return k, code, {"name": region["name"], **calibration, "k": k}


# Цена топлива «в крыло» по региону аэропорта вылета (решение 235): спот USGC ×
# множитель региона. Файл собирает research/fuel-2026-10/build_report.py.
FUEL_REGIONAL_PATH = Path(__file__).resolve().parents[1] / "data" / "fuel" / "_regional.yaml"
_FUEL_REG_CACHE: dict = {}


def fuel_region_k(icao: str, as_of=None) -> tuple[float, str, dict]:
    """(множитель к споту USGC, код региона, запись) для аэропорта заправки."""
    try:
        mt = FUEL_REGIONAL_PATH.stat().st_mtime
    except OSError:
        return 1.0, "none", {"name": "без региональной поправки", "confidence": "нет"}
    hit = _FUEL_REG_CACHE.get("v")
    if not hit or hit[0] != mt:
        import yaml
        with open(FUEL_REGIONAL_PATH, encoding="utf-8") as fh:
            hit = (mt, yaml.safe_load(fh) or {})
        _FUEL_REG_CACHE["v"] = hit
    doc = hit[1]
    for two in (True, False):
        for code, r in (doc.get("regions") or {}).items():
            for p in r.get("prefixes") or []:
                if (len(p) == 2) == two and icao.upper().startswith(p):
                    # Решение 236: множитель снят на свою дату; если есть свежее соотношение
                    # регионального спота (локальный файл недельного агента, данные Platts),
                    # k = addon × r(сейчас). Нет файла — статический k статьи.
                    spot = _platts_ratios()
                    if (r.get("addon") and r.get("platts") and spot and spot.get("as_of")
                            and str(spot["as_of"]) <= str(as_of or date.today())[:10]
                            and spot["r"].get(r["platts"])):
                        k = r["addon"] * spot["r"][r["platts"]]
                        return k, code, {**r, "spot_as_of": spot["as_of"], "spot_ratio": spot["r"][r["platts"]]}
                    return float(r["k"]), code, r
    return float(doc.get("unknown_k", 1.0)), "unknown", {"name": "регион не определён", "confidence": "нет"}


PLATTS_LOCAL_PATH = Path(__file__).resolve().parents[1] / "data" / "fuel" / "_platts.local.json"
RU_DAMPER_PATH = Path(__file__).resolve().parents[1] / "data" / "fuel" / "_ru_damper.yaml"
INDIA_ATF_PATH = Path(__file__).resolve().parents[1] / "data" / "fuel" / "_india_atf.yaml"


def india_domestic_atf(icao: str, as_of) -> dict | None:
    """Цена ATF для внутреннего рейса из аэропорта Индии, ₹ за килолитр (решение 236): цена IOCL
    по Дели с налогами ÷ (1 + VAT Дели) × (1 + VAT штата вылета на дату). Нет файла — None."""
    try:
        mt = INDIA_ATF_PATH.stat().st_mtime
    except OSError:
        return None
    hit = _FUEL_REG_CACHE.get("india")
    if not hit or hit[0] != mt:
        import yaml
        with open(INDIA_ATF_PATH, encoding="utf-8") as fh:
            hit = (mt, yaml.safe_load(fh) or {})
        _FUEL_REG_CACHE["india"] = hit
    doc = hit[1]
    day = str(as_of)[:10]
    st = (doc.get("vat") or {}).get(icao.upper())
    pct, state, known = doc.get("default_vat_pct", 18), "штат не заведён", False
    period = None
    if st:
        for per in st["periods"]:
            if str(per.get("from", "0000")) <= day <= str(per.get("to", "9999")):
                pct, state, known, period = per["pct"], st.get("state"), True, per
                break
    base = doc["delhi_domestic_inr_kl"] / (1 + doc["delhi_vat_pct_at_price"] / 100)
    vat_sources = (period or {}).get("source") or (st or {}).get("source") or []
    if isinstance(vat_sources, str):
        vat_sources = [vat_sources]
    return {"inr_kl": base * (1 + pct / 100), "vat_pct": pct, "state": state, "known": known,
            "month": str(doc.get("month")), "delhi": doc["delhi_domestic_inr_kl"],
            "delhi_vat_pct_at_price": doc.get("delhi_vat_pct_at_price"),
            "scope": (period or {}).get("scope"),
            "price_sources": doc.get("source", []), "vat_sources": vat_sources,
            "excise_pct": doc.get("excise_pct"), "source": vat_sources or doc.get("source", [])}


def ru_fuel_compensation(as_of) -> tuple[float, str, float] | None:
    """(руб/т всего, месяц, демпфер руб/т): демпфер последнего опубликованного месяца не позже
    `as_of` + возврат акциза сверх уплаченного (решение 236). Нет файла — None."""
    point = _ru_compensation_point(as_of)
    if point:
        return point["total"], point["month"], point["damper"]
    return None


def _ru_compensation_point(as_of) -> dict | None:
    try:
        mt = RU_DAMPER_PATH.stat().st_mtime
    except OSError:
        return None
    hit = _FUEL_REG_CACHE.get("damper")
    if not hit or hit[0] != mt:
        import yaml
        with open(RU_DAMPER_PATH, encoding="utf-8") as fh:
            hit = (mt, yaml.safe_load(fh) or {})
        _FUEL_REG_CACHE["damper"] = hit
    doc = hit[1]
    cut = str(as_of)[:7]
    months = sorted(m for m in (doc.get("months") or {}) if m <= cut)
    if not months:
        return None
    m = months[-1]
    d = float(doc["months"][m]["damper_rub_t"])
    return {"total": d + float(doc.get("excise_refund_rub_t", 0)), "month": m, "damper": d,
            "source": doc["months"][m].get("source"), "excise_sources": doc.get("excise_evidence") or []}


def _platts_ratios() -> dict | None:
    """Соотношение спота регионов к Северной Америке за последние недели (решение 236)."""
    try:
        mt = PLATTS_LOCAL_PATH.stat().st_mtime
    except OSError:
        return None
    hit = _FUEL_REG_CACHE.get("platts")
    if not hit or hit[0] != mt:
        import json as _json
        try:
            d = _json.loads(PLATTS_LOCAL_PATH.read_text(encoding="utf-8"))
            val = {"as_of": d.get("as_of"), "r": d.get("ratio_to_north_america") or {}}
        except (OSError, ValueError):
            val = None
        hit = (mt, val)
        _FUEL_REG_CACHE["platts"] = hit
    return hit[1]


FUEL_SERIES_PATH = Path(__file__).resolve().parents[1] / "data" / "fuel" / "_series.yaml"
SERIES_K_BAND = (0.6, 2.5)        # вне полосы точка считается ошибкой и не берётся


def _months_back(month: str, n: int) -> str:
    y, m = int(month[:4]), int(month[5:7]) - n
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def _series_doc() -> dict:
    try:
        mt = FUEL_SERIES_PATH.stat().st_mtime
    except OSError:
        return {}
    hit = _FUEL_REG_CACHE.get("series")
    if not hit or hit[0] != mt:
        import yaml
        with open(FUEL_SERIES_PATH, encoding="utf-8") as fh:
            hit = (mt, yaml.safe_load(fh) or {})
        _FUEL_REG_CACHE["series"] = hit
    return hit[1]


def usgc_month_mean(store, month: str) -> float | None:
    """Средняя дневная котировка USGC за месяц, USD/галлон; по дате — последняя загрузка."""
    nxt = _months_back(month, -1)
    by = {}
    for vf, v in store.db.execute(
            "SELECT valid_from, value FROM facts WHERE domain = 'jet_fuel_price' AND key = 'spot/USGC' "
            "AND value IS NOT NULL AND valid_from >= ? AND valid_from < ? ORDER BY created_at",
            (f"{month}-01", f"{nxt}-01")):
        by[str(vf)[:10]] = float(v)
    return sum(by.values()) / len(by) if len(by) >= 5 else None


def _series_points(ser: dict, month: str) -> list[tuple[str, dict]]:
    """Точки ряда не позже `month` и не старше max_age_months, новые первыми."""
    floor = _months_back(month, int(ser.get("max_age_months", 4)))
    pts = []
    for m, p in (ser.get("points") or {}).items():
        m = str(m)[:7]
        if floor <= m <= month:
            pts.append((m, p if isinstance(p, dict) else {"value": p}))
    return sorted(pts, reverse=True)


def fuel_series(region: str, as_of, store) -> dict | None:
    """Открытый ряд цены топлива региона (план fuel-regions, 09.11.2026) или None.

    Два вида рядов. `ratio` — цена «в крыло» по учёту перевозчиков (США, Form 41
    P-12(a)): k = цена ÷ средняя USGC за окно месяцев (у перевозчика цена отстаёт от
    спота примерно на месяц), медиана по последним точкам; дальше расчёт идёт как
    раньше, спот дня × k. `direct` — местная цена, не привязанная к USGC (Россия,
    биржа ТС-1 в режиме демпфера): цена без НДС × (1 + наценка ТЗК группы) + сбор
    за заправку, сразу в EUR/кг; спот USGC тогда не участвует."""
    doc = _series_doc()
    month = str(as_of or date.today())[:7]
    for sid, ser in (doc.get("series") or {}).items():
        regs = ser.get("regions") or {}
        if region not in regs:
            continue
        pts = _series_points(ser, month)
        if not pts:
            return None
        if ser.get("mode") == "ratio":
            win = int(ser.get("spot_window", 1))
            ks = []
            for m, p in pts[:int(ser.get("smooth", 1))]:
                means = [usgc_month_mean(store, _months_back(m, i)) for i in range(win)]
                if any(x is None for x in means):
                    continue
                k = float(p["value"]) / (sum(means) / win)
                if SERIES_K_BAND[0] <= k <= SERIES_K_BAND[1]:
                    ks.append((m, k))
            if not ks:
                return None
            import statistics
            return {"mode": "ratio", "id": sid, "name": ser.get("name"), "k": statistics.median(k for _, k in ks),
                    "months": [m for m, _ in ks], "points": {m: round(k, 3) for m, k in ks},
                    "confidence": ser.get("confidence", "средняя")}
        if ser.get("mode") == "direct":
            m, p = pts[0]
            g = regs[region] or {}
            vat = float((ser.get("vat") or {}).get(int(m[:4]), ser.get("vat_default", 0)))
            local_t = float(p["value"]) / (1 + vat) * (1 + float(g.get("markup", 0))) + float(g.get("fee_t", 0))
            cur = ser.get("currency", "RUB")
            per_eur = store.value("fx", cur, as_of)
            if not per_eur:
                return None
            return {"mode": "direct", "id": sid, "name": ser.get("name"), "month": m, "value": float(p["value"]),
                    "vat": vat, "markup": float(g.get("markup", 0)), "fee_t": float(g.get("fee_t", 0)),
                    "local_t": local_t, "currency": cur, "per_eur": per_eur,
                    "eur_kg": local_t / per_eur / 1000, "confidence": ser.get("confidence", "средняя"),
                    "source": p.get("source")}
    return None


@dataclass
class Aircraft:
    """Физика и лётные данные типа. Приходят из справочника, не из кода.

    Экономика эксплуатации живёт отдельно, в `fleet.FleetEconomics`, и
    ключуется парой «перевозчик плюс тип»: A320 у сетевого и у лоукостера
    стоят по-разному, а масса у них одинаковая.

    Кресла — особый случай. Это не свойство типа, а решение перевозчика:
    у A320 бывает от 150 до 186. Берутся из компоновки, если перевозчик
    известен, и типовое значение справочника иначе.
    """

    icao: str
    seats: int
    mtow_t: float
    cruise_kt: float = 450.0
    fuel_kg_per_h: float = 2400.0
    seats_source: str = "справочник"
    # Планер: справочные величины, из которых выводится выполнимость.
    # `openap` их тоже знает, и до разделения расчёт брал их оттуда —
    # два источника для одних чисел, расходящиеся молча. Теперь
    # библиотека остаётся вычислителем расхода и справочником не является.
    frame: "Airframe | None" = None
    frame_source: str = "store"
    # Четвёртый ярус расхода: аналог и якорь из тех же фактов типа.
    # `None` — у типа свой вычислитель (или его нет, и тогда «нельзя»).
    burn_ref: "BurnRef | None" = None
    # Поправка к расходу openap (решение 225): множитель и основание.
    burn_calib: tuple | None = None
    # Имя из справочника — для витрины и разбора, не для ключа.
    name: str = ""
    # Сертифицированная макс. посадочная масса. Не заменять MTOW при пропуске.
    # В конце полей, чтобы не смещать позиционные аргументы старых вызовов.
    mlw_t: float | None = None


# Источник реестра сборов сообщества (решение 227): участвует в расчёте с
# пометкой «неофициально», построчно на сайте не публикуется.
COMMUNITY_CHARGES = "tkp_charges"


def pax_count(seats: float, load_factor: float) -> int:
    """Пассажиров на рейсе — целым числом (решение 229).

    Полпассажира на одном рейсе не бывает. Округление к ближайшему, половина
    вверх: 170 кресел × 82 % = 139,4 → 139. Загрузка дальше в расчёте —
    фактическая (139 / 170), а заданная остаётся входом. Допуск 1e-9 —
    чтобы 150 × 0,70 = 104,99999… не стало 104.
    """
    import math
    return max(0, int(math.floor(seats * load_factor + 0.5 + 1e-9)))


def _calib(store, icao: str, as_of) -> tuple | None:
    """(множитель, основание, адрес факта) или None — поправки нет."""
    row = store.get("aircraft", f"{icao}/burn_calib", as_of)
    if row is None or row["value"] is None:
        return None
    return float(row["value"]), str(row["note"] or ""), f"aircraft/{icao}/burn_calib"


def load_aircraft(store, icao: str, as_of, operator: str = "*") -> Aircraft:
    """Тип из домена `aircraft`. Словаря в коде больше нет.

    Он держался три этапа, потому что каждый раз казался мелочью, и всё
    это время нарушал первое решение проекта: справочник строится
    локально, а не хранится в исходниках. Побочно ограничивал расчёт
    четырьмя типами при тридцати семи доступных и давал расхождения —
    180 кресел против 170, 51.8 тонны против 50.3.
    """
    icao = icao.upper()
    g = lambda k: store.value("aircraft", f"{icao}/{k}", as_of)
    mtow = g("mtow_t")
    if mtow is None:
        have = sorted({k.split("/")[0] for k in store.current("aircraft", as_of)})
        raise KeyError(
            f"типа {icao} нет в справочнике. Доступны: {', '.join(have[:12])}"
            + (f" и ещё {len(have) - 12}" if len(have) > 12 else "")
            + ". Обновить: fca refresh --only aircraft_openap")
    # Карточка каталога (решение 223): тип есть, но без полей, на которых
    # стоит расчёт. Отказ словами и до ядра — иначе он падал в топливе
    # «нужен планер из хранилища», не называя, чего именно нет.
    gaps = store.get("aircraft", f"{icao}/calc_gaps", as_of)
    if gaps is not None and gaps["value_text"]:
        raise KeyError(
            f"{icao} — только карточка каталога: не опубликованы {gaps['value_text']}. "
            f"Расчёт по типу появится, когда издатель их назовёт, или задайте свои "
            f"числа своим типом")

    # Порядок: компоновка перевозчика, общая компоновка, типовая из
    # справочника типов. Всё из хранилища — config/ больше не читается.
    seats = store.value("aircraft_layout", f"{operator}/{icao}", as_of)
    src = f"компоновка {operator}"
    if seats is None:
        seats, src = (store.value("aircraft_layout", f"*/{icao}", as_of),
                      "компоновка по умолчанию")
    if seats is None:
        seats, src = (g("seats_typical") or g("seats_max")), "типовая из справочника"

    from openap import aero
    mach = g("cruise_mach") or 0.78
    alt_m = g("cruise_alt_m") or 11000.0
    kt = aero.mach2tas(mach, alt_m) / aero.kts

    # Планер из домена. Чего в домене нет — берётся из библиотеки, но
    # источник называется: два источника для одних чисел допустимы ровно
    # до тех пор, пока видно, из какого взято.
    #
    # Ёмкость баков в домене лежит как `fuel_capacity_t` (парсер openap),
    # а читалось `mfc_kg` — поле без читателя (решение 101): планер из
    # хранилища получал ёмкость 0, и проверка «топливо не влезает» для
    # него не срабатывала никогда. Старое имя остаётся запасным.
    oew = g("oew_t")
    mfc_t = g("fuel_capacity_t")
    mfc_kg = float(mfc_t) * 1000.0 if mfc_t is not None else g("mfc_kg")
    if oew is not None:
        frame = Airframe(icao=icao, oew_kg=float(oew) * 1000.0,
                         mtow_kg=float(mtow) * 1000.0,
                         mfc_kg=float(mfc_kg or 0.0),
                         cruise_alt_ft=float(alt_m) / 0.3048,
                         cruise_tas_kt=float(kt), source="store")
        fsrc = "хранилище" + ("" if mfc_kg else "; ёмкость баков не задана")
    else:
        try:
            frame = replace(airframe_from_openap(icao))
            frame.mtow_kg = float(mtow) * 1000.0   # масса из домена главнее
            fsrc = f"библиотека: в домене aircraft нет ключа {icao}/oew_t"
        except Exception:                          # noqa: BLE001
            frame, fsrc = None, "нет ни в домене, ни в библиотеке"

    # Аналог и якорь — факты того же типа. Заводятся человеком через
    # каталог `aircraft_user`; у типов openap их нет и не нужно.
    # `store.value` отдаёт числовую колонку; аналог и примечание лежат в
    # `value_text`. Первый прогон читал их через value, получал None и
    # честно писал «аналог не назван» на типе, у которого он назван.
    def gt(k):
        row = store.get("aircraft", f"{icao}/{k}", as_of)
        return (row["value_text"] or "") if row is not None else ""
    analog = gt("burn_analog")
    ref = None
    if analog:
        a_mass = g("burn_anchor_mass_t")
        ref = BurnRef(analog=str(analog).upper(),
                      anchor_kg_per_h=g("burn_anchor_kg_per_h"),
                      anchor_mass_kg=float(a_mass) * 1000.0 if a_mass else None,
                      same_engine=bool(g("burn_same_engine")),
                      anchor_trip_kg=g("burn_anchor_trip_kg"),
                      anchor_trip_nm=g("burn_anchor_trip_nm"),
                      anchor_trip_pax=g("burn_anchor_trip_pax"),
                      note=gt("burn_anchor_note"))
    # A B738 fuel-flow analog alone does not identify a 737-800 airframe.
    # Old 3D saves already carry both the design identity and the engine fact.
    if frame and (icao == "B738" or (ref and ref.same_engine and ref.analog == "B738")):
        is_738 = icao == "B738"
        if not is_738 and getattr(store, "gdb", None):
            doc = store.gdb.get_doc(store.ws, "aircraft", icao) or {}
            design = (doc.get("aircraft_designer") or {}).get("design") or {}
            model = design.get("aircraft") or {}
            is_738 = (model.get("icao"), model.get("aircraftId"), model.get("engine")) == (
                "B738", "b737-800", "CFM56-7B26")
        frame = replace(frame, boeing_738_tables=is_738 and gt("engine") == "CFM56-7B26")
    row = store.get("aircraft", f"{icao}/mtow_t", as_of)
    name = str(row["note"] or "") if row is not None and row["note"] else ""
    mlw = g("mlw_t")
    # Если тип/вариант не публикует допустимую массу, мы не можем получить
    # её из MTOW: для американских аэропортов это другая тарифная база.
    if mlw is not None:
        mlw = float(mlw)
        if not math.isfinite(mlw) or not 0 < mlw <= float(mtow):
            mlw = None
    if frame is not None:
        mzfw = g("mzfw_t")
        frame = replace(frame, mlw_kg=(mlw or 0) * 1000,
                        mzfw_kg=mzfw * 1000 if mzfw and 0 < mzfw <= (mlw or mtow) else 0)
    return Aircraft(icao=icao, seats=int(seats), mtow_t=float(mtow), mlw_t=mlw,
                    cruise_kt=float(kt), seats_source=src,
                    frame=frame, frame_source=fsrc, burn_ref=ref, name=name,
                    burn_calib=_calib(store, icao, as_of))


@dataclass
class Step:
    """Один шаг вывода. Хранит не только результат, но и формулу с
    подстановкой и происхождение входных данных — из этого потом
    собирается человекочитаемый разбор."""

    n: int
    group: str
    label: str
    formula: str
    subst: str
    value: float
    unit: str
    prov: str            # input | store | fleet | default | derived
    node: str            # идентификатор узла карты данных
    src: str = ""
    # АДРЕС факта, на котором стоит шаг: "домен/ключ". Не то же, что `src`
    # и не то же, что `node`. `src` — подпись для человека («справочник
    # airport, источник ourairports»), `node` — узел карты данных, а
    # `ref` — то, по чему можно открыть саму запись: значение, интервал,
    # достоверность, цена ошибки, история редакций.
    #
    # Без него «прокликать до справочника» упиралось в прозу: шаг называл
    # источник словами, а адреса не нёс — хотя резолвер его знает, в его
    # журнале на каждое чтение лежит `домен.ключ`.
    #
    # `None` означает «шаг не стоит на факте»: вычислен из других шагов
    # или задан входом. Это ответ, а не пробел, и отличать его от «адрес
    # есть, но не заполнен» обязательно.
    ref: str | None = None
    links: list[dict] | None = None


# Подписи статей затрат. Ключ и подпись разделены (решение 27): ключ
# уезжает в схему формы и в идентификаторы полей, где кириллица
# неуместна, подпись остаётся здесь и переводится каталогами по спросу.
COST_RU = {
    "fuel":            "Топливо",
    "enroute":         "Аэронавигация",
    "terminal":        "Терминальный сбор",
    "airport_charges": "Аэропортовые сборы",
    "ownership":       "Владение ВС",
    "maintenance":     "ТОиР",
    "crew":            "Экипаж",
    "ground_handling": "Наземное обслуживание",
    "distribution":    "Дистрибуция и продажи",
}


@dataclass
class Result:
    origin: str
    destination: str
    aircraft: str
    distance_nm: float
    block_h: float
    fuel_kg: float
    cost: dict = field(default_factory=dict)
    breakeven_fare_eur: float = 0.0
    breakeven_lf: float | None = None
    sources: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    degraded: bool = False
    feasible: bool = True
    max_pax: int = 0            # сколько поднимет на это плечо
    trade: dict = field(default_factory=dict)   # чем платим за выполнимость
    trace: list = field(default_factory=list)
    overrides: list = field(default_factory=list)
    # Полнота начисления по каждому аэропорту: сколько статей тарифа
    # осталось без цены из-за неизвестных значений условий. Доля СУММЫ
    # здесь невозможна по построению — величина пропущенной статьи
    # неизвестна, иначе она не была бы пропущена.
    # `None`, а не `{}`. Пустой словарь у поля, которое означает «отчёт о
    # полноте», неотличим от «проверено, пропусков нет» — а означал бы
    # «не присваивалось». Механизм, написанный против тихого недосчёта,
    # отказал бы по своей же схеме (решение 67).
    charge_gaps: dict | None = None
    # Часть статьи, стоящая на оценке, при провенансе всей статьи «derived»:
    # сборы, когда тариф есть только у одного конца (решение 234).
    cost_default_part: dict | None = None
    # Строки сборов по обоим концам, ключ `ИКАО/код`. Нужны отдельно от
    # трассировки: сверяться с подписью шага — та же связка ключа с
    # подписью, из-за которой ломалась карта.
    charge_lines: dict | None = None
    # Выполнимость структурой, а не прозой: во что упёрлись машинным
    # ключом. `None` означает «не считалось» — тот же класс, что
    # `charge_gaps` (решения 67 и 85).
    feasibility: dict | None = None
    # Оговорки прочтения по аэропортам. `None` — не считалось; пустой
    # список у аэропорта — считалось, оговорок нет. Пустая панель
    # «принято на прочтении» читается как «мы проверили», а означала бы
    # «нечего сказать» (решения 67 и 85).
    caveats: dict | None = None
    # Валюты, реально задействованные расчётом. Без этого эталонный набор
    # маршрутов не проверяем: Алматы берут в него ради тенге, а убедиться,
    # что тенге действительно участвовал, нечем. Решение 89 требует, чтобы
    # маршрут объявлял, что обязан задействовать; это — проверяемое.
    currencies_seen: set | None = None
    inputs: dict = field(default_factory=dict)
    cost_prov: dict = field(default_factory=dict)

    def charges_checked(self) -> bool:
        """Считалось ли начисление вообще.

        Три состояния вместо двух: не считалось (`None`), считалось и
        пропусков нет (пустой отчёт у каждого аэропорта), считалось и
        пропуски есть. Первое и второе обязаны различаться — иначе поле
        отвечает «всё в порядке» на вопрос, который ему не задавали.
        """
        return self.charge_gaps is not None

    def override_share(self) -> float:
        """Доля суммы, стоящая на ручных значениях. Это не «выдумано» и не
        «из источника», а допущение пользователя — третья категория."""
        if not self.cost_total:
            return 0.0
        return sum(v for k, v in self.cost.items()
                   if self.cost_prov.get(k) == "override") / self.cost_total

    def default_share(self) -> float:
        """Доля итоговой суммы, опирающаяся на выдуманные константы.
        Главный диагностический показатель: он говорит, насколько
        результату вообще можно верить."""
        if not self.cost_total:
            return 0.0
        risky = sum(v if self.cost_prov.get(k) == "default" else (self.cost_default_part or {}).get(k, 0.0)
                    for k, v in self.cost.items())
        return risky / self.cost_total

    charge_estimates: dict[str, dict[str, float]] = field(default_factory=dict)
    ticket_fees: dict | None = None

    @property
    def cost_total(self) -> float:
        return sum(self.cost.values())

    def report(self) -> str:
        lines = [
            f"{self.origin}-{self.destination}  {self.aircraft}  "
            f"{self.distance_nm:.0f} nm  block {self.block_h:.2f} h  "
            f"fuel {self.fuel_kg:.0f} kg",
            "-" * 62,
        ]
        for k, v in sorted(self.cost.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {COST_RU.get(k, k):<24} {v:>12,.0f} EUR   "
                         f"{v/self.cost_total*100:>5.1f}%")
        lines.append("-" * 62)
        lines.append(f"  {'ИТОГО за рейс':<24} {self.cost_total:>12,.0f} EUR")
        lf = self.inputs.get("load_factor")
        fare = self.inputs.get("fare_eur")
        seats = self.inputs.get("seats", 0)
        lines.append("")
        lines.append("  ЗАДАНО ТОБОЙ:")
        lines.append(f"    загрузка   {lf*100:.0f}%  =  {seats*lf:.0f} из {seats} кресел")
        lines.append(f"    тариф      {fare:,.0f} EUR/пасс" if fare
                     else "    тариф      не задан (--fare)")
        lines.append("")
        lines.append("  БЕЗУБЫТОЧНОСТЬ:")
        lines.append(f"    при загрузке {lf*100:.0f}% нужен тариф "
                     f"{self.breakeven_fare_eur:,.0f} EUR")
        if self.breakeven_lf is not None:
            lines.append(f"    при тарифе {fare:,.0f} EUR нужна загрузка "
                         f"{self.breakeven_lf*100:.1f}%")
            gap = (fare - self.breakeven_fare_eur) * seats * lf
            verdict = "прибыль" if gap >= 0 else "УБЫТОК"
            lines.append("")
            lines.append(f"    ИТОГ при твоих {lf*100:.0f}% и {fare:,.0f} EUR: "
                         f"{verdict} {abs(gap):,.0f} EUR за рейс")
        lines.append("")
        if not self.feasible:
            lines.append("")
            lines.append("  РЕЙС НЕВЫПОЛНИМ на этом типе — числа выше "
                         "справочные, не планируйте по ним")
            t = self.trade
            if t:
                lines.append("")
                lines.append("  ЧЕМ ПЛАТИТЬ ЗА ВЫПОЛНИМОСТЬ:")
                lines.append(f"    снять {t['pax_drop']} пассажиров — "
                             f"останется {t['pax_ok']} "
                             f"(загрузка {t['lf_ok']*100:.0f}%)")
                if t["revenue_loss"]:
                    lines.append(f"    выручка падает на "
                                 f"{t['revenue_loss']:,.0f} EUR за рейс")
                lines.append(f"    безубыточный тариф: "
                             f"{t['breakeven_before']:,.0f} → "
                             f"{t['breakeven_after']:,.0f} EUR")
            else:
                lines.append("    компромисса нет: тип не долетит и пустым")
        elif self.max_pax:
            # Запас считается по массе, а ограничивает кресло: взять
            # больше, чем помещается в салон, некуда. Показываем меньшее
            # из двух, иначе получается «ещё 114 пассажиров» в самолёт,
            # где их некуда посадить.
            seats = int(self.inputs.get("seats") or 0)
            now = int(round(self.inputs.get("pax", 0)))
            head = min(self.max_pax, seats) - now
            lines.append("")
            if head > 0:
                limit = ("кресла" if self.max_pax >= seats else "масса")
                lines.append(f"  Запас: ещё {head} пассажиров до полной "
                             f"загрузки, ограничивает {limit}")
                if self.max_pax > seats:
                    spare = (self.max_pax - seats) * 0.1
                    lines.append(f"    по массе борт поднял бы ещё "
                                 f"{self.max_pax - seats} человек — около "
                                 f"{spare:.1f} т свободной нагрузки, которую "
                                 f"мог бы занять груз")
            elif head == 0:
                lines.append("  Загрузка предельная: свободных кресел нет")
        lines.append(f"  На выдуманных константах держится "
                     f"{self.default_share()*100:.0f}% суммы")
        if self.warnings:
            lines.append("")
            lines.append("  ВНИМАНИЕ:")
            for w in self.warnings:
                lines.append(f"    - {w}")
        return "\n".join(lines)


def great_circle_nm(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH_NM * math.asin(min(1.0, math.sqrt(a)))


@lru_cache(maxsize=1)
def _nav_formulas() -> dict:
    """Способ расчёта сбора по зонам. Отсутствие записи означает правило
    EUROCONTROL — оно верно для сорока одного государства его зоны и
    разумно для соседей, но ставка всё равно нужна отдельно, так что
    пробел не спрячется."""
    try:
        import yaml
        path = Path(__file__).resolve().parents[1] / "config" / "nav_zones.yaml"
        with open(path, encoding="utf-8") as fh:
            return (yaml.safe_load(fh) or {}).get("zones", {}) or {}
    except Exception:                                  # noqa: BLE001
        return {}


class _Cross:
    """Пересечение зон по ломаной: суммы по плечам в той же форме, что
    отдаёт `crossing` для прямой."""

    def __init__(self, legs, prefer):
        acc: dict[str, float] = {}
        self.unassigned_nm = 0.0
        self.by_layer: dict[str, float] = {}
        for p, q in zip(legs, legs[1:]):
            nm = great_circle_nm(*p, *q)
            c = crossing(p[0], p[1], q[0], q[1], nm, prefer=prefer)
            for z, v in dict(c.zones).items():
                acc[z] = acc.get(z, 0.0) + v
            for k, v in c.by_layer.items():
                self.by_layer[k] = self.by_layer.get(k, 0.0) + v
            self.unassigned_nm += c.unassigned_nm
        self.zones = list(acc.items())


def _crossing_along(legs, prefer):
    if len(legs) == 2:
        p, q = legs
        return crossing(p[0], p[1], q[0], q[1], great_circle_nm(*p, *q), prefer=prefer)
    return _Cross(legs, prefer)


def _airport(store: Store, code: str, as_of):
    """Аэропорт по коду ИАТА (ключ справочника), а если его там нет — по ИКАО
    через указатель кодов.

    Ключ справочника — код ИАТА из OurAirports, и правка одной записи там
    выбивает аэропорт из расчёта. 09.11.2026: Палм-Бич переименовали в
    июле 2026, в OurAirports запись побыла с кодом «DJT», затем исчезла
    из выгрузки — и 7 тыс. рейсов Frontier и Southwest выпали из сверки.
    Поэтому: (1) ключ как есть; (2) ИАТА → ИКАО по указателю и действующая
    запись с этим ИКАО под любым ключом; (3) последняя известная запись с
    этим ИКАО, даже снятая, — с пометкой `stale`, расчёт назовёт это."""
    code = code.upper()
    row = store.get("airport", code, as_of)
    stale = None
    if row is None:
        icao = code if len(code) == 4 else None
        if icao is None:
            r = store.db.execute("SELECT value_text FROM facts WHERE domain = 'airport_code' AND key = ? "
                                 "ORDER BY valid_from DESC LIMIT 1", (f"IATA/{code}",)).fetchone()
            icao = r[0] if r else None
        if icao:
            pat = f"%|{icao.upper()}|%"
            row = store.db.execute(
                "SELECT key, value_text, valid_to FROM facts WHERE domain = 'airport' AND value_text LIKE ? "
                "ORDER BY (valid_to IS NULL) DESC, valid_from DESC LIMIT 1", (pat,)).fetchone()
            if row is not None and row["valid_to"] is not None:
                stale = (f"аэропорта {code} ({icao}) нет в последней выгрузке справочника — взята прежняя "
                         f"запись «{row['key']}», снятая {row['valid_to']}")
    if row is None:
        raise KeyError(f"аэропорт {code} отсутствует в справочнике — "
                       f"запусти `fca refresh --only ourairports`")
    latlon, icao, iso, name = row["value_text"].split("|", 3)
    lat, lon = (float(x) for x in latlon.split(","))
    return {"lat": lat, "lon": lon, "icao": icao, "country": iso, "name": name, "stale": stale}


# Домен локальных категорий ВС: «в этом аэропорту борт этого типа
# относится к такой-то категории». Заводит ветка B (решение 68); имя
# домена предварительное и меняется одной строкой.
#
# Ключ включает и аэропорт, и тип, потому что величина принадлежит паре:
# тройка означает у Франкфурта категорию 3, у Дублина QC 0,5, у Гатвика
# Chapter 14, у Познани букву кода ИКАО. Сквозной шкалы не существует.
CTX_DOMAIN = "airport_ac_category"
# Только то, что определяет ТИП (решение 78). `stand_group`, `stand` и
# `park_h` сюда не входят намеренно: на этапе планирования никто не
# знает, к какому перрону встанет борт, справочного значения не
# существует, и заводить под него домен значило бы обещать факт,
# которого нет. Они остаются входом и задаются через `--set`.
CTX_FROM_STORE = ("noise_cat", "ac_class", "ac_group")

# Условия обычного пассажирского расчёта для сверенных публичных шкал.
# Автоматические терминалы относятся к прямым международным рейсам.
_PUBLIC_REGULAR_OPERATION = {
    "carrier_type": "passenger", "fee_status": "non_signatory",
    "ferry": False, "revenue_landing": True,
}
_PUBLIC_REGULAR_DEFAULTS = {
    "EDDB": {"carrier_type": "passenger"},
    "OMDB": {"carrier_type": "passenger"},
    "EGNX": {"carrier_type": "passenger"},
    **dict.fromkeys(("RKJJ", "RKJK", "RKJY", "RKNW", "RKNY", "RKPC", "RKPK", "RKPS",
                     "RKPU", "RKSS", "RKTH", "RKTN", "RKTU"),
                    {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("MMBT", "MMCE", "MMCL", "MMCN", "MMCS", "MMCU", "MMDO", "MMEP", "MMGM",
                     "MMIA", "MMIO", "MMLT", "MMMA", "MMMZ", "MMPS", "MMRX", "MMSM", "MMSP",
                     "MMTC", "MMTM", "MMTP", "MMVA", "MMZC", "MMZH"),
                    {"carrier_type": "passenger"}),
    **dict.fromkeys(("EFIV", "EFJO", "EFJY", "EFKE", "EFKI", "EFKK", "EFKS", "EFKT", "EFKU", "EFMA",
                     "EFOU", "EFPO", "EFRO", "EFSA", "EFTP", "EFTU", "EFVA", "ESDF", "ESGG", "ESMS",
                     "ESNQ", "ESNU", "ESNZ", "ESPA", "ESSB", "ESSV", "RJBB", "RJSS", "RPMY", "RPVM", "SPQU"),
                    {"carrier_type": "passenger"}),
    **dict.fromkeys(("LGKF", "LGKO", "LGKR", "LGKV", "LGMK", "LGMT", "LGPZ", "LGRP", "LGSA", "LGSK",
                     "LGSM", "LGSR", "LGTS", "LGZA"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("ZPBS", "ZPCW", "ZPDL", "ZPDQ", "ZPJH", "ZPLC", "ZPLJ", "ZPMS", "ZPNL", "ZPSM",
                     "ZPTC", "ZPWS", "ZPZT"),
                    {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("BGAA", "BGCO", "BGGH", "BGJN", "BGKK", "BGMQ", "BGPT", "BGQO", "BGQQ", "BGSF",
                     "BGSS", "BGUK", "BGUQ"), {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("BIAR", "BIBD", "BIEG", "BIGJ", "BIGR", "BIHN", "BIIS", "BIRK", "BITN", "BIVM", "BIVO"),
                    {"revenue_landing": True}),
    **dict.fromkeys(("VTBD", "VTCC", "VTCL", "VTCN", "VTCT", "VTPH", "VTPM", "VTPP", "VTSB", "VTSC",
                     "VTSE", "VTSF", "VTSG", "VTSP", "VTSR", "VTSS", "VTST", "VTUD", "VTUI", "VTUK",
                     "VTUL", "VTUO", "VTUU", "VTUV", "VTUW"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("CYEG", "CYEV", "CYFS", "CYHY", "CYHZ", "CYLW", "CYOW", "CYSM", "CYVQ",
                     "CYXE", "CYXX", "CYYC", "CYZF", "KIAH", "PAFA"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("CYQM", "KHOU", "PANC"), {"carrier_type": "passenger", "fee_status": "non_signatory"}),
    "CYHM": {"carrier_type": "passenger", "fee_status": "non_signatory", "revenue_landing": True},
    **dict.fromkeys(("LTAS", "LTBZ", "LTDB", "LTFG"), {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("VVBM", "VVCA", "VVCI", "VVCR", "VVCS", "VVCT", "VVDB", "VVDH", "VVDL", "VVDN",
                     "VVPB", "VVPC", "VVPK", "VVPQ", "VVTH", "VVTX", "VVVH"),
                    {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("OEAB", "OEAO", "OEBA", "OEBH", "OEGN", "OEGS", "OEGT", "OEHL", "OENG", "OERF",
                     "OERR", "OESH", "OESK", "OETB", "OETF", "OETR", "OEWD", "OEWJ", "OEYN"),
                    {"carrier_type": "passenger"}),
    **dict.fromkeys(("DBBB", "DBBP", "DFFD", "DFOO", "FKKR", "FKYS", "GOGS", "GOSS", "HTAR", "HTBU",
                     "HTDA", "HTDO", "HTGE", "HTGW", "HTIR", "HTKA", "HTKJ", "HTLM", "HTMA", "HTMP",
                     "HTMT", "HTMW", "HTSO", "HTSU", "HTTB", "HTTG"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("DIBK", "DIKO", "DIMN", "DIOD", "DISP", "DRRN", "DXXX", "FEFF", "FGBT", "FOGO",
                     "FOOG", "FOOL", "FOON", "FTTA", "FTTC", "FTTD", "FTTJ", "GABS", "GAGO", "GAKD",
                     "GAMB", "GATB", "GGOV"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("RCBS", "RCCM", "RCFG", "RCFN", "RCGI", "RCKH", "RCKU", "RCLY",
                     "RCMQ", "RCMT", "RCNN", "RCQC", "RCSS", "RCWA", "RCYU",
                     "RPSP", "YBCG", "YBMA", "YBTL", "YLRE"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("EPBY", "EPGD", "EPKT", "EPLB", "EPLL", "EPRA", "EPRZ", "EPSC", "EPSY",
                     "EPWR", "EPZG", "LFBO", "LFGJ", "LFLB", "LFLC", "LFML", "LFOT",
                     "LFRN", "LFRS", "LFST", "LFTH", "LFTW"),
                    {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("SCAR", "SCAT", "SCBA", "SCCF", "SCCI", "SCDA", "SCFA", "SCGZ", "SCIE",
                     "SCIP", "SCJO", "SCNT", "SCPQ", "SCQP", "SCSE", "SCTE", "SCVD"),
                    {"revenue_landing": True, "ferry": False}),
    **dict.fromkeys(("LICA", "LICR", "LIEA", "LIEE", "LIEO", "LIMF", "LIMZ", "LIPE",
                     "LIPH", "LIPQ", "LIPR", "LIPZ", "LIRN", "LIRP", "LIRQ", "LIRZ"),
                    {"carrier_type": "passenger"}),
    **dict.fromkeys(("NZCH", "NZDN", "NZWU", "YBAU", "YBCK", "YBCS", "YBMK", "YBOI", "YBRK",
                     "YBUD", "YCCT", "YDNI", "YKUB", "YMAA", "YMAE", "YMLT", "YNBR", "YPAD",
                     "YPPD", "YSII", "YSWG", "YTNG", "YWBS", "YYKI", "YYMI"),
                    {"carrier_type": "passenger"}),
    "YPPH": {"carrier_type": "passenger", "fee_status": "non_signatory"},
    **dict.fromkeys(("DIAP", "FKKD", "GOBD"), {"revenue_landing": True}),
    **dict.fromkeys(("FABL", "FAEL", "FAGG", "FAKM", "FAPE", "FAUP"), {"revenue_landing": True}),
    # AAI AIC 06/2023: the public landing scale is for chargeable flights.
    # RCS waivers depend on the flight and its operator.
    **dict.fromkeys(("VAAU", "VABO", "VABP", "VABV", "VADU", "VAHS", "VAJB", "VAKP",
                     "VASU", "VAUD", "VEAT", "VEGY", "VEHO", "VEIM", "VEJH", "VEKO",
                     "VEMN", "VEMR", "VERC", "VERW", "VIGG", "VOAT", "VOBM", "VOBZ",
                     "VOCP", "VOGB", "VOHB", "VOMD", "VOMY", "VORY", "VOSM", "VOTK"),
                    {"revenue_landing": True}),
    # Verified AAI civilian airports with chargeable scheduled landings.
    **dict.fromkeys(("VEAY", "VEDO", "VOTP"), {"revenue_landing": True}),
    **dict.fromkeys(("ENAT", "ENBN", "ENBS", "ENBV", "UDYZ"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("ENFL", "ENHF", "ENHV", "ENKB", "ENKR", "ENLK", "ENMH"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("ENDU", "ENML", "ENMS", "ENNA", "ENOV", "ENRA"), {"carrier_type": "passenger"}),
    **dict.fromkeys(("ENBL", "ENGM", "ENHK", "ENNM", "ENRM", "ENRO", "ENRS", "ENSB",
                     "ENSD", "ENSG", "ENSH", "ENSK", "ENSR", "ENSS", "ENST", "ENVD"),
                    {"carrier_type": "passenger"}),
    **dict.fromkeys(("GCFV", "GCHI", "GCLA", "GCRR", "GCXO", "GEML", "LEAB", "LEAM",
                     "LEAS", "LEBA", "LEBG", "LEBZ", "LECO", "LEGE", "LEGR", "LEJR", "LERS", "LEZG"),
                    {"carrier_type": "passenger", "revenue_landing": True}),
    **dict.fromkeys(("OJAI", "RCTP", "VCBI", "VVNB", "VVTS", "WMKK", "YSSY"), _PUBLIC_REGULAR_OPERATION),
    "FIMP": {"revenue_landing": True},
    "VRMM": {"carrier_type": "passenger", "revenue_landing": True},
    "YBBN": {**_PUBLIC_REGULAR_OPERATION, "terminal": "1"},
    "YMML": {**_PUBLIC_REGULAR_OPERATION, "terminal": "2"},
}


# Ступени шкалы направлений по коду страны. Ярус ниже — дешевле.
#
# ВЫДУМАННАЯ КОНСТАНТА в смысле решения 1: состав клубов — справочные
# данные, которым место в хранилище, а не в исходниках. Лежит здесь
# временно и помечается провенансом `default`, как цена топлива до
# появления своего домена.
#
# Шкала одномерна, а членство нет, поэтому она врёт на странах, которые
# входят в один клуб против порядка ступеней: Швейцария в Шенгене, но не
# в ЕЭП, и из Испании по документу дороже, чем окажется по шкале.
# Расхождение в пределах одной ступени пассажирского сбора, принято.
_SCHENGEN = {
    "AT", "BE", "BG", "CH", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR",
    "HR", "HU", "IS", "IT", "LI", "LT", "LU", "LV", "MT", "NL", "NO", "PL",
    "PT", "RO", "SE", "SI", "SK",
}
_EU = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR",
    "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO",
    "SE", "SI", "SK",
}
# Европа в географическом смысле: всё, что не Европа, — межконтинентальное.
_EUROPE = _EU | _SCHENGEN | {
    "AL", "AD", "AM", "AZ", "BA", "BY", "GB", "GE", "GI", "MC", "MD", "ME",
    "MK", "RS", "RU", "SM", "TR", "UA", "VA", "XK", "FO", "GL",
}


def dest_step(iso: str) -> str:
    """Ступень шкалы направлений для страны назначения вылета."""
    iso = (iso or "").upper()
    if iso in _SCHENGEN:
        return "schengen"
    if iso in _EU:
        return "eu_non_schengen"
    if iso in _EUROPE:
        return "europe_non_eu"
    return "intercontinental"


# Рейсов в обороте, по которому считаются сборы концов маршрута. Сборы
# начисляются за оборот, статьи затрат и выручка — за рейс.
LEGS_PER_ROTATION = 2


def rotation_events(icao: str, legs: list[tuple[str, str]]) -> dict:
    """Сколько раз каждое событие случается в ЭТОМ аэропорту за расчётную
    единицу.

    Выводится из плеч, а не задаётся числом. Пока движений было жёстко
    одно, признак начисления не различал ничего: `movement`, `landing` и
    `turnaround` давали одинаковый множитель, и защита от самой частой
    ошибки разбора лежала без применения.

    За оборот каждый конец маршрута видит один прилёт и один вылет, то
    есть два движения, одну посадку и одно обслуживание. Симметрия здесь
    не совпадение: закрытый оборот касается обоих аэропортов поровну.
    Ставки при этом разные, и оборот не равен удвоенному сектору.
    """
    arrivals = sum(1 for _, d in legs if d == icao)
    departures = sum(1 for o, _ in legs if o == icao)
    return {"movements": arrivals + departures,
            "landings": arrivals,
            "turnarounds": min(arrivals, departures) or max(arrivals, departures),
            "departures": departures}


def charge_context(ap: dict, other: dict, ac: Aircraft, *, pax: float,
                   month: int, events: dict,
                   park_h: float = 0.0, cargo_kg: float = 0.0,
                   pax_type: str = "local", stand: str = "apron",
                   noise_cat: int | None = None, noise_cat_dep: int | None = None,
                   ac_class: int | None = None,
                   ac_group: int | None = None, stand_group: int | None = None,
                   return_technical: bool = False,
                   operator: str | None = None,
                   carrier_type: str | None = None,
                   landing_permit: str | None = None,
                   terminal_apron: bool | None = None,
                   revenue_landing: bool | None = None,
                   terminal: str | None = None,
                   seats: float | None = None, **service_inputs) -> dict:
    """Контекст начисления сборов ОДНОГО аэропорта.

    Был литералом внутри расчёта с зашитыми `flight="EEA"` и
    `noise_cat=3`, подавал семь ключей из пятнадцати. Восемь не приходили
    никогда, и правило с таким условием проходило проверку достижимости,
    а срабатывало ноль раз: во Франкфурте так умирали 90 правил из 99 и
    85% суммы.

    По аэропорту, а не на расчёт: `noise_cat`, `stand_group`, `ac_class`
    — порядковые номера ВНУТРИ аэропорта. Тройка означает у Франкфурта
    категорию 3, у Дублина QC 0,5, у Гатвика Chapter 14, у Познани букву
    кода ИКАО. Одно значение на весь расчёт неверно, как только у
    маршрута два конца.

    Категории оставлены незаполненными намеренно. Значения нет в
    хранилище, а зашитая тройка была выдуманной константой без пометки;
    `evaluate` теперь называет статьи, потерянные из-за неизвестного
    значения, вместо того чтобы молча их ронять.
    """
    from .charges import LOCAL_TIMES, SERVICE_INPUT_DOMAINS, parse_context_value
    bad = set(service_inputs) - set(SERVICE_INPUT_DOMAINS)
    if bad:
        raise TypeError(f"неизвестные входы аэропортовых услуг: {sorted(bad)}")
    inputs = {key: service_inputs.get(key) for key in SERVICE_INPUT_DOMAINS}
    for key in LOCAL_TIMES:
        if inputs[key] is not None:
            inputs[key] = parse_context_value(key, inputs[key])
    dest = dest_step(other["country"])
    return {
        **inputs,
        # величины
        "mtow_t": ac.mtow_t, "mlw_t": getattr(ac, "mlw_t", None),
        "pax": pax, "cargo_kg": cargo_kg,
        **events,
        # условия
        "flight": "domestic" if ap["country"] == other["country"] else (
            "EEA" if dest in ("schengen", "eu_non_schengen") else "INTL"),
        "pax_type": pax_type,
        "dest": dest,
        "month": month,
        "night": False,
        "noise_cat": noise_cat,
        "noise_cat_dep": noise_cat_dep,
        "cargo": cargo_kg > 0,
        # Договорный режим и вид перевозчика не следуют из массы груза,
        # страны или типа ВС. Без явного ввода evaluate сообщает пропуск.
        "carrier_type": carrier_type,
        "landing_permit": landing_permit,
        "terminal_apron": terminal_apron,
        "revenue_landing": revenue_landing,
        "stand": stand,
        "stand_group": stand_group,
        "ac_group": ac_group,
        "ac_class": ac_class,
        "pax_per_mtow": pax / ac.mtow_t if ac.mtow_t else None,
        "park_h": park_h,
        "park_h_over_free": park_h > 0,
        "return_technical": return_technical,
        # Без значения по умолчанию: свой или иностранный — свойство рейса,
        # и подставить «иностранный» значило бы посчитать Аэрофлоту сбор
        # в долларах и выдать это за ответ. Пропуск доезжает до отчёта как
        # вопрос к пользователю.
        "operator": operator,
        "terminal": terminal,
        # Другой конец плеча — свойство рейса, выводится, не спрашивается.
        "other": other["icao"],
        # Кресла — из компоновки (решение 44), а не из типа.
        "seats": float(seats if seats is not None else ac.seats),
    }


GALLON_L = 3.785411784      # международный галлон США, определение точное


@dataclass
class AirportRotation:
    """Суммы за оба конца оборота. Оценки в components уже включены в estimates."""
    lines: dict
    estimates: dict
    reports: dict
    components: dict
    caveats: dict
    currencies: set
    notes: list
    has_rules: bool
    replaced_tickets: dict

    @property
    def per_flight(self):
        return (sum(self.lines.values()) + sum(self.estimates.values())) / LEGS_PER_ROTATION


def airport_rotation(store, a, b, ac, pax, month, as_of, cctx, res_, rec, warnings):
    """Рассчитать только сборы по тем же условиям, что и полный маршрут."""
    G5 = "Аэропорт"

    @lru_cache(maxsize=None)
    def airport_fx(currency: str) -> float | None:
        rate = store.value("fx", currency, as_of)
        return rate if rate else exchange.resolve_peg(store, currency, as_of)[0]

    # Сборы аэропорта считаются построчно по правилам из хранилища. Нет
    # правил — ярус 3: оценка оборота этого аэропорта по региону (решение
    # 234), с явной пометкой «оценка». Оценка ставится на КАЖДЫЙ конец без
    # тарифа: раньше, если тариф был только у одного, второй не начислялся
    # вовсе — рейс в аэропорт без тарифа выходил дешевле любого настоящего.
    #
    # Считаются ОБА конца. Раньше начислялся только аэропорт прилёта, и
    # пассажирский сбор — почти везде он берётся с вылетающего — падал на
    # прилетающих, а тариф аэропорта вылета не участвовал вовсе.
    legs = [(a["icao"], b["icao"]), (b["icao"], a["icao"])]
    apt_lines: dict[str, float] = {}
    charge_estimates: dict[str, dict[str, float]] = {}
    charge_gaps: dict[str, dict] = {}
    caveats: dict[str, list] = {}
    currencies_seen: set = {"EUR"}
    # Условия начисления приходят двумя путями: явным аргументом или тем
    # же `--set`, что и переопределения фактов. Разводятся они на входе,
    # чтобы `Resolver` не увидел нечислового значения, а условие не попало
    # в отчёт о неиспользованных ключах: оно не факт, его никто не
    # спрашивает, и предупреждение было бы ложным.
    # (условия из `--set` сведены выше, сразу после разбора контекста)
    apt_any = False
    apt_est: dict[str, float] = {}       # оценка всех сборов или отдельных статей за оборот, EUR
    apt_est_txt: list[str] = []
    replaced_ticket_codes: dict[str, str] = {}
    for ap, other in ((a, b), (b, a)):
        load_report: dict = {}
        ticket_code = legacy_ticket_code(ap["icao"])
        rules_ = [rule for rule in load_rules(store, ap["icao"], as_of, report=load_report)
                  if rule.code != ticket_code]
        replacement = ticket_charge_replacement(ap["icao"], as_of)
        if replacement:
            remaining = [rule for rule in rules_ if not (
                rule.code == replacement["code"] and rule.currency == replacement["currency"]
                and rule.certainty == "exact"
                and (rule.source_note or "").startswith(replacement["source_note_prefix"])
            )]
            if len(remaining) < len(rules_):
                replaced_ticket_codes[ap["icao"]] = replacement["code"]
                rules_ = remaining
        for line in load_report.get("broken", []):
            warnings.append(f"{ap['icao']}: факт не стал правилом — {line}")
        if load_report.get("duplicates"):
            # Удвоение суммы — не тот отказ, который можно оставить на
            # добросовестность слоя записи. Чинится закрытием интервалов
            # при записи, но обнаруживается здесь.
            warnings.append(
                f"{ap['icao']}: {len(load_report['duplicates'])} правил "
                f"задвоены — вероятно, старые ключи остались с открытым "
                f"интервалом; статьи начислятся дважды: "
                + "; ".join(load_report["duplicates"][:3])
                + ". Предупреждение до установки retire_missing; после неё "
                  "близнецы могут означать только дефект, и расчёт будет "
                  "отказывать (решения 45 и 80)")
        replaced_code = replaced_ticket_codes.get(ap["icao"])
        unpriced = [entry for entry in load_report.get("unpriced", ()) if entry["code"] != replaced_code]
        if not rules_ and not unpriced and (
            replaced_code or passenger_charge_is_ticket_only(ap["icao"], as_of)
        ):
            reason = ("Региональная оценка. Пассажирский сбор взимается через билет." if replaced_code
                      else "Региональная оценка. UDF взимается через билет.")
            unpriced = [
                {"code": code, "estimate": True, "reason": reason}
                for code in sorted(ESTIMATABLE_CODES - {replaced_code or "passenger"})
            ]
        # При отсутствии тарифа сохраняем сумму старой региональной модели.
        # Даже в этом случае показываем, как она разделилась по услугам.
        ticket_only = {code for code in (ticket_code, replaced_code) if code}
        if passenger_charge_is_ticket_only(ap["icao"], as_of):
            ticket_only.add("passenger")
        exclusions = set(load_report.get("not_applicable", ()))
        if not rules_ and not any(entry.get("estimate") for entry in unpriced) and not exclusions and not ticket_only:
            k_r, region, reg = regional_no_tariff_k(ap["icao"], as_of)
            components = component_estimates(region, k_r * APT_EST_MTOW * ac.mtow_t, k_r * APT_EST_PAX * pax)
            est = sum(components.values())
            apt_est[ap["icao"]] = est
            charge_gaps[ap["icao"]] = dict(
                total_codes=0, priced_codes=[], calculated_codes=[], partial_codes=[], lost_codes=[],
                missing_data=[], missing_input=[], missing_derived=[], unpriced=unpriced, assumptions={},
                coverage={k: dict(status="estimate", reason="no_tariff", eur=components[k])
                          for k in coverage.CORE})
            apt_est_txt.append(f"{ap['icao']}: {k_r:.2f} · ({APT_EST_MTOW} · {ac.mtow_t} + "
                               f"{APT_EST_PAX} · {pax:.0f}) = {est:,.0f} — {reg.get('name')}")
            warnings.append(
                f"нет тарифа для {ap['icao']} — сборы оценкой по региону «{reg.get('name')}» "
                f"(×{k_r:.2f} к прежней параметрике; тарифов в выборке региона — {reg.get('n', 0)}; ярус 3, "
                f"внутри региона аэропорты расходятся в разы)")
            continue
        apt_any = apt_any or bool(rules_)
        # Узел карты для каждой статьи берётся у ФАКТА, а не ставится
        # литералом: в день, когда общегосударственные статьи переедут на
        # AIP GEN 4.1, провенанс сменится и узел сменится вместе с ним.
        # Литерал пережил бы перенос и продолжил показывать старый
        # источник — расхождение, которое сверка обязана ловить, а не
        # воспроизводить.
        nodes = rule_nodes(rules_)
        if rules_ and not any(nodes.values()):
            # Колонки узла в схеме `facts` пока нет. Сверка карты назовёт
            # все строки сборов несверенными, и это верно — но без этой
            # строки выглядит как её собственная поломка.
            # Сообщение называло причиной отсутствие КОЛОНКИ, а колонка
            # давно есть: пусто поле `map_node` в самих файлах разбора.
            # Обвинять схему в пробеле данных — учить не верить
            # диагностике.
            warnings.append(
                f"{ap['icao']}: узел карты пуст у всех фактов — источник "
                f"не объявил `node`, а документ не задал `map_node`; "
                f"строки сборов останутся несверенными")
        # Значения условий, заданные слоем сценария по этому аэропорту.
        # Категория шума, класс ВС и группа стоянки — порядковые номера
        # ВНУТРИ аэропорта, в хранилище их нет, и до появления домена
        # пары «аэропорт × тип» их задаёт пользователь. В разборе они
        # видны как «задано пользователем», а не как справочные.
        # Два слоя, порядок неизменен: справочник снизу, сценарий сверху.
        # Пока домена нет, нижний слой пуст и всё приходит из `--set`;
        # когда ветка B его заведёт, записанные сценарии продолжат
        # перебивать справочное значение, а не сломаются (решение 41 —
        # исходное показывается рядом с заданным).
        ref = {}
        for cond in CTX_FROM_STORE:
            v = res_.value(CTX_DOMAIN, f"{ap['icao']}/{ac.icao}/{cond}")
            if v is not None:
                ref[cond] = int(v)
        scenario = dict(cctx.get(ap["icao"], {}))
        given = {**ref, **scenario}
        # Категории типа по правилам документа аэропорта (categories.py):
        # поимённо названный тип, затем правило над свойствами типа, затем
        # умолчание документа. Ниже сценария и ниже прежнего поимённого
        # ключа — те остаются перебивающими слоями.
        traced_conditions: set[str] = set()
        specs = _cat.load_specs(store, ap["icao"], as_of)
        if specs:
            props = _cat.aircraft_props(store, ac.icao, as_of)
            for cond, spec in sorted(specs.items()):
                if cond in given:
                    continue
                rz = _cat.resolve(cond, spec, props)
                if rz.value is None:
                    warnings.append(
                        f"{ap['icao']}: категория {cond} для {ac.icao} не "
                        f"определена — {rz.note or 'ни одно правило не подошло'}")
                    continue
                given[cond] = rz.value
                traced_conditions.add(cond)
                prov = {"named": "store", "rule": "derived",
                        "default": "default"}[rz.how]
                basis = {"named": "названа документом",
                         "rule": "правило документа по свойствам типа",
                         "default": "умолчание документа"}[rz.how]
                used = ", ".join(sorted(k for k in props.get("_derived", [])
                                        if any(k in (r.get("when") or {})
                                               for r in spec.get("rules") or [])))
                rec(G5, f"Условие {ap['icao']}: {cond}",
                    f"категории типов {ap['icao']}: {basis}",
                    f"{rz.value} — {rz.note}"
                    + (f" (выведено: {used})" if used else ""),
                    0.0, "", prov,
                    "порядковый номер внутри этого аэропорта, не сквозная шкала",
                    node="i_charge_ctx")
                if rz.disagree:
                    warnings.append(f"{ap['icao']}: {cond} {ac.icao}: {rz.disagree}")
        # --- умолчания входов, названные вслух (не тихие) -------------
        # `operator`: свой или иностранный эксплуатант — свойство рейса,
        # и его знает пользователь, а не справочник. Но без него у
        # Шереметьево не начислялась НИ ОДНА статья, включая посадочную,
        # которая от терминала не зависит. Умолчание: эксплуатант из
        # страны аэропорта ВЫЛЕТА — маршрут чаще всего моделируется от
        # базы. Показывается как `default`, задаётся
        # --set charge_context.<ИКАО>.operator=national|foreign.
        uses = {k for r in rules_ for k in r.when}
        public_defaults = _PUBLIC_REGULAR_DEFAULTS.get(ap["icao"], {})
        if ap["country"] == "ID":
            public_defaults = {"carrier_type": "passenger", "revenue_landing": True}
        if ap["country"] == "BR" and "ac_group" in uses:
            # ANAC Resolução 432, art. 2: public air transport is Grupo I.
            public_defaults = {"ac_group": 1, **public_defaults}
        width = (store.value("aircraft", f"{ac.icao}/fuselage_width_m", as_of)
                 if "body_class" in uses and "body_class" not in given else None)
        regular = coverage.regular_operation(scenario)
        defaults = coverage.operating_defaults(ap, rules_, uses, scenario, width)
        if regular and all(scenario.get(k, v) == v for k, v in _PUBLIC_REGULAR_OPERATION.items()):
            defaults.update(public_defaults)
        if defaults:
            for key, value in defaults.items():
                if key not in uses or key in given:
                    continue
                if key == "terminal" and ap["country"] == other["country"]:
                    continue
                given[key] = value
                traced_conditions.add(key)
                rec(G5, f"Условие {ap['icao']}: {key}",
                    "регулярный пассажирский рейс по публичному тарифу",
                    str(value), 0.0, "", "default",
                    "базовый сценарий FlightCost и область тарифа аэропорта", node="i_charge_ctx")
        if "operator" in uses and "operator" not in given:
            given["operator"] = ("national" if ap["country"] == a["country"]
                                 else "foreign")
            rec(G5, f"Условие {ap['icao']}: operator",
                "не задано → по стране аэропорта вылета",
                f"{given['operator']} (страна эксплуатанта = {a['country']})",
                0.0, "", "default",
                "свойство рейса; задать --set charge_context."
                f"{ap['icao']}.operator=national|foreign",
                node="i_charge_ctx")
        if "propulsion" in uses and "propulsion" not in given:
            from openap import prop
            try:
                engine = prop.aircraft(ac.icao.lower())["engine"]["type"]
            except (KeyError, ValueError):
                engine = None
            propulsion = {"turbofan": "jet", "turbojet": "jet", "turboprop": "turboprop", "piston": "piston"}.get(engine)
            if propulsion:
                given["propulsion"] = propulsion
                traced_conditions.add("propulsion")
                rec(G5, f"Условие {ap['icao']}: propulsion", "тип двигателя из OpenAP",
                    propulsion, 0.0, "", "derived", "тип двигателя выбранного воздушного судна",
                    node="i_charge_ctx")
        # `terminal`: к какому терминалу встанет борт, на этапе
        # планирования неизвестно. Умолчание — САМЫЙ ДОРОГОЙ из терминалов,
        # названных в тарифе: оценка сверху, а не снизу, и она названа.
        if ("terminal" in uses and "terminal" not in given and "terminal" not in public_defaults
                and ap["icao"] != "RJBB"):
            cands = sorted({v for r in rules_ if "terminal" in r.when
                            for v in (r.when["terminal"] if isinstance(
                                r.when["terminal"], list) else [r.when["terminal"]])})
            best, best_sum = None, -1.0
            for t in cands:
                probe = charge_context(ap, other, ac, pax=pax, month=month,
                                       events=rotation_events(ap["icao"], legs),
                                       **{**given, "terminal": t})
                tot = sum(v for k, v in evaluate(
                    rules_, probe, fx=airport_fx
                    ).items() if not k.startswith("_"))
                if tot > best_sum:
                    best, best_sum = t, tot
            if best is not None:
                given["terminal"] = best
                rec(G5, f"Условие {ap['icao']}: terminal",
                    "не задано → самый дорогой из тарифа",
                    f"{best} (из {', '.join(cands)})", 0.0, "", "default",
                    "оценка сверху; задать --set charge_context."
                    f"{ap['icao']}.terminal=<буква>", node="i_charge_ctx")
        scoped_finavia = ap["icao"] == "EFHK" and "stand_power_fitted" in uses
        scoped_aena = any(rule.base == "per_tonne_15min_parking" for rule in rules_)
        scoped_brisbane = ap["icao"] == "YBBN" and "runway_turn_h" in uses
        scoped_malaysia_parking = ap["country"] == "MY" and "runway_turn_h" in uses
        scoped_berlin = ap["icao"] == "EDDB" and any(rule.base == "per_positioning" for rule in rules_)
        explicit_parking_time = any(rule.requires_parking_duration for rule in rules_)
        context_inputs = {"stand": None, **given} if scoped_finavia or scoped_aena or scoped_berlin else given
        ctx = charge_context(ap, other, ac, pax=pax, month=month,
                             events=rotation_events(ap["icao"], legs),
                             **context_inputs)
        if ap["icao"] == "OMDB" and ctx.get("pfc_pax") is not None:
            eligible = ctx["pfc_pax"]
            if (isinstance(eligible, bool) or not isinstance(eligible, (int, float))
                    or not 0 <= eligible <= ac.seats or int(eligible) != eligible):
                raise ValueError("DXB: число пассажиров для PFC должно быть целым от 0 до числа кресел")
        if scoped_finavia and ctx["park_h"] == 0:
            ctx["park_h"] = None
        if scoped_brisbane:
            ctx["park_h"] = ctx["runway_turn_h"]
        if (scoped_berlin or explicit_parking_time) and "park_h" not in given:
            ctx["park_h"] = None
        if scoped_aena:
            if "park_h" not in given:
                ctx["park_h"] = None
            billable = ctx["bridge_billable_h"]
            if ctx["stand"] == "pier" and billable is not None:
                if ctx["park_h"] is not None and billable > ctx["park_h"]:
                    raise ValueError(f"{ap['icao']}: оплачиваемое время у телетрапа больше общей стоянки")
                ctx["park_h"] = billable
            # Для шумных категорий нужна известная тарифная полоса движений.
            times = [ctx[key] for key, event in (("arrival_local_minute", "landings"),
                                                ("departure_local_minute", "departures"))
                     if ctx[event]]
            windows = {tic < 420 or tic >= 1380 for tic in times if tic is not None}
            ctx["night"] = windows.pop() if times and None not in times and len(windows) == 1 else None
        # Для государственного сбора ESSA тариф требует явный признак
        # технического или погодного возврата. Старые ставки не используют его.
        if (ap["icao"] == "ESSA" and "return_technical" not in given
                and any(r.code == "security_state" and "return_technical" in r.when
                        for r in rules_)):
            ctx["return_technical"] = None
        area_key = "occupied_area_m2"
        if ctx[area_key] is None and any(
            r.quantity_key == area_key and (r.matches(ctx) or area_key in r.unknown_keys(ctx))
            for r in rules_
        ):
            span = res_.value("aircraft", f"{ac.icao}/span_m")
            length = res_.value("aircraft", f"{ac.icao}/length_m")
            if span is not None and span > 0 and length is not None and length > 0:
                ctx[area_key] = span * length
                rec(G5, f"Площадь стоянки {ap['icao']}", "размах крыла × максимальная длина",
                    f"{span:g} × {length:g}", ctx[area_key], "м²", "derived",
                    "габариты выбранного типа из справочника", node="i_charge_ctx")
        for k, v in sorted(given.items()):
            if k in ("operator", "terminal") and k not in scenario \
                    and k not in ref:
                continue                      # уже записано как умолчание
            if k in traced_conditions:
                continue                      # уже записано с правилом
            from_set = k in scenario
            was = ref.get(k)
            rec(G5, f"Условие {ap['icao']}: {k}",
                "задано ключом --set" if from_set else
                f"{CTX_DOMAIN}/{ap['icao']}/{ac.icao}/{k}",
                f"{was} → {v}" if from_set and was is not None else f"{v}",
                0.0, "", "input" if from_set else "store",
                "порядковый номер внутри этого аэропорта, не сквозная шкала",
                node="i_charge_ctx")
        @lru_cache(maxsize=1)
        def budgets():
            k_r, region, _ = regional_charge_k(ap["icao"]) if rules_ else regional_no_tariff_k(ap["icao"], as_of)
            return component_estimates(region, k_r * APT_EST_MTOW * ac.mtow_t, k_r * APT_EST_PAX * pax)

        lines, report, estimates = coverage.price_airport(
            rules_, ctx, fx=airport_fx, unpriced=unpriced, excluded=exclusions,
            ticket=ticket_only, budgets=budgets, regular=regular, park_given="park_h" in given)
        report["assumptions"] = {k: v for k, v in given.items()
                                 if k not in scenario and k not in ref
                                 and k in (set(defaults) | {"operator", "terminal", "propulsion"})}
        options = coverage.landing_options(rules_, ctx, report["assumptions"], airport_fx)
        if options:
            report["landing_options"] = options
        if "seasonal" in report:
            period = report["seasonal"]
            rec(G5, f"Средние сборы {ap['icao']} за оборот", "Σ (сумма × дни) / 365,25",
                " + ".join(f"{part['eur']:.2f} × {part['days']:g}" for part in period["periods"]),
                period["mean_eur"], "EUR", "derived", "расписание равномерно по дням года", node="d_charge")
        if "parking" in report["calculated_codes"]:
            if report.get("takeoff_base") or scoped_aena or scoped_malaysia_parking or explicit_parking_time or (
                ap["icao"] in {"LMML", "EFHK", "FAOR", "FACT"} and given.get("park_h", 0) > 0
            ):
                lines.setdefault("parking", 0.0)
        if scoped_aena and "parking_pier" in report["calculated_codes"]:
            lines.setdefault("parking_pier", 0.0)
        if scoped_brisbane:
            for code in {"parking", "prm", "cuss"}.intersection(report["calculated_codes"]):
                lines.setdefault(code, 0.0)
        charge_gaps[ap["icao"]] = report
        if estimates:
            _, _, reg = regional_charge_k(ap["icao"]) if rules_ else regional_no_tariff_k(ap["icao"], as_of)
            charge_estimates[ap["icao"]] = estimates
            apt_est[ap["icao"]] = sum(estimates.values())
            labels = ", ".join(CODE_RU.get(code, code) for code in estimates)
            apt_est_txt.append(f"{ap['icao']}: {labels} ({reg.get('name')})")
            warnings.append(f"{ap['icao']}: по региону оценены статьи {labels}")
        quantity = report.get("pax_from_load")
        if quantity:
            labels = ", ".join(CODE_RU.get(code, code) for code in quantity["codes"])
            warnings.append(f"{ap['icao']}: по загрузке принято {quantity['pax']:g} "
                            f"облагаемых пассажиров для статей {labels}")
        # По сработавшим правилам и по тому же контексту, что и начисление:
        # оговорка о правиле, которое не применилось, — шум, растущий с
        # объёмом хранилища.
        caveats[ap["icao"]] = charge_caveats(rules_, ctx)
        currencies_seen.update(report.get("currencies", []))
        # Курс, по которому строки тарифа в чужой валюте стали евро, —
        # величина, на которую опирается ответ, значит шаг (решение 82).
        # Пересчёт шёл внутри `evaluate` молча: пока курса не было, это
        # давало предупреждение; когда курс появился, пропало и оно, и
        # спорные ставки Алматы пересчитывались по числу, которого нет
        # в разборе.
        for cur in sorted(set(report.get("currencies", [])) - {"EUR"}):
            row = store.get("fx", cur, as_of)
            if row is None or not row["value"]:
                rate, source = exchange.resolve_peg(store, cur, as_of)
                if rate is not None:
                    rec(G5, f"Курс {cur} для {ap['icao']}", source,
                        f"{rate:,.4f} {cur} за 1 EUR", rate, f"{cur}/EUR", "derived",
                        source, node="d_fx")
                continue
            rec(G5, f"Курс {cur} для {ap['icao']}",
                f"домен fx, котировка на {row['valid_from']}",
                f"{row['value']:,.4f} {cur} за 1 EUR",
                float(row["value"]), f"{cur}/EUR", "store",
                f"источник {row['source_id']}; берётся последняя котировка "
                f"на дату расчёта (решение 23)",
                node="d_fx")
        missing_codes = set(report["lost_codes"]) - estimates.keys()
        if missing_codes:
            rec(G5, f"Полнота начисления {ap['icao']}",
                "статей с ценой из статей тарифа",
                f"{len(report['calculated_codes'])} из {report['total_codes']}, "
                f"без цены: {', '.join(sorted(missing_codes))}",
                float(len(missing_codes)), "статей", "derived",
                # Кому адресован пропуск. Свалить в одну строку значило бы
                # предложить пользователю ввести класс ВС, которого он не
                # знает, или винить справочник в незаданном перроне.
                "; ".join(filter(None, [
                    (f"нет справочных значений: "
                     f"{', '.join(report['missing_data'])} — вопрос к полноте "
                     f"домена {CTX_DOMAIN}, до его появления задаётся через "
                     f"--set charge_context.{ap['icao']}.<условие>")
                    if report.get("missing_data") else "",
                    (f"не задано: {', '.join(report['missing_input'])} — "
                     f"свойство рейса, справочного значения не существует: "
                     f"--set charge_context.{ap['icao']}.<условие>=<значение>")
                    if report.get("missing_input") else "",
                    (f"ДЕФЕКТ РАСЧЁТА: {', '.join(report['missing_derived'])} "
                     f"выводится моделью и не должно отсутствовать")
                    if report.get("missing_derived") else "",
                ])),
                node="d_charge")
        # Чей тариф: документ аэропорта или реестр сообщества (решение 227).
        # Реестр участвует в расчёте, но подписан как неофициальный — и в
        # каждой статье, и предупреждением: спорить с ним надо иначе, чем с
        # документом.
        src_rows = {r[0] for r in store.db.execute(
            """SELECT DISTINCT source_id FROM facts WHERE domain = 'airport_charge'
               AND key LIKE ? AND valid_to IS NULL""", (ap["icao"] + "/%",))}
        community = src_rows == {COMMUNITY_CHARGES}
        if community and lines:
            warnings.append(f"{ap['icao']}: сборы — неофициальные данные сообщества "
                            f"(реестр сообщества), а не документ аэропорта")
        for code, amount in sorted(lines.items(), key=lambda kv: -kv[1]):
            if code.startswith("_"):
                warnings.append(f"{ap['icao']}: {code[1:]}")
                continue
            apt_lines[f"{ap['icao']}/{code}"] = amount
            # Поясняем исходные единицы и паспортную массу для всех
            # универсальных правил, не раскрывая исторические тарифы.
            mass_rules = [r for r in rules_ if r.code == code and r.base == "per_mass"
                          and r.matches(ctx)
                          and (r.mass_basis != "mlw" or ac.mlw_t is not None)]
            mass_notes = []
            for r in mass_rules:
                mass_t = ac.mlw_t if r.mass_basis == "mlw" else ac.mtow_t
                label = "MLW" if r.mass_basis == "mlw" else "MTOW"
                rounding = f", округление {r.round_mass}" if r.round_mass else ""
                threshold = f", масса сверх {r.threshold:g} т" if r.threshold else ""
                bands = (", доли ставки по порогам " + ", ".join(
                    f"{start:g} → {share:.0%}" for start, share in r.mass_bands) if r.mass_bands else "")
                money = f", до целой {r.currency} за движение" if r.round_amount else ""
                mass_notes.append(f"{label} {mass_t:g} т, {r.rate:g} {r.currency}/"
                                  f"{r.rate_unit}{threshold}{rounding}{bands}{money}")
            label = ("базовый взлётный сбор" if code == "landing" and report.get("takeoff_base")
                     else CODE_RU.get(code, code))
            rec(G5, f"Сбор {ap['icao']}: {label}",
                f"правило airport_charge/{ap['icao']}/{code}",
                "; ".join(mass_notes),
                amount, "EUR", "store",
                "ярус 2, неофициальные данные сообщества (реестр сообщества)" if community
                else "ярус 1, разобранный тариф",
                # Пусто, если правила одного кода приехали из разных
                # источников: сверка назовёт шаг несверенным, а выбор
                # одного из двух наугад промолчал бы.
                node=nodes.get(code) or "",
                # Одна статья складывается из НЕСКОЛЬКИХ правил: у
                # Франкфурта пассажирский сбор это четыре строки по
                # направлениям. Поэтому адрес указывает на код, а не на
                # конкретный факт: `airport_charge/EDDF/passenger`. Панель
                # раскроет его в перечень правил — по-другому и не надо,
                # спорят обычно не с одной строкой, а с трактовкой статьи.
                ref=f"airport_charge/{ap['icao']}/{code}")

    return AirportRotation(apt_lines, apt_est, charge_gaps, charge_estimates, caveats,
                           currencies_seen, apt_est_txt, apt_any, replaced_ticket_codes)


def route_economics(store: Store, origin: str, destination: str, *,
                    aircraft: str = "A320", as_of: str | date | None = None,
                    load_factor: float = 0.80, fare_eur: float | None = None,
                    fuel_eur_per_kg: float | None = None,
                    operator: str = "*",
                    month: int | None = None,
                    alternate_nm: float | None = None,
                    freq_week: float | None = None,
                    util_mode: str = "fleet_average",
                    seats: int | None = None,
                    overrides: dict | None = None,
                    charge_ctx: dict | None = None,
                    via: list | None = None,
                    _trade: bool = True,
                    freshness: list[dict] | None = None,
                    aircraft_age: float | None = None,
                    lease_observation: dict | None = None,
                    _ctx_scope: bool = True,
                    _picker_crossing=None,
                    ticket_fee_pax: int | None = None,
                    ticket_final: str | None = None,
                    ticket_initial_issue: str | None = None,
                    ticket_fee_event: str | None = None,
                    ticket_connection_from: str | None = None) -> Result:
    as_of = as_of or date.today().isoformat()
    # Один ключ `--set` на входе, два механизма внутри: переопределения
    # фактов идут в слой сценария, условия начисления — в контекст.
    _facts, from_set = split_context(overrides)
    res_ = Resolver(store=store, as_of=as_of, overrides=_facts)
    ac = load_aircraft(store, aircraft, as_of, operator)
    # Кресла, заданные рейсом, старше компоновки: это тот же слой сценария,
    # что `--set`, только для величины, которая через резолвер не идёт —
    # `load_aircraft` читает компоновку напрямую. Число снаружи заменяет
    # кресла ЯВНО, с провенансом `input` в трассировке, а не подменой в
    # хранилище (решение 10). Отсюда же положения витрины «по
    # сертификату» и «своя»: первое шлёт `seats_max` типа, второе — число.
    seats_over_max, seats_given = None, seats   # ниже `seats` затеняется шагом
    if seats is not None:
        if int(seats) < 1:
            raise ValueError(f"кресел задано {seats}: меньше одного нельзя")
        smax = store.value("aircraft", f"{ac.icao}/seats_max", as_of)
        if smax and int(seats) > int(smax):
            seats_over_max = int(smax)
        ac.seats, ac.seats_source = int(seats), "задано"
    a, b = _airport(store, origin, as_of), _airport(store, destination, as_of)
    # Условия начисления по аэропортам нужны раньше сборов: маршрутный и
    # терминальный сбор аэронавигации в России зависят от того, свой ли
    # эксплуатант, а это то же условие `operator`.
    cctx = (charge_ctx if isinstance(charge_ctx, dict)
            and all(isinstance(v, dict) for v in charge_ctx.values())
            else parse_context_sets(charge_ctx or {}))
    warnings: list[str] = []
    warnings += [ap["stale"] for ap in (a, b) if ap.get("stale")]
    trace: list[Step] = []
    n = [0]

    # Условия из `--set` — сюда, к явному контексту, а не после сборов:
    # маршрутный и терминальный сбор ниже уже читают `operator`, и ключ из
    # `--set` до них прежде не доходил.
    for icao, vals in parse_context_sets(from_set).items():
        cctx.setdefault(icao, {}).update(vals)
    # Ключ условия — тот код, который набрал человек. Витрина шлёт код
    # домена `airport` (ИАТА: `charge_context.FRA.stand=pier`), а читается
    # условие по ИКАО (`EDDF`) — и молча не применялось вовсе (решение 192,
    # тот же класс, что CONDITION_KEYS вне контекста). Введённый код конца
    # маршрута сводится к его ИКАО; явный ИКАО перебивает.
    alias = {str(origin).upper(): a["icao"], str(destination).upper(): b["icao"]}
    for code in list(cctx):
        tgt = alias.get(code)
        if tgt and tgt != code:
            cctx[tgt] = {**cctx.pop(code), **cctx.get(tgt, {})}
    # Условие для аэропорта не с этого маршрута — оговорка, а не тишина.
    # Сеть передаёт условия всех своих аэропортов каждому плечу и
    # проверку выключает: там чужой конец — норма.
    if _ctx_scope:
        for code in sorted(set(cctx) - {a["icao"], b["icao"]}):
            warnings.append(f"условия начисления для {code} не применены: такого конца "
                            f"у маршрута {a['icao']}–{b['icao']} нет "
                            f"({', '.join(sorted(cctx[code]))})")

    # Узел карты данных, к которому относится шаг. Умолчания нет
    # намеренно (решение 24): шаг без узла попадает в отчёт сверки
    # отдельной строкой, а необязательное поле молча заполнялось бы
    # пустотой, и пустой результат сверки перестал бы что-либо значить.
    #
    # Узел — это ОТКУДА берутся числа, а не что делает шаг. Ортодромия
    # считается здесь, но стоит на координатах аэропорта, поэтому её узел
    # `d_airport`. Иначе узел пришлось бы заводить на каждое вычисление,
    # и единицей снова стала бы строка, а не узел.
    def rec(group, label, formula, subst, value, unit, prov, src="", *,
            node, ref=None, links=None):
        n[0] += 1
        trace.append(Step(n[0], group, label, formula, subst, value, unit,
                          prov, node, src, ref, links))
        return value

    G1, G2, G3, G4, G5, G6 = ("Вход", "География и время", "Топливо",
                              "Аэронавигация", "Аэропорт", "Экономика флота")

    # ---------- вход ----------
    rec(G1, "Загрузка", "задана ключом --lf", f"{load_factor}",
        load_factor, "доля", "input", node="i_lf")
    if fare_eur:
        rec(G1, "Тариф", "задан ключом --fare", f"{fare_eur}",
            fare_eur, "EUR/пасс", "input", node="i_fare")
    # Компоновка перевозчика и типовая — факты хранилища, а не ввод: с
    # переезда из `config/` они лежат в `aircraft_layout` с провенансом.
    # `input` — только число, заданное рейсом.
    seats = rec(G1, "Кресел", ac.seats_source, f"{ac.seats}",
                ac.seats, "шт",
                "input" if ac.seats_source == "задано" else "store",
                "число кресел — решение перевозчика, а не свойство типа: "
                "у A320 бывает от 150 до 186", node="v_seats")
    if seats_over_max:
        # Больше сертифицированного максимума — не запрет (максимум в
        # справочнике может быть по одной из редакций сертификата), но и
        # не молча: масса пассажиров растёт, а выполнимость считается по
        # ней. Решение 37.
        warnings.append(f"кресел задано {ac.seats} при сертифицированном "
                        f"максимуме {seats_over_max} для {ac.icao}")
    rec(G1, "MTOW", "справочник aircraft, источник openap", f"{ac.mtow_t}",
        ac.mtow_t, "т", "store", node="v_mtow")
    # У MLW свой физический смысл; пока узла v_mlw нет на карте, её
    # значение показываем в разборе применённого посадочного тарифа.
    # Наличие в Aircraft не означает подтверждение конкретного FAA варианта.
    rec(G1, "MTOW", f"FLEET['{ac.icao}'].mtow_t", f"{ac.mtow_t}",
        ac.mtow_t, "т", "fleet", "econ.py: словарь FLEET", node="v_mtow")

    # Дата выбирает редакцию. Без месяца берём среднее по дням типового года.
    if month is not None:
        if not 1 <= int(month) <= 12:
            raise ValueError(f"месяц вылета вне 1-12: {month}")
        month = int(month)
        rec(G1, "Месяц вылета", "задан ключом --month", f"{month}",
            month, "мес", "input",
            "месяц применения сезонных ставок аэропортов", node="i_month")

    # ---------- география и время ----------
    # Путь — ортодромия либо ломаная через точки обхода закрытого неба
    # (решение 158): тогда шаг называет лишние мили и то, что обойдено.
    # Поправка ИКАО к ортодромии (решение 47) ниже прибавляется к сумме
    # плеч так же, как к прямой: она про схемы и ожидание, не про обход.
    legs = [(a["lat"], a["lon"])] + [tuple(map(float, w)) for w in (via or [])] \
        + [(b["lat"], b["lon"])]
    gc_direct = great_circle_nm(a["lat"], a["lon"], b["lat"], b["lon"])
    dist = sum(great_circle_nm(*p, *q) for p, q in zip(legs, legs[1:]))
    if via:
        rec(G2, "Путь с обходом", "Σ ортодромий по точкам обхода",
            f"{a['icao']} → {len(via)} т. → {b['icao']}; прямая {gc_direct:.0f} nm",
            dist, "nm", "derived",
            f"обход закрытого неба: +{dist - gc_direct:.0f} nm "
            f"(+{(dist / gc_direct - 1) * 100:.1f}%)", node="v_dist")
    else:
        rec(G2, "Ортодромия", "2R·asin(√(sin²(Δφ/2)+cosφ₁cosφ₂sin²(Δλ/2)))",
            f"{a['icao']} ({a['lat']:.3f}, {a['lon']:.3f}) → "
            f"{b['icao']} ({b['lat']:.3f}, {b['lon']:.3f})",
            dist, "nm", "store", "справочник airport, источник ourairports", node="v_dist")

    # ---------- топливо и блок-время ----------
    # Считаются вместе: и то и другое выпадает из одного профиля полёта.
    pax_pre = pax_count(ac.seats, load_factor)
    # Запас: два слагаемых из правил, третье из операции дня (решение 78).
    # Домена `fuel_reserve` пока нет, поэтому регуляторные величины идут с
    # умолчанием и провенансом `default`; расстояние до запасного — вход и
    # умолчания не имеет: «не задан» это не «не нужен».
    _cont = res_.value("fuel_reserve", "contingency_frac")
    _final = res_.value("fuel_reserve", "final_reserve_min")
    spec = ReserveSpec(
        contingency_frac=_cont if _cont is not None else ReserveSpec.contingency_frac,
        final_reserve_min=_final if _final is not None else ReserveSpec.final_reserve_min,
        alternate_nm=alternate_nm,
        provenance="store" if _cont is not None else "default")
    if ac.frame_source != "хранилище":
        warnings.append(f"планер {ac.icao}: {ac.frame_source} — расчёт "
                        f"выполнимости опирается не на справочник")
    # Ярус 2: точки эксплуатанта из домена `fuel_burn`, ключ
    # `<перевозчик>/<тип>/<блок-часы>` → блок-топливо в кг. Читаются
    # раньше физики: измерение на своём борту точнее расчёта по обобщённой
    # поляре, и порядок обязан это отражать.
    burn = None
    pts = [(float(k.rsplit("/", 1)[1]), float(v["value"]))
           for k, v in (store.current("fuel_burn", as_of) or {}).items()
           if k.split("/")[:2] in ([operator, ac.icao], ["*", ac.icao])]
    from . import designer_route
    design = designer_route.saved_design(store, ac.icao)
    if pts and design is None:
        burn = fit_burn(pts, source=f"{operator}/{ac.icao}")
        rec(G3, "Расход: точки эксплуатанта",
            "подбор почасовой и поцикловой частей по названным плечам",
            f"{burn.per_h:,.0f} кг/ч + {burn.per_cycle:,.0f} кг/цикл",
            float(burn.points), "точек", "stated", burn.note, node="d_fuel_burn")
        if burn.structure != "measured":
            warnings.append(f"расход {ac.icao}: {burn.note}")
    if design is not None:
        fr = designer_route.trip_fuel(design, dist, pax_pre, spec)
    else:
        fr = trip_fuel(ac.icao, dist, pax_pre, spec=spec, frame=ac.frame, burn=burn,
                       ref=ac.burn_ref, calib=ac.burn_calib[0] if ac.burn_calib else None,
                       fallback_kg_per_h=ac.fuel_kg_per_h, cruise_kt=ac.cruise_kt)
    if ac.burn_calib and fr.method == "openap" and fr.tier == 1:
        k, why, ref_c = ac.burn_calib
        rec(G3, "Поправка расхода openap",
            "множитель к расходу во всех фазах по опубликованной эксплуатации",
            f"× {k:.2f}", k, "×", "store", why, node="v_tier", ref=ref_c)
    # Руление по аэропортам (flightcostapp/taxi.py): измерение T-100 вместо
    # стандартного цикла ИКАО там, где оно есть. Сумма двух концов; конец без
    # оценки — половина стандарта. Меняются блок-время и топливо руления.
    from . import taxi as _taxi
    from .fuel import TAXI_MIN, TAXI_KG_PER_H
    _t = [] if design else [_taxi.lookup(store, ap["icao"], as_of) for ap in (a, b)]
    if any(v is not None for v in _t) and fr.times.get("Руление") is not None:
        t_new = sum(v if v is not None else TAXI_MIN / 2 for v in _t)
        d_h = (t_new - TAXI_MIN) / 60.0
        fr.block_h += d_h
        fr.trip_kg += TAXI_KG_PER_H * d_h
        if ac.frame and fr.method == "openap":
            from .fuel import mass_limits
            extra = [x for x in fr.feasible.limits
                     if x["key"] not in ("mtow", "fuel_capacity", "mlw", "mzfw")]
            fr.feasible = mass_limits(ac.frame, pax_pre, fr.trip_kg, fr.reserve_kg)
            for limit in extra:
                fr.feasible.limit(**limit)
            fr.takeoff_mass_kg += TAXI_KG_PER_H * d_h
        fr.times["Руление"] = t_new / 60.0
        fr.phases["Руление"] = TAXI_KG_PER_H * t_new / 60.0
        rec(G2, "Руление", "половина руления рейса по аэропорту вылета + прилёта",
            " + ".join(f"{ap['icao']} {v:.1f}" if v is not None else f"{ap['icao']} {TAXI_MIN / 2:.1f} (ИКАО)"
                       for ap, v in zip((a, b), _t)) + " мин",
            t_new, "мин", "store", "BTS T-100: колодки минус воздух, подбор по сети; "
            f"стандарт ИКАО — {TAXI_MIN:.0f} мин", node="v_block")
    # ТОЛЬКО рейсовое. Запас возится и возвращается, в стоимость топлива
    # не входит; его вес уже удорожил рейсовое через взлётную массу.
    fuel_kg, block_h = fr.trip_kg, fr.block_h
    profile = fr.method in ("openap", "designer")
    prov_fuel = "derived" if profile else "default"
    if not profile:
        warnings.append(fr.note)
    # Выполнимость решает, будет ли ответ вообще, и до сих пор жила вне
    # трассировки: узел `v_feas` на карте есть, шага не было ни одного.
    # Решение 45 требует, чтобы «нельзя» было ОТВЕТОМ модели, а не
    # отсутствием ответа плюс строкой в списке из девяти предупреждений.
    #
    # Шаг ставится всегда, а не только при отказе: запас до предела —
    # такая же величина, как сам предел, и на выполнимом рейсе он
    # единственное, что говорит, насколько близко мы к границе.
    rec(G3, "Ярус расхода", "чем получен расход",
        {0: "плоская ставка, параметрика", 1: "Aircraft Designer" if design else "физика openap",
         2: "точки эксплуатанта", 3: "по сертифицированному CO2",
         4: "от аналога с якорем"}[fr.tier]
        + (f" — {fr.tier_note}" if fr.tier_note else ""),
        float(fr.tier), "ярус", "derived" if fr.tier == 1 else "stated",
        "ярус ниже первого допустим только объявленным (решение 94)",
        node="v_tier")
    rec(G3, "Запас топлива",
        "непредвиденный расход + конечный остаток + уход на запасной",
        " + ".join(f"{k.lower()} {v:,.0f}" for k, v in fr.reserve_parts.items()
                   if v) or "не посчитан",
        fr.reserve_kg, "кг", spec.provenance,
        ("возится, не сжигается: в статью топлива не входит, во взлётную "
         "массу входит" + ("; запасной по модели Designer: 200 nm" if design and alternate_nm is None else
          "" if alternate_nm or design else
          "; ЗАПАСНОЙ НЕ НАЗВАН — уход не посчитан, предельная нагрузка "
          "завышена примерно на тонну")),
        node="v_reserve")
    if not alternate_nm and not design:
        warnings.append(
            "запасной аэродром не задан (--alternate-nm): в запасе нет "
            "ухода, предельная коммерческая нагрузка завышена")

    _pax_now = pax_count(ac.seats, load_factor)
    feasibility = {"ok": fr.feasible.ok, "max_pax": fr.feasible.max_pax,
                   "pax": _pax_now, "limits": list(fr.feasible.limits)}
    rec(G3, "Выполнимость", "предельная коммерческая загрузка на это плечо",
        (f"{fr.feasible.max_pax} пасс при {_pax_now:.0f} на борту, запас "
         f"{fr.feasible.max_pax - _pax_now:+.0f}") if fr.feasible.ok else
        "; ".join(f"{l['key']}: {l['text']}" for l in fr.feasible.limits),
        float(fr.feasible.max_pax), "пасс", "derived",
        ("предел не достигнут" if fr.feasible.ok else
         "упёрлись в: " + ", ".join(l["key"] for l in fr.feasible.limits)),
        node="v_feas")
    if not fr.feasible.ok:
        for why in fr.feasible.reasons:
            warnings.append("РЕЙС НЕВЫПОЛНИМ: " + why)

    for ph, kg in fr.phases.items():
        t = fr.times[ph]
        rec(G3, f"Топливо: {ph}", "расход фазы · время фазы",
            (f"{kg/t:.0f} кг/ч · {t*60:.0f} мин" if t > 1e-6 else "фаза отсутствует"),
            kg, "кг", prov_fuel, node="v_prof")
    rec(G3, "Рейсовое топливо", "Σ по фазам" if fr.phases else "q · T_block",
        fr.note, fuel_kg, "кг", prov_fuel,
        (fr.phase_sources or f"метод: {fr.method}")
        + (f", взлётная масса {fr.takeoff_mass_kg/1000:.1f} т" if fr.takeoff_mass_kg else ""),
        node="v_fuel")
    rec(G2, "Блок-время", "набор + крейсер + снижение + руление"
        if profile else "0.33 + D / V · 1.06",
        " + ".join(f"{v*60:.0f}" for v in fr.times.values()) + " мин"
        if fr.times else f"0.33 + {dist:.0f} / {ac.cruise_kt} · 1.06",
        block_h, "ч", prov_fuel,
        "из профиля полёта, а не из плоской ставки" if profile
        else "плоская оценка", node="v_block")

    fuel_prov, fuel_src = "input", "задана ключом --fuel"
    fuel_mult = None
    fuel_ref = None
    fuel_links = []
    fuel_formula = "цена за килограмм"
    if fuel_eur_per_kg is None:
        fk, region, regional = fuel_region_k(a["icao"], as_of)
        series = fuel_series(region, as_of, store)
        domestic_india = region == "india" and a.get("country") == b.get("country") == "IN"
        ind = india_domestic_atf(a["icao"], as_of) if domestic_india else None
        rho = res_.value("fuel_spec", "density/jet_a1") if not series or series["mode"] != "direct" else None
        inr = store.value("fx", "INR", as_of) if ind else None
        fuel_prov = "store"
        if ind and ind["month"] <= str(as_of)[:7] and rho and inr:
            fuel_eur_per_kg = ind["inr_kl"] / 1000 / rho / inr
            fuel_formula = "IOCL Дели ÷ (1 + VAT Дели в котировке) × (1 + VAT штата) ÷ 1000 ÷ плотность ÷ курс INR"
            fuel_src = (f"IOCL Дели, {ind['month']}, {ind['delhi']:,.0f} ₹/кл с VAT Дели "
                        f"{ind['delhi_vat_pct_at_price']} % и акцизом {ind['excise_pct']} %. "
                        f"{ind['state']}, VAT {ind['vat_pct']} % на {as_of}: {ind['inr_kl']:,.0f} ₹/кл. "
                        f"Плотность {rho:.3f} кг/л, курс {inr:.2f} INR/EUR.")
            if ind.get("scope"):
                fuel_src += f" Условия ставки: {ind['scope']}."
            if not ind["known"]:
                warnings.append(f"VAT штата для {a['icao']} не указан, в расчёте принято {ind['vat_pct']} %")
            fuel_links = ([{"label": "Котировка IOCL", "url": u} for u in ind["price_sources"]]
                          + [{"label": "Ставка VAT", "url": u} for u in ind["vat_sources"]])
            rec(G3, "Цена ATF, Индия, внутренний рейс", fuel_formula,
                f"{ind['inr_kl']:,.0f} / 1000 / {rho:.3f} / {inr:.2f}",
                fuel_eur_per_kg, "EUR/кг", "derived", fuel_src, node="v_fprice", links=fuel_links)
        elif series and series["mode"] == "direct":
            fuel_eur_per_kg = series["eur_kg"]
            fuel_formula = "((биржа без НДС × (1 + наценка ТЗК) + сбор за тонну) ÷ курс) / 1000"
            fuel_src = (f"{series['name']}, {series['month']}. Биржевая цена {series['value']:,.0f} "
                        f"{series['currency']}/т с НДС {series['vat']:.0%}. Наценка ТЗК {series['markup']:.1%}, "
                        f"сбор {series['fee_t']:,.0f} за тонну, курс {series['per_eur']:.2f} {series['currency']}/EUR.")
            if series.get("source"):
                fuel_links = [{"label": "Биржевая котировка", "url": series["source"]}]
            rec(G3, "Цена топлива по местному ряду", fuel_formula,
                f"{series['local_t']:,.0f} {series['currency']}/т / {series['per_eur']:.2f} / 1000",
                fuel_eur_per_kg, "EUR/кг", "derived", fuel_src, node="v_fprice", links=fuel_links)
        else:
            usd_gal = res_.value("jet_fuel_price", "spot/USGC")
            usd_eur = store.value("fx", "USD", as_of)
            if domestic_india:
                warnings.append("для внутренней цены IOCL недостаточно данных на дату расчёта")
            if not usd_gal or not rho or not usd_eur:
                fuel_eur_per_kg, fuel_prov = 0.78, "default"
                missing = [n for n, v in (("котировка", usd_gal), ("плотность", rho), ("курс USD", usd_eur)) if not v]
                fuel_src = "заглушка в econ.py: нет " + ", ".join(missing)
                warnings.append("нет актуальной цены топлива — взято 0.78 EUR/kg (нет: " + ", ".join(missing) + ")")
            else:
                spot_note = ""
                if series:
                    fk = series["k"]
                    regional = {**regional, "confidence": series["confidence"]}
                    spot_note = (f"; ряд {series['name']}: k по месяцам "
                                 + ", ".join(f"{m} {k}" for m, k in sorted(series["points"].items())) + ", медиана")
                elif regional.get("spot_as_of"):
                    spot_note = (f"; региональный спот на {regional['spot_as_of']}: "
                                 f"{regional['addon']:.3f} × {regional['spot_ratio']:.3f}")
                fuel_mult = fk, regional
                fuel_ref = "jet_fuel_price/spot/USGC"
                fuel_eur_per_kg = usd_gal / GALLON_L / rho / usd_eur * fk
                fuel_formula = "спот USGC ÷ литры в галлоне ÷ плотность ÷ курс USD × множитель региона"
                fuel_src = (f"EIA spot/USGC {usd_gal:.3f} USD/gal, плотность {rho:.3f} кг/л, курс "
                            f"{usd_eur:.4f} USD/EUR; × {fk:.2f} — «в крыло», {regional.get('name')} "
                            f"(уверенность: {regional.get('confidence')}){spot_note}")
                rec(G3, "Множитель «в крыло»", "регион аэропорта вылета",
                    f"{a['icao']} → {regional.get('name')}{spot_note}", fk, "×",
                    "default" if regional.get("confidence") in ("низкая", "заглушка", "нет") else "derived",
                    "спот USGC → цена в баке: региональный спот + доставка + заправка", node="v_fprice")
                if not series:
                    warnings.append(f"цена топлива — спот Мексиканского залива × {fk:.2f} ({regional.get('name')}, "
                                    f"уверенность {regional.get('confidence')}): в кризис региональный спот "
                                    "расходится до 20 %; своя цена — ключом --fuel")
        if region.startswith("russia") and fuel_prov == "store":
            national = ((cctx.get(a["icao"]) or {}).get("operator") or "national") == "national"
            comp = _ru_compensation_point(as_of) if national else None
            rub = store.value("fx", "RUB", as_of) if comp else None
            if comp and rub:
                total, month_comp, damper = comp["total"], comp["month"], comp["damper"]
                gross = fuel_eur_per_kg
                fuel_eur_per_kg = max(gross - total / rub / 1000, 0.0)
                fuel_formula += " − компенсация"
                adjustment = (f"демпфер {damper:,.0f} и возврат акциза {total-damper:,.0f} руб/т "
                              f"за {month_comp}, курс {rub:.2f} RUB/EUR")
                fuel_src += f" До вычетов {gross:.3f} EUR/кг. Вычтены {adjustment}. Итог {fuel_eur_per_kg:.3f} EUR/кг."
                comp_links = ([{"label": "Демпфер", "url": comp["source"]}] if comp["source"] else [])
                comp_links += [{"label": "Возврат акциза", "url": u} for u in comp["excise_sources"]]
                fuel_links = fuel_links + comp_links
                rec(G3, "Демпфер и возврат акциза", "(демпфер месяца + возврат акциза) ÷ курс ÷ 1000",
                    f"({damper:,.0f} + {total-damper:,.0f}) / {rub:.2f} / 1000",
                    gross - fuel_eur_per_kg, "EUR/кг", "derived", adjustment, node="v_fprice", links=comp_links)
                warnings.append(f"цена топлива в {a['icao']} — за вычетом демпфера за {month_comp} и возврата "
                                f"акциза ({total:,.0f} руб/т): без них {gross:.3f} EUR/кг")
            elif not national:
                fuel_src += " Для иностранного перевозчика применяется полная цена без вычетов."
    rec(G3, "Цена топлива", fuel_formula, f"{fuel_eur_per_kg:.3f}", fuel_eur_per_kg, "EUR/кг",
        fuel_prov, fuel_src, node="v_fprice", ref=fuel_ref, links=fuel_links)

    # ---------- аэронавигация ----------
    # Сбор берётся за пролёт каждой зоны отдельно, по её собственной
    # ставке и её доле маршрута. До этого считались только государства
    # вылета и прилёта, а транзитные не учитывались вовсе: на FRA-BCN
    # Франция составляет три четверти пути и в счёт не попадала.
    # Полигон EUROCONTROL главнее там, где EUROCONTROL и выставляет счёт;
    # остальной мир — границы сообщества VATSIM (решение 162).
    if _picker_crossing is None:
        cross = _crossing_along(legs, billing_zones(store, as_of))
    else:
        # The picker varies payload and season repeatedly along the same path.
        cross = _picker_crossing(tuple(map(tuple, legs)), frozenset(billing_zones(store, as_of)))
    zones = dict(cross.zones)
    community_nm = (getattr(cross, "by_layer", None) or {}).get("community", 0.0)
    if community_nm > dist * 0.02:
        warnings.append(f"границы зон на {community_nm / dist * 100:.0f}% пути — данные "
                        f"сообщества VATSIM, не официальные: сбор там оценка")
    zones_prov = "store"
    if not zones:
        zones = {a["icao"][:2]: dist / 2, b["icao"][:2]: dist / 2}
        zones_prov = "default"
        warnings.append("границы зон недоступны — сбор посчитан по вылету и "
                        "прилёту пополам, транзитные государства пропущены")

    # Пересечение зон — место, где целое государство пропадает молча: до
    # M6 на FRA-BCN не считалась Франция, а это три четверти пути. Числа
    # были и раньше, но лежали внутри подстановки зонных строк, то есть
    # увидеть их можно было только сложив глазами.
    #
    # Доля важнее миль. Она сразу показывает грубость полигонов вне
    # Европы: на FRA-JNB зона FA покрывает 63% пути, потому что Африка
    # южнее Сахары слита в один полигон. Для сравнения типов это годится,
    # для счёта нет, и человек должен видеть это в разборе, а не в
    # примечании к этапу.
    _share = sorted(zones.items(), key=lambda kv: -kv[1])
    rec(G4, "Пересечённые зоны", "отрезки по 10 миль, середина каждого "
        "относится к зоне",
        ", ".join(f"{z} {nm:.0f} nm ({nm / dist * 100:.0f}%)"
                  for z, nm in _share) or "—",
        float(len(zones)), "зон", zones_prov,
        "доля выше половины на одну зону вне Европы означает грубость "
        "полигона, а не длинный пролёт: границы 2015 года, южнее Сахары "
        "слиты", node="v_cross")

    nav_forms = _nav_formulas()
    nav_cost = 0.0
    su_total = 0.0
    missing: list[str] = []
    # Государства, где ставка зависит от того, КТО летит и КУДА: Россия
    # держит три маршрутных тарифа — внутренний, международный и для
    # иностранных без договоров. Ключ факта <зона>/<operator>/<flight>;
    # эксплуатант — по стране аэропорта вылета (то же умолчание, что у
    # сборов), вид полёта — по паре стран. Зона без вариантов читается
    # по прежнему ключу.
    _home = (cctx.get(a["icao"], {}) or {}).get("operator")
    nav_operator = "national" if _home in (None, "national") else "foreign"
    nav_flight = "domestic" if a["country"] == b["country"] else "international"
    nav_variant = None
    for z, nm in sorted(zones.items(), key=lambda kv: -kv[1]):
        cfg = dict(nav_forms.get(z, {}))
        form = cfg.get("formula", "eurocontrol")
        su_z = (nm * 1.852 / 100.0) * math.sqrt(ac.mtow_t / 50.0)
        su_total += su_z
        if cfg.get("transit_only") and ({a["country"], b["country"]} & set(cfg["transit_only"])):
            rec(G4, f"Зона {z}", "посадка или вылет в стране зоны — сбора нет",
                f"{nm:.0f} nm", 0.0, "EUR", "store",
                cfg.get("note", "") + "; рейс с посадкой в стране не платит", node="v_rate")
            continue
        if form == "none":
            rec(G4, f"Зона {z}", FORMULA_RU.get(form, cfg.get("note", form)), f"{nm:.0f} nm",
                0.0, "EUR", "store", cfg.get("note", ""), node="v_rate")
            continue
        rate, age = None, None
        rate_cur = "EUR"
        for key in (f"{z}/{nav_operator}/{nav_flight}", z):
            row = store.get("enroute_rate", key, as_of) or \
                store.latest_before("enroute_rate", key, as_of)
            if row is None:
                continue
            rate, age = row["value"], None
            rate_cur = (row["currency"] or "EUR").upper()
            # Форма сбора — в факте, если источник её положил (решение 43):
            # полосы массы и делители приказа ФАС переопределяют config.
            try:
                extra = json.loads(row["value_text"] or "{}")
            except ValueError:
                extra = {}
            if isinstance(extra, dict) and extra.get("bands"):
                cfg.update({k: v for k, v in extra.items()
                            if k in ("d_div", "d_unit", "d_exp", "m_div",
                                     "m_exp", "bands")})
                form = "custom"
            if key != z:
                nav_variant = f"{nav_operator}/{nav_flight}"
            break
        if rate is None:
            missing.append(z)
            continue
        if age:
            warnings.append(f"ставка зоны {z} из истёкшего документа ({age} дн.)")
        amount = nav_charge(nm, ac.mtow_t, rate, form, cfg)
        # Ставка хранится как опубликована (решение 22): рубль здесь, курс —
        # слоями. Без курса статья не молчит, а зовётся пропущенной.
        if rate_cur != "EUR":
            fx_r = store.value("fx", rate_cur, as_of)
            if fx_r is None:
                warnings.append(f"нет курса {rate_cur} для ставки зоны {z} — "
                                f"маршрутный сбор по зоне не начислен")
                missing.append(z)
                continue
            amount = amount / fx_r
        nav_cost += amount
        rec(G4, f"Зона {z}", FORMULA_RU.get(form, cfg.get("note", form)),
            f"{nm:.0f} nm · {rate:,.2f} {rate_cur}"
            + (f" [{nav_variant}]" if nav_variant else ""), amount, "EUR", "store",
            (f"{nm / dist * 100:.0f}% маршрута"
             + (f"; {cfg['note']}" if cfg.get("note") else "")), node="v_rate",
            ref=f"enroute_rate/{z}")
    if cross.unassigned_nm > dist * 0.02:
        warnings.append(f"{cross.unassigned_nm:.0f} nm маршрута вне известных "
                        f"зон — сбор за этот участок не начислен")
    if missing:
        # Пропуск ставки занижает сбор молча. Достраиваем средней по
        # известным зонам этого же маршрута — грубо, но видно.
        # value_with_age, а не value: на стыке месяцев действующего
        # значения нет, и средняя схлопнулась бы к заглушке при том,
        # что настоящие ставки известны.
        known = [store.value_with_age("enroute_rate", z, as_of)[0]
                 for z in zones if z not in missing]
        known = [k for k in known if k]
        avg = sum(known) / len(known) if known else 35.0
        for z in missing:
            c = nav_forms.get(z, {})
            nav_cost += nav_charge(zones[z], ac.mtow_t, avg,
                                   c.get("formula", "eurocontrol"), c)
        warnings.append(f"нет ставок для зон {', '.join(missing)} — взята "
                        f"средняя по маршруту {avg:,.2f} EUR/SU")

    rec(G4, "Единицы обслуживания", "Σ по зонам: (D_км / 100) · √(MTOW / 50)",
        f"{len(zones)} зон, {dist:.0f} nm", su_total, "SU", "derived",
        "формула EUROCONTROL, дистанция считается в каждой зоне отдельно", node="v_su")
    nav_prov = "default" if missing and len(missing) == len(zones) else "derived"

    # Полоса. Оценка потребной длины грубая и помечена как таковая, но
    # грубого хватает: задача — не пустить A388 на полосу в полтора
    # километра, а не заменить расчёт лётных характеристик.
    #
    # Масса — ВЗЛЁТНАЯ НА ЭТОМ ПЛЕЧЕ, а не максимальная (01.11.2026). Прежде
    # бралась MTOW: A321neo на 570 км (Дели — Удайпур) взлетает примерно с
    # 75 т, а полоса проверялась на 97 т, и короткое плечо получало предел,
    # которого нет. И предел теперь действует: раньше он попадал в список
    # пределов, а выполнимость оставалась «да» — запись противоречила себе.
    # Чего оценка не знает: превышения и температуры (горячо-высоко — своя
    # статья); у высокогорного аэродрома запас нужен больше.
    # Шкала по массе откалибрована по типам на ИХ максимальной массе, поэтому
    # взлётная масса не подставляется в неё напрямую (это была бы длина для
    # меньшего самолёта на полной массе), а переводит длину своего типа по
    # квадрату: разбег ∝ V² ∝ m при тяге постоянной, ускорение ∝ 1/m.
    tow_t = min((fr.takeoff_mass_kg or 0) / 1000.0 or ac.mtow_t, ac.mtow_t)
    need_full = required_runway_m(ac.mtow_t)
    need_m = need_full * (tow_t / ac.mtow_t) ** 2
    for who, ap in (("вылета", a), ("прилёта", b)):
        have = store.value("airport_limits", f"{ap['icao']}/runway_length_m", as_of)
        if have is None:
            continue
        rec(G5, f"Полоса {ap['icao']}", "самая длинная действующая",
            f"нужно около {need_m:,.0f} м при взлётной {tow_t:.1f} т", have, "м", "store",
            f"аэродром {who}; запас {have - need_m:+,.0f} м", node="v_rwy")
        if have < need_m:
            feasibility["limits"].append({
                "key": "runway", "airport": ap["icao"],
                "text": (f"полоса {ap['icao']} {have:,.0f} м при "
                         f"ориентировочно потребных {need_m:,.0f} м (взлётная {tow_t:.1f} т)"),
                "short_m": need_m - have})
            feasibility["ok"] = False
            warnings.append(
                f"полоса аэродрома {who} {ap['icao']}: {have:,.0f} м при "
                f"ориентировочно потребных {need_m:,.0f} м для {ac.icao} "
                f"(оценка по массе, не расчёт характеристик)")
        elif have < need_full:
            warnings.append(
                f"полоса аэродрома {who} {ap['icao']}: {have:,.0f} м — на этом плече хватает "
                f"(нужно около {need_m:,.0f} м при {tow_t:.1f} т), на полной взлётной массе "
                f"{ac.mtow_t:.0f} т — нет (около {need_full:,.0f} м); превышение и жара не учтены")

    # ---------- аэропорт ----------
    pax = pax_count(seats, load_factor)
    rec(G5, "Пассажиров", "кресла · загрузка, целым",
        f"{seats} · {load_factor} = {seats * load_factor:.1f} → {pax}", pax, "чел", "derived",
        "пассажир на рейсе — целый: округление к ближайшему (решение 229)", node="v_pax")

    rotation = airport_rotation(store, a, b, ac, pax, month, as_of, cctx, res_, rec, warnings)
    apt_any, apt_lines, apt_est = rotation.has_rules, rotation.lines, rotation.estimates
    apt_est_txt, charge_estimates = rotation.notes, rotation.components
    charge_gaps, caveats, currencies_seen = rotation.reports, rotation.caveats, rotation.currencies
    replaced_ticket_codes = rotation.replaced_tickets

    # ---------- статьи затрат ----------
    cost, prov = {}, {}
    default_part: dict = {}    # часть статьи на выдуманном при провенансе derived (решение 234)

    def item(name, value, p, formula, subst, src="", *, node, ref=None):
        # Ключ и ПОДПИСЬ — разные вещи (решение 27). `name` английский:
        # он идентификатор статьи, годится в поле формы и не переводится.
        # В трассировку идёт подпись из `COST_RU`, иначе в русском разборе
        # посреди строк появляются `ownership` и `ground_handling`.
        cost[name] = value
        prov[name] = p
        rec("Статьи затрат", COST_RU.get(name, name), formula, subst, value,
            "EUR", p, src, node=node, ref=ref)

    item("fuel", fuel_kg * fuel_eur_per_kg,
         "default" if fuel_prov == "default" else "derived",
         "масса · цена", f"{fuel_kg:.0f} · {fuel_eur_per_kg:.3f}", node="c_fuel")
    # Надбавка «в крыло» сверх спота при низкой уверенности — оценка (решение 235).
    if fuel_mult and fuel_mult[1].get("confidence") in ("низкая", "заглушка") and fuel_mult[0] > 1:
        default_part["fuel"] = fuel_kg * fuel_eur_per_kg * (1 - 1 / fuel_mult[0])
    item("enroute", nav_cost, nav_prov, "Σ по зонам маршрута",
         "  ".join(f"{z} {nm:.0f}nm" for z, nm in
                   sorted(zones.items(), key=lambda kv: -kv[1])), node="c_nav")
    # ОБОРОТ = ДВА РЕЙСА. Сборы считаются по обороту: `legs` — туда и
    # обратно, и каждый конец видит прилёт и вылет. Это верно — так и
    # выставляют счёт аэропорты, и минимумы со ступенями стоянки иначе не
    # посчитать. Но всё остальное здесь — на РЕЙС: топливо, аэронавигация,
    # блок-время, и выручка — пассажиры этого рейса на чек. Оборот целиком
    # в статье «за рейс» удваивал сборы: пассажирский сбор Барселоны брался
    # с вылетающих оттуда, то есть с пассажиров обратного рейса, а платили
    # за него пассажиры прямого. На FRA–BCN это было +4,7 тыс. EUR и
    # +34 EUR к безубыточному чеку. Строки по аэропортам остаются за
    # оборот — они сверяются с калькулятором аэропорта (эталон Франкфурта);
    # делится только сумма, и делится явно. Допущение: обратный рейс с той
    # же загрузкой — то же, что и у топлива.
    est_rot = sum(apt_est.values())
    if apt_any:
        rot = rotation.per_flight * LEGS_PER_ROTATION
        item("airport_charges",
             rot / LEGS_PER_ROTATION,
             "derived", ("Σ строк тарифа обоих аэропортов за оборот ÷ 2 рейса" if not apt_est else
                         "(Σ строк тарифа + оценки) за оборот ÷ 2 рейса"),
             f"{len(apt_lines)} статей"
             + (f" + оценка {est_rot:,.0f} ({'; '.join(apt_est_txt)})" if apt_est else "")
             + f"; оборот {rot:,.0f} EUR ÷ {LEGS_PER_ROTATION}",
             ("оценки по региону за оборот" if apt_est else ""), node="c_apt")
        # Часть статьи — оценка: в долю «выдуманного» идёт именно она.
        if apt_est:
            default_part["airport_charges"] = est_rot / LEGS_PER_ROTATION
    else:
        item("airport_charges", est_rot / LEGS_PER_ROTATION, "default",
             "Σ оценок оборота по региону: k · (9,5 · MTOW + 11 · пасс.) ÷ 2 рейса",
             "; ".join(apt_est_txt) + f"; ÷ {LEGS_PER_ROTATION}",
             "форма выдумана, уровень — медиана тарифов региона (решение 234); см. предупреждение выше",
             node="c_apt")
    # Терминальный сбор аэронавигации. Отдельно от аэропортовых сборов:
    # это плата за диспетчерское обслуживание захода и в районе аэродрома,
    # взимает провайдер аэронавигации, а не оператор аэропорта. Начисляется
    # НА ОБОИХ КОНЦАХ оборота — прежде считался только аэропорт прилёта, и
    # Франкфурт на FRA–BCN не платил вовсе. Форма — из факта: у EUROCONTROL
    # (MTOW/50)^0,7 за вылет, у России — за тонну МВМ по аэродрому, ставка
    # своя у российских и иностранных эксплуатантов.
    term_cost, term_prov, term_parts = 0.0, "derived", []
    # Пропуск ставки и подтверждённый ноль дают одинаковый вклад, но разный статус.
    terminal_charges = {}
    _tcz = _tcz_map()
    for ap_t in (a, b):
        icao_t = ap_t["icao"]
        terminal_charges[icao_t] = detail = {"eur_per_rotation": None}
        op_t = (cctx.get(icao_t, {}) or {}).get("operator") or (
            "national" if ap_t["country"] == a["country"] else "foreign")
        zone_t = _tcz.get(icao_t)
        row = None
        for key in (f"{icao_t}/{op_t}", icao_t, zone_t):
            if not key:
                continue
            row = store.get("terminal_rate", key, as_of) or \
                store.latest_before("terminal_rate", key, as_of)
            if row is not None:
                zone_t = key
                break
        if row is None:
            term_prov = "default"
            warnings.append(
                f"{icao_t}: терминальный сбор не начислен — "
                + (f"зона {zone_t} известна, ставки в справочнике нет"
                   if zone_t else "аэродром не отнесён ни к зоне TCZ, ни к "
                   "справочнику терминальных ставок (config/tcz.yaml, "
                   "источник fas_ans_rates)"))
            detail.update(status="missing_rate", warning=warnings[-1])
            continue
        try:
            prm = json.loads(row["value_text"] or "{}")
        except ValueError:
            prm = {}
        if not isinstance(prm, dict):
            prm = {}
        m_div, m_exp = float(prm.get("m_div", 50.0)), float(prm.get("m_exp", 0.70))
        units = (ac.mtow_t / m_div) ** m_exp if m_exp else 1.0
        rate, cur = row["value"], (row["currency"] or "EUR").upper()
        fx = 1.0 if cur == "EUR" else store.value("fx", cur, as_of)
        if fx is None or fx <= 0:
            term_prov = "default"
            warnings.append(f"нет курса {cur} для терминальной ставки {zone_t} — "
                            f"сбор в {icao_t} не начислен")
            detail.update(status="missing_fx", currency=cur, warning=warnings[-1])
            continue
        amount = rate * units / fx
        detail.update(status="applied", eur_per_rotation=amount)
        term_cost += amount
        term_parts.append(f"{icao_t} {amount:,.0f}")
        rec(G4, f"Терминальные единицы {icao_t}",
            f"(MTOW / {m_div:g}) ^ {m_exp:g}", f"({ac.mtow_t} / {m_div:g}) ^ {m_exp:g}",
            units, "SU" if m_exp != 1 else "т", "derived",
            "показатель 0,7 у EUROCONTROL; за тонну — у России" if m_exp == 1
            else "дистанция не участвует", node="v_tsu")
        rec(G4, f"Терминальная ставка ({zone_t})", "справочник terminal_rate",
            f"{rate:,.2f} {cur}" + ("" if cur == "EUR" else f" / {fx}"),
            rate, cur, "store", "публикация регулятора или EUROCONTROL",
            node="d_terminal", ref=f"terminal_rate/{zone_t}")
    term_su = (ac.mtow_t / 50.0) ** 0.70
    tcz = ", ".join(term_parts) if term_parts else None
    omitted = [icao for icao, data in terminal_charges.items() if data["status"] != "applied"]
    # Терминальный сбор берётся за ВЫЛЕТ: у Франкфурта — с этого рейса, у
    # Барселоны — с обратного. Сумма двух концов — оборот; на рейс половина,
    # по той же причине и с тем же допущением, что у аэропортовых сборов.
    item("terminal", term_cost / LEGS_PER_ROTATION, term_prov,
         "Σ по концам оборота ÷ 2 рейса: единицы · ставка аэродрома или зоны",
         (f"{tcz}; оборот {term_cost:,.0f} EUR ÷ {LEGS_PER_ROTATION}" if tcz
          else "нет данных для расчёта")
         + (f". Не учтено: {', '.join(omitted)}" if omitted else ""), node="c_term")

    # Экономика эксплуатации: раскладка на почасовую и поцикловую части,
    # владение через месячный налёт борта. Прежние плоские ставки были неверны
    # не только величиной, но и формой — цикловые статьи не зависят от
    # длительности рейса, и плоская ставка занижала короткие плечи.
    fe = load_fleet(res_, ac.icao, operator=operator,
                    mtow_t=ac.mtow_t, seats=seats, age=aircraft_age)
    automatic_lease = None
    # Only the parametric lease fallback may be replaced automatically. Manual
    # values (including zero), operator/type facts and an explicit selection win.
    if lease_observation is None and fe.prov("lease_eur_month") == "default":
        from . import prices
        market = prices.annual_lease(ac.icao, as_of, aircraft_age, store)
        if market:
            if market["lease_eur_month"] is not None:
                fe.lease_eur_month = market["lease_eur_month"]
                fe.field_prov["lease_eur_month"] = "source"
                automatic_lease = {**market, "automatic": True, "applied": True}
            else:
                warnings.append("для опубликованной ставки лизинга нет курса валюты; используется заготовка")
    # Происхождение по полю (решение 190): у своего типа лизинг может быть
    # назван автором, а экипаж — оставаться заготовкой.
    def _pair(a: str, b: str) -> str:
        pa, pb = fe.prov(a), fe.prov(b)
        return pa if pa == pb else ("override" if "override" in (pa, pb) else "store")
    p_util, p_lease = fe.prov("monthly_hours"), fe.prov("lease_eur_month")
    selected_lease = automatic_lease
    if lease_observation and lease_observation.get("icao") == ac.icao:
        selected_lease = dict(lease_observation)
        # Солвер может изменить ставку после выбора публикации. Источник
        # не приписывается изменённой сумме, даже если metadata сохранена.
        selected_lease["applied"] = (bool(selected_lease.get("applied"))
                                     and fe.lease_eur_month == selected_lease.get("lease_eur_month"))
    p_maint = _pair("maint_eur_per_fh", "maint_eur_per_fc")
    p_crew = _pair("crew_eur_per_fh", "crew_eur_per_fc")
    from .fleet import crew_region as _crew_region
    _cr_code, _cr = _crew_region(a["icao"])
    if _cr and fe.prov("crew_eur_per_fh") == "default" and fe.prov("crew_eur_per_fc") == "default":
        fe.crew_eur_per_fh *= _cr["factor"]
        fe.crew_eur_per_fc *= _cr["factor"]
        rec(G6, "Уровень оплаты экипажа", "множитель региона аэропорта вылета к заготовке",
            f"× {_cr['factor']:.2f}", _cr["factor"], "×", "default", _cr["note"], node="v_crew_rate")
        warnings.append(f"экипаж — заготовка × {_cr['factor']:.2f} (уровень оплаты США по Form 41); "
                        "своя ставка — ключом --set")
    _fields = ("lease_eur_month", "monthly_hours", "maint_eur_per_fh",
               "maint_eur_per_fc", "crew_eur_per_fh", "crew_eur_per_fc")
    _dflt = [f for f in _fields if fe.prov(f) == "default"]
    if len(_dflt) == len(_fields):
        warnings.append("ставки владения, ТОиР и экипажа — параметрическая "
                        "заготовка, а не данные: подставь свои через --set")
    elif _dflt:
        warnings.append("часть ставок флота — параметрическая заготовка: "
                        + ", ".join(_dflt))
    RU_MODE = {"fleet_average": "типовой по флоту",
               "dedicated": "из частоты рейсов",
               "marginal": "борт уже оплачен"}
    # Полоса бенчмарка рядом со ставкой (M11): измерение у перевозчиков
    # США на том же типе. Не подставляется — только стоит рядом, чтобы
    # заготовка была «с проверенным уровнем», а не «неизвестного качества».
    from . import bench as _bench

    def band(metric, tail=""):
        if _picker_crossing is not None:
            return ""  # comparison notes are not used in annual coefficients
        t = _bench.note_for(store, ac.icao, metric)
        return f" · {t}{tail}" if t else ""

    hours, why = fe.monthly_hours_for(block_h, freq_week, util_mode)
    rec(G6, f"Налёт ({RU_MODE[util_mode]})", "часов в месяц на борт", why,
        hours, "ч/мес", "input" if util_mode == "dedicated" else p_util,
        "типовой по флоту — борт летает и на других линиях; из частоты — "
        "маршруту нужен свой борт; борт уже оплачен — владение не начисляется"
        + band("util_h_month"), node="v_util")
    lease_formula, lease_subst = "за месяц", f"{fe.lease_eur_month:,.0f}"
    lease_src = ""
    if selected_lease and selected_lease["applied"]:
        sl = selected_lease
        if sl.get("automatic"):
            lease_formula = "среднее по первоисточникам за год / курс валюты за EUR"
            lease_subst = f"{sl['midpoint']:,.0f} / {sl['fx']['rate']:g} = {fe.lease_eur_month:,.0f}"
            sources = ", ".join(dict.fromkeys(o["publisher"] or o["source"] for o in sl["sources"]))
            lease_src = f"{sl['year']} · {sources}. {sl['currency']}/мес. Курс: {sl['fx']['provenance']}."
        else:
            age = "новый" if sl["age"] == "new" else (
                "возраст не указан" if sl["age"] is None else f"возраст {sl['age']:g} лет")
            lease_formula = "середина опубликованного диапазона / курс валюты за EUR"
            lease_subst = (f"({sl['low']:,.0f} + {sl['high']:,.0f}) / 2 / {sl['fx']['rate']:g}"
                           f" = {fe.lease_eur_month:,.0f}")
            if sl["low"] == sl["high"]:
                lease_formula = "опубликованная ставка / курс валюты за EUR"
                lease_subst = f"{sl['midpoint']:,.0f} / {sl['fx']['rate']:g} = {fe.lease_eur_month:,.0f}"
            lease_src = (f"Выбранный сценарий: публикация {sl['month']}, {age}; "
                         f"{sl['currency']}/мес. Курс: {sl['fx']['provenance']}"
                         f"{', ' + sl['fx']['date'] if sl['fx'].get('date') else ''}. "
                         "Ставка не приведена к текущему рынку или другому возрасту. "
                         f"{sl.get('note') or ''} Источник: {sl['source']}")
    rec(G6, "Ставка лизинга", lease_formula, lease_subst,
        fe.lease_eur_month, "EUR/мес", p_lease,
        lease_src or band("own_per_ac_month", " — по балансу: аренда и амортизация, старый парк "
             "самортизирован, для нового борта нижняя оценка").lstrip(" ·"),
        node="d_fleet",
        # Адрес есть, ТОЛЬКО если значение пришло из хранилища. У
        # заготовки его нет и быть не может: в `facts` она не лежит,
        # и подставить сюда правдоподобный ключ значило бы обещать
        # запись, которой нет, — панель открылась бы с «ключа нет».
        ref=fe.field_ref.get("lease_eur_month") if p_lease == "store" else None)
    eff_m = fe.effective_maint_per_h(block_h)
    eff_c = fe.effective_crew_per_h(block_h)
    rec(G6, "Ставка ТОиР", "полная, на блок-час при этом плече",
        f"(почасовая {fe.maint_eur_per_fh:,.0f} EUR/ч · {block_h:.2f} ч + "
        f"поцикловая {fe.maint_eur_per_fc:,.0f} EUR/рейс) / {block_h:.2f} ч",
        eff_m, "EUR/ч", p_maint,
        f"складывается из {fe.maint_eur_per_fh:,.0f} EUR за час налёта "
        f"(двигатели, тяжёлые формы, пул компонентов) и "
        f"{fe.maint_eur_per_fc:,.0f} EUR за рейс (шасси, ВСУ, ресурсные "
        f"детали, линейное обслуживание). Вторая часть от длительности "
        f"рейса не зависит, поэтому ставка на час падает с ростом плеча"
        + (f". {fe.maint_note}" if fe.maint_note and p_maint == "derived" else "")
        + band("maint_per_bh"),
        node="v_maint_rate",
        ref=fe.field_ref.get("maint_eur_per_fh") if p_maint == "store" else None)
    rec(G6, "Ставка экипажа", "полная, на блок-час при этом плече",
        f"(почасовая {fe.crew_eur_per_fh:,.0f} EUR/ч · {block_h:.2f} ч + "
        f"поцикловая {fe.crew_eur_per_fc:,.0f} EUR/рейс) / {block_h:.2f} ч",
        eff_c, "EUR/ч", p_crew,
        f"{fe.crew_eur_per_fh:,.0f} EUR за час плюс {fe.crew_eur_per_fc:,.0f} "
        f"за вылет: брифинг, пред- и послеполётная работа"
        + band("cockpit_per_bh", " — только лётный экипаж, без бортпроводников"),
        node="v_crew_rate")

    parts = fe.per_flight(block_h, freq_week, util_mode)
    item("ownership", parts["ownership"], p_lease,
         "месячный платёж · блок-время / налёт"
         if util_mode != "marginal" else "не начисляется: борт уже оплачен",
         f"{fe.lease_eur_month:,.0f} · {block_h:.2f} / {hours:.0f}"
         if util_mode != "marginal" else "", node="c_own")
    item("maintenance", parts["maintenance"], p_maint,
         "за час · блок-время + за цикл",
         f"{fe.maint_eur_per_fh:,.0f} · {block_h:.2f} + {fe.maint_eur_per_fc:,.0f}", node="c_mnt")
    item("crew", parts["crew"], p_crew,
         "за час · блок-время + за цикл",
         f"{fe.crew_eur_per_fh:,.0f} · {block_h:.2f} + {fe.crew_eur_per_fc:,.0f}", node="c_crew")
    item("ground_handling", 900.0 + 2.2 * pax, "default",
         "постоянная + переменная на пассажира",
         f"900 + 2.2 · {pax:.0f}", "обе константы выдуманы; порядок — ACMG 2019: станция и наземка 7,4% расходов", node="c_grnd")

    base = sum(cost.values())
    dist_rate = 0.07
    be_fare = base / max(pax, 1e-9) / (1 - dist_rate)
    item("distribution", be_fare * pax * dist_rate, "default",
         "выручка · 7%", f"{be_fare:.0f} · {pax:.0f} · 0.07",
         "7% выручки — порядок сверен со структурой ACMG 2019 (продажи и бронирование — 6,5% расходов)", node="c_dist")

    rec("Безубыточность", "Сумма без дистрибуции", "Σ статей", "", base, "EUR", "derived", node="t_base")
    rec("Безубыточность", "Безубыточный тариф", "База / пасс / (1 − 0.07)",
        f"{base:.0f} / {pax:.0f} / 0.93", be_fare, "EUR/пасс", "derived",
        "деление на (1−0.07) потому, что комиссия берётся с выручки, а не с затрат", node="t_fare")

    be_lf = None
    if fare_eur:
        net = fare_eur * (1 - dist_rate)
        be_lf = base / (net * seats)
        rec("Безубыточность", "Безубыточная загрузка", "База / (тариф · 0.93 · кресла)",
            f"{base:.0f} / ({fare_eur} · 0.93 · {seats})", be_lf, "доля", "derived", node="t_lf")

    departure_ctx = cctx.get(a["icao"], {})
    final_ticket_airport = None
    incoming_ticket_airport = None
    if (ticket_fee_pax is not None and ticket_final and ticket_initial_issue
            and ticket_fee_event in EXACT_TICKET_EVENTS):
        try:
            final_ticket_airport = _airport(store, ticket_final, as_of)
            if (ticket_fee_event == "international_connection" and ticket_connection_from
                    and departure_ctx.get("pax_type") != "transit"):
                incoming_ticket_airport = _airport(store, ticket_connection_from, as_of)
        except KeyError:
            pass
    if ticket_fee_pax is None and legacy_ticket_code(a["icao"]):
        ticket_fee_pax = departure_ctx.get("pfc_pax")
        if type(ticket_fee_pax) is float and ticket_fee_pax.is_integer():
            ticket_fee_pax = int(ticket_fee_pax)
    if ticket_fee_pax is not None and (type(ticket_fee_pax) is not int
                                       or not 0 <= ticket_fee_pax <= seats):
        raise ValueError("число облагаемых билетным сбором должно быть целым от 0 до числа кресел")
    ticket_fees = estimate_ticket_fees(
        store, a, b, day=as_of, passengers=pax, eligible=ticket_fee_pax,
        cargo=departure_ctx.get("carrier_type") == "cargo",
        transit=departure_ctx.get("pax_type") in {"transfer", "transit"},
        final=final_ticket_airport, issue=ticket_initial_issue, event=ticket_fee_event,
        inbound=incoming_ticket_airport,
        arrival_cargo=cctx.get(b["icao"], {}).get("carrier_type") == "cargo",
        replaced_operating_code=replaced_ticket_codes.get(a["icao"]),
    )

    res = Result(origin.upper(), destination.upper(), ac.icao, dist, block_h,
                 fuel_kg, cost, be_fare, be_lf, warnings=warnings,
                 trace=trace, cost_prov=prov, cost_default_part=default_part,
                 inputs={"load_factor": load_factor, "fare_eur": fare_eur,
                         "distribution_rate": dist_rate,
                         **({"route_model": fr.tier_note} if design else {}),
                         "seats": seats, "as_of": as_of, "pax": pax,
                         "terminal_charges": terminal_charges,
                         "origin_name": a["name"], "dest_name": b["name"],
                         "origin_icao": a["icao"], "dest_icao": b["icao"],
                         "month": month, "charge_ctx": cctx,
                         # Ставки флота раздельно — для полей «Флот» слева:
                         # в поле стоит число, с которым считали, и формула
                         # «час · блок + цикл» под ним (решение 193).
                         "fleet": {f: getattr(fe, f) for f in _fields}
                                  | {"prov": {f: fe.prov(f) for f in _fields},
                                     "block_h": block_h, "note": fe.note,
                                     "maint_note": fe.maint_note, "age": aircraft_age}
                                  | ({"lease_observation": selected_lease} if selected_lease else {}),
                         "via": [list(w) for w in (via or [])]},
                 charge_gaps=charge_gaps, charge_lines=apt_lines,
                 charge_estimates=charge_estimates, ticket_fees=ticket_fees,
                 feasibility=feasibility, caveats=caveats,
                 currencies_seen=currencies_seen)

    # Слой сценария: что подменили и что задали впустую
    for x in res_.applied():
        was = f"{x['was']:,.2f}" if x["was"] is not None else "не было"
        label = ("выбрано из публикации" if selected_lease and selected_lease["applied"]
                 and x["path"] == f"fleet_economics.*/{ac.icao}/lease_eur_month" else "задано вручную")
        res.warnings.append(f"{label} {x['path']}: {was} → {x['now']:,.2f}")
    for k in res_.unused():
        res.warnings.append(f"ключ {k} задан, но в расчёте не используется — "
                            f"проверь написание")
    res.overrides = res_.applied()

    res.feasible = feasibility["ok"]   # масса, баки и полоса (полоса — с 01.11.2026)
    res.max_pax = fr.feasible.max_pax

    # Отказ без цены — половина ответа. Если рейс не выполним, считаем
    # его же с той загрузкой, которая выполнима, и показываем, во что
    # обходится компромисс: сколько пассажиров снять, сколько выручки
    # потерять и какой тариф после этого нужен для безубыточности.
    if _trade and not fr.feasible.ok and fr.feasible.max_pax > 0:
        lf_ok = fr.feasible.max_pax / seats
        alt = route_economics(
            store, origin, destination, aircraft=aircraft, as_of=as_of,
            load_factor=lf_ok, fare_eur=fare_eur, fuel_eur_per_kg=fuel_eur_per_kg,
            operator=operator, freq_week=freq_week, util_mode=util_mode,
            month=month, charge_ctx=cctx, overrides=overrides, seats=seats_given,
            via=via, _trade=False, lease_observation=lease_observation)
        if alt.feasible:
            lost = int(round(pax)) - fr.feasible.max_pax
            res.trade = {
                "pax_drop": lost,
                "pax_ok": fr.feasible.max_pax,
                "lf_ok": lf_ok,
                "revenue_loss": lost * (fare_eur or 0.0),
                "breakeven_before": res.breakeven_fare_eur,
                "breakeven_after": alt.breakeven_fare_eur,
                "cost_after": alt.cost_total,
            }
    if freshness:
        # Три состояния, а не два (решение 67). «Протух» — данные были и
        # устарели: ответ опирается на старое, это деградация. «Не
        # подключён» — источник не собирался ни разу: у новой копии это
        # наблюдения OpenSky, цены агрегатора, свои типы — то, что требует
        # своих ключей или файлов. Прежде оба шли одной строкой «протухшие»
        # и делали ответ деградированным: свежая копия навсегда получала
        # код возврата 2 из-за ключа, которого у человека может и не быть.
        stale = [f["source"] for f in freshness if f["state"] == "stale"]
        never = [f["source"] for f in freshness if f["state"] == "never"]
        if stale:
            res.degraded = True
            res.warnings.append("протухшие источники: " + ", ".join(stale))
        if never:
            res.warnings.append(
                "не подключены (ни разу не собирались): " + ", ".join(never)
                + " — им нужны свои ключи или файлы; что даёт каждый, покажет fca status")
    return res
