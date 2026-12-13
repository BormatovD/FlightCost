"""Симулятор авиакомпании на одном типе: сеть, парк, нужная доля рынка.

Пользователь выбирает аэропорты, базу, тип и число бортов. Сеть
складывается сама (решение 156): все пары выбранных аэропортов, затем
права, затем пролёт, затем дальность. Ответ — обращением (решение 154):
не «сколько пассажиров мы заберём», а «сколько нужно забрать и по какой
цене, чтобы N бортов окупились», рядом — доля частот и S-кривая как
объявленное допущение (решение 155).

Почему не сумма маршрутов (решение 38). Владение платится за борт в
месяц, и при заданном числе бортов это постоянная сумма парка. Поэтому
каждое плечо считается ядром в режиме «борт уже оплачен», а лизинг
прибавляется один раз — N · ставка. Налёт перестаёт быть допущением и
становится следствием частот.

Экономика плеча линейна по пассажирам, и это используется явно: ядро
зовётся дважды на разной загрузке, из двух точек берутся постоянная часть
рейса и добавка на пассажира. Дальше сеть считается без ядра — сотни
вариантов частот и цен за миллисекунды. Линейность — не допущение, а
свойство статей: пассажирские сборы, обслуживание и топливо от массы
растут с числом пассажиров линейно в рабочем диапазоне. Проверяется
третьей точкой на каждом плече: расхождение больше процента — оговорка
у плеча, а не тихая неточность.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import combinations

from .charge_coverage import MONTH_DAYS
from . import netutil
from .rights import closed_zones, load_closures, pair_rights
from .zones import closed_polygons, load_world

# Типовой год той же продолжительности, что и в модели недельных частот.
WEEKS_PER_MONTH = sum(MONTH_DAYS) / 12 / 7

# Доля дистрибуции от выручки — та же величина, что в безубыточности
# ядра. Вторая запись объявлена (решение 102) и сверяется тестом с
# разбором: если ядро её поменяет, сеть не должна разойтись молча.
DIST_RATE = 0.07

# Оценка потока на паре по наблюдённым рейсам: кресел у рейса и загрузка.
# Это не данные, а объявленное допущение — показывается с пометкой и
# заменяется `--market-pax`. Своего источника по рынку Казахстана нет.
MARKET_SEATS = 180
MARKET_LF = 0.80

# Показатель S-кривой «доля частот → доля пассажиров». Отраслевое
# эмпирическое правило, а не измерение (решение 155): значение условное,
# меняется `--alpha`, при 1,0 кривая вырождается в пропорцию.
ALPHA = 1.3

# Порядок полос глубины бронирования при поиске рыночной цены. Средняя
# глубина — ближе к среднему чеку, чем «за неделю» и «за полгода».
FARE_BANDS = ("d15_30", "d31_60", "d08_14", "d61_120", "d00_07", "d121_")

# Средний чек к медиане дневных минимумов, когда человек его не задал.
# Было (решение 210): ступенька × 1,2, на парах от 80 тыс. пасс./мес × 2,0
# — допущение владельца. Стало (09.11.2026, research/verify-2026-11,
# charts/thick_fit.py): плавная функция потока, подобранная по проданным
# билетам США (BTS DB1C, июль — декабрь 2025, прямые) против потока пары
# из T-100 (оба направления, все перевозчики):
#
#     средний ÷ 10-й перцентиль пары = K · поток ^ β,  K = 1,00, β = 0,077
#
# (5 тыс. пасс./мес → 1,92; 50 тыс. → 2,30; 200 тыс. → 2,55). Подбор на
# половине пар, проверка на другой: медианная ошибка 14 % против 18 % у
# ступеньки, а главное — ушло смещение −25 % на парах 20–80 тыс., где
# ступенька ещё давала 1,2. Перевод от p10 к медиане дневных минимумов
# агрегатора — делением на CONV_CACHE_P10 = 1,37: медиана «кэш ÷ p10» по
# 13 парам США первого сбора цен (ноябрь 2026). Это самое слабое звено:
# по парам разброс 0,5–2,3, у лоукостеров кэш ниже p10. Калибровка — США;
# для Европы и России не проверено.
CONV_K = 1.00
CONV_BETA = 0.077
CONV_CACHE_P10 = 1.37
CONV_Q_MIN = 1_000                # меньше — шум выборки; поток ниже берётся как этот
CONV_Q_DEFAULT = 10_000           # пара без известного потока — как типичная пара США


def pair_conv(market_pax_month, explicit=None) -> float:
    """Средний чек к минимуму на паре: заданный человеком — всем парам,
    иначе по потоку пары (плавно). Нет потока — как типичная пара."""
    if explicit is not None:
        return float(explicit)
    q = max(float(market_pax_month or CONV_Q_DEFAULT), CONV_Q_MIN)
    return round(CONV_K * q ** CONV_BETA / CONV_CACHE_P10, 3)


def conv_text(dec=",") -> str:
    """Подпись допущения: одна строка на все отчёты."""
    f = lambda q: f"{pair_conv(q):.2f}".replace(".", dec)          # noqa: E731
    return (f"по потоку пары: 5 тыс. пасс./мес × {f(5_000)}, 20 тыс. × {f(20_000)}, "
            f"80 тыс. × {f(80_000)}, 300 тыс. × {f(300_000)}")


# Если борт на плече поднимает меньше этой доли кресел, пара считается
# недоступной по дальности: такой рейс — не рейс сети, а перегон.
MIN_CAP_SHARE = 0.5


@dataclass
class Leg:
    origin: str                  # ИКАО
    destination: str
    block_h: float
    seats: int
    max_pax: int                 # сколько поднимет на этом плече, ≤ seats
    fixed_eur: float             # на рейс без владения и дистрибуции, при 0 пасс.
    per_pax_eur: float           # добавка на пассажира
    fuel_kg0: float
    fuel_kg_per_pax: float
    fuel_price: float | None     # EUR/кг, взята ядром
    fare_eur: float | None = None
    fare_src: str = ""
    # Рыночная цена отдельно от применённой: применённая — либо заданная
    # человеком, либо рыночная. Так сложенную сеть можно переиграть с
    # другими ценами, не считая ядро заново (витрина, кэш).
    market_fare_eur: float | None = None
    market_fare_src: str = ""
    # Откуда применённая цена: input | market | formula | none. Витрина
    # метит оранжевым всё, что не измерено (formula, none) — оценка не
    # должна выглядеть как наблюдение.
    fare_kind: str = ""
    comp_week: float | None = None   # наблюдённых рейсов конкурентов в неделю
    warnings: list = field(default_factory=list)
    # Статьи рейса той же прямой: {статья: [на рейс, на пассажира]}, без
    # дистрибуции и владения. Сумма — `fixed_eur` и `per_pax_eur`. Нужна
    # отчёту по парку (Ф5): из чего сложена разница типов и живые формулы
    # Excel. У плеч, сложенных до этой версии, пусто — отчёт так и скажет.
    parts: dict = field(default_factory=dict)
    limits: list = field(default_factory=list)  # причины, если не взлетит и без пассажиров


@dataclass
class Pair:
    a: str                        # коды, как задал пользователь
    b: str
    a_icao: str = ""
    b_icao: str = ""
    ca: str = ""
    cb: str = ""
    dist_km: float = 0.0
    status: str = "ok"            # ok | rights | airspace | range | error
    reasons: list = field(default_factory=list)
    legs: list = field(default_factory=list)
    via: list = field(default_factory=list)     # точки обхода a→b, (lat, lon)
    detour_km: float = 0.0                       # лишние километры обхода
    market_pax_month: float | None = None
    market_src: str = ""
    # Ярус применённого потока: input | published | adsb | model | none.
    market_kind: str = ""
    # Оценка потока по наблюдённым рейсам — отдельно от применённой, по
    # той же причине, что рыночная цена у плеча.
    market_est_pax: float | None = None
    market_est_src: str = ""
    # Опубликованный поток (домен `traffic`, решение 195) — выше оценки.
    market_pub_pax: float | None = None
    market_pub_src: str = ""
    # Поток по модели населения (решение 214) — нижний ярус, только где
    # нет ни статистики, ни наблюдённых рейсов.
    market_model_pax: float | None = None
    market_model_src: str = ""
    market_model_calc: dict = field(default_factory=dict)   # шаги формулы (решение 218)

    @property
    def key(self) -> str:
        return f"{self.a}-{self.b}"

    @property
    def priced(self) -> bool:
        return bool(self.legs) and all(l.fare_eur for l in self.legs)


@dataclass
class Fleet:
    """Свойства парка, прочитанные из разбора ядра, а не из кода."""
    aircraft: str
    lease_eur_month: float
    lease_prov: str
    util_h_month: float
    util_prov: str
    # ТОиР двумя частями — с чем сложены плечи (решение 194). Поле сети
    # меняет их без пересборки: ТОиР не зависит от пассажиров, и разница
    # «час × блок + цикл» ложится в постоянную часть рейса.
    maint_fh: float | None = None
    maint_fc: float | None = None
    maint_prov: str = "default"
    # Экипаж — так же двумя частями; в сети не правится, но отчёт по
    # парку показывает его формулой (Ф5).
    crew_fh: float | None = None
    crew_fc: float | None = None
    crew_prov: str = "default"
    market_lease: dict | None = None


# Статьи рейса, которые раскладываются на постоянную часть и добавку на
# пассажира. Дистрибуция — доля выручки, владение — за борт в месяц: обе
# считаются сетью отдельно.
LEG_PARTS = ("fuel", "enroute", "terminal", "airport_charges", "ground_handling",
             "maintenance", "crew")


# ── вспомогательное ─────────────────────────────────────────────────────

def _step(res, node: str):
    for s in getattr(res, "trace", None) or []:
        if getattr(s, "node", None) == node:
            return s
    return None


def _base_cost(res) -> float:
    """Сумма статей без дистрибуции: дистрибуция — доля выручки, и в сети
    она считается от фактического тарифа, а не от безубыточного."""
    return res.cost_total - res.cost.get("distribution", 0.0)


def _lookup(d: dict | None, a: str, b: str, *, directional: bool):
    if not d:
        return None
    for k in ((f"{a}-{b}",) if directional else (f"{a}-{b}", f"{b}-{a}")):
        if k in d:
            return d[k]
    return None


def _row(row, name, default=None):
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return default


# Глубина покупки словами: «d31_60» в строке источника читается как код,
# а это вопрос «за сколько дней до вылета куплен билет».
BAND_RU = {"d00_07": "за 0–7 дней до вылета", "d08_14": "за 8–14 дней до вылета",
           "d15_30": "за 15–30 дней до вылета", "d31_60": "за 31–60 дней до вылета",
           "d61_120": "за 61–120 дней до вылета", "d121_": "больше чем за 120 дней"}
FARE_PUBLISHER = "Aviasales Data API (Travelpayouts)"


def market_fare(store, o_icao: str, d_icao: str, as_of, bands=FARE_BANDS):
    """Медиана дневных минимумов, прямые рейсы. Только евро: пересчёт
    валюты здесь не делается, и чужая валюта — пропуск с причиной, а не
    число под евровой подписью (решение 144)."""
    skipped = []
    for band in bands:
        row = store.get("market_fare", f"{o_icao}-{d_icao}/{band}/direct", as_of)
        if row is None:
            continue
        cur = (_row(row, "currency") or _row(row, "unit") or "").upper()
        if cur != "EUR":
            skipped.append(f"{band}: {cur or 'валюта не указана'}")
            continue
        n = ""
        try:
            import json
            n = json.loads(_row(row, "value_text") or "{}").get("n_days", "")
        except ValueError:
            pass
        return float(row["value"]), (f"{FARE_PUBLISHER}: медиана дневных минимумов, прямые, "
                                     f"покупка {BAND_RU.get(band, band)}, дат {n}")
    if skipped:
        return None, "есть только в другой валюте: " + "; ".join(skipped)
    return None, (f"наблюдений цены нет: сбор {FARE_PUBLISHER} по паре не запускался "
                  f"или дат меньше порога")


def observed_frequency(store, as_of) -> tuple[dict, int]:
    """Наблюдённые рейсы по направлениям в неделю и окно наблюдения, сут.

    Домен `observed`, ключи `frequency/<ИКАО>-<ИКАО>/<дата>` со счётом за
    сутки. Окно — от первой до последней даты по всем парам: дни без
    рейса на паре не имеют ключа, и делить на число ключей пары значило
    бы считать частоту только по дням, когда летали.
    """
    from .store import Store

    # Хранилище процесса сети переживает запросы. Места гостей и другие
    # реализации Store сохраняют свой обычный путь чтения.
    cache_key = None
    if isinstance(store, Store):
        as_of = str(as_of or date.today())
        cache_key = (as_of, store._version())
        cached = getattr(store, "_observed_frequency", None)
        if cached is not None and cached[0] == cache_key:
            return cached[1]
        rows = store.current("observed", as_of, prefixes=("frequency/",))
    else:
        rows = store.current("observed", as_of) if hasattr(store, "current") else {}
    counts: dict[str, float] = {}
    dates = set()
    for key, row in rows.items():
        if not key.startswith("frequency/"):
            continue
        _, pair, day = key.split("/", 2)
        counts[pair] = counts.get(pair, 0.0) + float(row["value"] or 0)
        dates.add(day[:10])
    result = ({}, 0)
    if dates:
        d0, d1 = date.fromisoformat(min(dates)), date.fromisoformat(max(dates))
        window = (d1 - d0).days + 1
        result = ({k: v / window * 7 for k, v in counts.items()}, window)
    if cache_key is not None:
        store._observed_frequency = (cache_key, result)
    return result


# ── формирование сети ───────────────────────────────────────────────────

def _leg(econ, store, o, d, *, aircraft, as_of, month, overrides, operator, via=None,
         seats=None, aircraft_age=None):
    kw = dict(aircraft=aircraft, as_of=as_of, month=month, overrides=overrides,
              operator=operator, util_mode="marginal", _trade=False, via=via,
              _ctx_scope=False)
    if aircraft_age is not None:
        kw["aircraft_age"] = aircraft_age
    if seats:
        # Своя компоновка (кресел рейсом) — как положение «своя» на маршруте.
        kw["seats"] = int(seats)
    r_full = econ(store, o, d, load_factor=1.0, **kw)
    seats = int(r_full.inputs["seats"])
    samples = {seats: r_full}

    def at_pax(pax):
        if pax not in samples:
            samples[pax] = econ(store, o, d, load_factor=pax / seats, **kw)
        return samples[pax]

    p_hi, r1 = seats, r_full
    cap = r_full.max_pax
    if not r_full.feasible or (cap is not None and cap < seats):
        # В оценке ядра max_pax используется топливо при текущей загрузке.
        # При меньшей загрузке могут влезть и топливо, и дополнительные пассажиры.
        high = seats - 1
        p_hi = max(0, min(high, int(cap))) if cap is not None else 0
        r1 = at_pax(p_hi)
        if not r1.feasible:
            high = p_hi - 1 if p_hi > 0 else high
            p_hi, r1 = 0, at_pax(0)
        if not r1.feasible:
            limits = (getattr(r1, "feasibility", None) or {}).get("limits", [])
            return Leg(o, d, r1.block_h, seats, 0, 0, 0, r1.fuel_kg, 0, None,
                       warnings=list(r1.warnings), limits=limits), r1
        while high > p_hi:
            if r1.max_pax is not None:
                high = min(high, int(r1.max_pax))
            if high <= p_hi:
                break
            candidate = (p_hi + high + 1) // 2
            result = at_pax(candidate)
            if result.feasible:
                p_hi, r1 = candidate, result
            else:
                high = candidate - 1
    if p_hi == 0:
        return Leg(o, d, r1.block_h, seats, 0, 0, 0, r1.fuel_kg, 0, None,
                   warnings=list(r1.warnings)), r1
    p_mid = p_hi // 2
    r2 = at_pax(p_mid)
    p1, p2 = float(r1.inputs["pax"]), float(r2.inputs["pax"])
    span = p1 - p2
    if span <= 0:
        raise ValueError(f"{o}→{d}: ядро вернуло одинаковую загрузку для двух расчётов")
    b1, b2 = _base_cost(r1), _base_cost(r2)
    v = (b1 - b2) / span
    fpp = (r1.fuel_kg - r2.fuel_kg) / span
    parts = {}
    for k in LEG_PARTS:
        c1, c2 = float(r1.cost.get(k, 0.0)), float(r2.cost.get(k, 0.0))
        pp = (c1 - c2) / span
        parts[k] = [c1 - pp * p1, pp]
    # Статьи вне списка (новая статья ядра) — одной строкой «прочее», чтобы
    # сумма статей всегда сходилась с рейсом.
    rest_v = v - sum(c[1] for c in parts.values())
    rest_1 = b1 - sum(c[0] + c[1] * p1 for c in parts.values())
    if abs(rest_1) > 0.5 or abs(rest_v) > 1e-3:
        parts["other"] = [rest_1 - rest_v * p1, rest_v]
    price = (r1.cost.get("fuel", 0.0) / r1.fuel_kg) if r1.fuel_kg else None
    warn = list(dict.fromkeys(r1.warnings))
    # Третья точка: линейность — свойство статей, но ступени тарифов (полосы
    # массы, минимумы) могут её сломать. Расхождение — оговорка у плеча.
    p_check = (3 * p_hi + 2) // 4
    if p_mid < p_check < p_hi:
        r3 = at_pax(p_check)
        p3, b3 = float(r3.inputs["pax"]), _base_cost(r3)
        pred = b1 - v * (p1 - p3)
        if b1 and abs(b3 - pred) > 0.01 * abs(b3):
            warn.append(f"{o}→{d}: стоимость рейса нелинейна по пассажирам "
                        f"({b3:,.0f} против {pred:,.0f} по прямой) — "
                        f"ступень тарифа; сеть считает по прямой")
    return Leg(o, d, r1.block_h, seats, p_hi, b1 - v * p1, v,
               r1.fuel_kg - fpp * p1, fpp, price, warnings=warn, parts=parts), r1


def _season_masks(store, icao, as_of):
    """Месяц в ядре меняет только правила аэропортовых сборов.

    Оставляем условие месяца отдельно от остальных условий каждого правила.
    Все остальные условия проверит само ядро на конкретном рейсе.
    """
    from .charges import load_rules

    masks = set()
    for rule in load_rules(store, icao, as_of):
        if "month" in rule.when:
            test = replace(rule, when={"month": rule.when["month"]})
            masks.add(tuple(test.matches({"month": m}) for m in range(1, 13)))
    return masks


def _annual_leg(econ, store, o, d, masks, **kw):
    """Стоимость рейса при равномерном недельном расписании за типовой год.

    Группируем месяцы с одинаковым набором сезонных правил на обоих концах.
    Линейные коэффициенты взвешиваем до поиска порога безубыточности.
    """
    groups = {}
    for month, days in enumerate(MONTH_DAYS, 1):
        key = tuple(mask[month - 1] for mask in masks)
        group = groups.setdefault(key, [month, 0.0])
        group[1] += days
    seasons = [(_leg(econ, store, o, d, month=month, **kw)[0], days)
               for month, days in groups.values()]
    first = seasons[0][0]
    if len(seasons) == 1:
        return first

    def mean(value):
        return math.fsum(value(leg) * days for leg, days in seasons) / sum(MONTH_DAYS)

    parts = {k: [mean(lambda leg: leg.parts.get(k, (0, 0))[i]) for i in (0, 1)]
             for k in sorted({k for leg, _ in seasons for k in leg.parts})}
    return replace(first, fixed_eur=mean(lambda leg: leg.fixed_eur),
                   per_pax_eur=mean(lambda leg: leg.per_pax_eur), parts=parts,
                   warnings=list(dict.fromkeys(w for leg, _ in seasons for w in leg.warnings)))


def fleet_from_core(econ, store, o, d, *, aircraft, as_of, month, overrides,
                    operator, seats=None, aircraft_age=None) -> Fleet:
    """Ставка лизинга и типовой налёт — из разбора ядра в режиме «типовой
    по флоту», с их происхождением. Сеть не заводит своих констант."""
    r = econ(store, o, d, aircraft=aircraft, as_of=as_of, month=month,
             overrides=overrides, operator=operator, load_factor=0.8,
             util_mode="fleet_average", _trade=False, _ctx_scope=False,
             **({"aircraft_age": aircraft_age} if aircraft_age is not None else {}),
             **({"seats": int(seats)} if seats else {}))
    lease, util = _step(r, "d_fleet"), _step(r, "v_util")
    if lease is None or util is None:
        raise RuntimeError("в разборе ядра нет шагов d_fleet / v_util — "
                           "сеть не может прочесть ставку и налёт")
    fl = (getattr(r, "inputs", None) or {}).get("fleet") or {}
    pv = fl.get("prov") or {}
    return Fleet(r.aircraft, float(lease.value), lease.prov,
                 float(util.value), util.prov,
                 fl.get("maint_eur_per_fh"), fl.get("maint_eur_per_fc"),
                 pv.get("maint_eur_per_fh", "default"),
                 fl.get("crew_eur_per_fh"), fl.get("crew_eur_per_fc"),
                 pv.get("crew_eur_per_fh", "default"), fl.get("lease_observation"))


def form_network(store, airports, *, base: str, aircraft: str, as_of=None,
                 month=None, overrides=None, operator="*",
                 user_fares=None, user_market=None, fare_bands=FARE_BANDS,
                 closures=None, econ=None, crossing_fn=None, airport_fn=None,
                 gc_nm=None, world_zones=None, detour_fn=None,
                 leg_cache: dict | None = None, detour_cache: dict | None = None,
                 progress=None, seats=None, aircraft_age=None, hub_only=False, annual=False) -> list[Pair]:
    """Пары выбранных аэропортов с причиной, почему пара в сети или нет.

    При `hub_only` формируются только пары, в которых есть база.
    `leg_cache` и `detour_cache` — словари вызывающего: плечо и обход
    зависят только от концов, типа, даты, месяца и переопределений, и
    добавленный к сети седьмой аэропорт не должен пересчитывать шесть
    прежних. `progress(done, total, key)` зовётся после каждой пары."""
    if econ is None or airport_fn is None or gc_nm is None:
        from . import econ as _e
        econ = econ or _e.route_economics
        airport_fn = airport_fn or _e._airport
        gc_nm = gc_nm or _e.great_circle_nm
    if crossing_fn is None:
        from .airspace import crossing as crossing_fn
    if closures is None:
        closures = load_closures()
    if detour_fn is None:
        from .detour import detour as detour_fn
    as_of = str(as_of or date.today())
    if world_zones is None:
        world_zones = load_world()
    no_world = not world_zones

    if annual:
        # Для потока берём доступное среднее последних 12 месяцев, без фильтра ноября и т.п.
        month = None
    # Штатное ядро само взвешивает начисления и оценки при month=None.
    # Внешние функции расчёта могут требовать конкретный месяц.
    from .econ import route_economics
    split_seasons = annual and getattr(econ, "func", econ) is not route_economics
    seasons = {}
    codes = [c.strip().upper() for c in airports if c.strip()]
    base = base.strip().upper()
    if base not in codes:
        codes.insert(0, base)
    codes = list(dict.fromkeys(codes))
    info = {c: airport_fn(store, c, as_of) for c in codes}
    carrier = info[base]["country"]
    comp, _window = observed_frequency(store, as_of)

    pairs = []
    todo = [(base, code) for code in codes if code != base] if hub_only else list(combinations(codes, 2))
    ov_key = tuple(sorted((k, str(v)) for k, v in (overrides or {}).items()))
    for n_done, (x, y) in enumerate(todo, 1):
        if progress and n_done > 1:
            progress(n_done - 1, len(todo), f"{todo[n_done - 2][0]}-{todo[n_done - 2][1]}")
        ax, ay = info[x], info[y]
        nm = gc_nm(ax["lat"], ax["lon"], ay["lat"], ay["lon"])
        p = Pair(x, y, ax["icao"], ay["icao"], ax["country"], ay["country"],
                 dist_km=nm * 1.852)
        v = pair_rights(carrier, p.ca, p.cb, as_of, closures)
        if not v.ok:
            p.status, p.reasons = "rights", v.reasons
            pairs.append(p)
            continue
        zones = dict(crossing_fn(ax["lat"], ax["lon"], ay["lat"], ay["lon"], nm).zones)
        shut = closed_zones(carrier, zones, as_of, closures)
        if shut:
            # Прямая идёт через закрытое небо — строится обход (решение 158).
            # Без мировых границ обход не построить: пара уходит с причиной,
            # а не считается по прямой.
            if no_world:
                p.status = "airspace"
                p.reasons = shut + [{"kind": "no_detour", "missing_boundaries": True, "text":
                                     "нет файла границ data/geo/zones_world.json — "
                                     "fca refresh --only fir_world"}]
                pairs.append(p)
                continue
            dkey = (carrier, ax["icao"], ay["icao"], as_of,
                    ax["lat"], ax["lon"], ay["lat"], ay["lon"], tuple(shut_zone["text"] for shut_zone in shut))
            dt = detour_cache.get(dkey) if detour_cache is not None else None
            if dt is None:
                dt = detour_fn((ax["lat"], ax["lon"]), (ay["lat"], ay["lon"]),
                               closed_polygons(carrier, as_of, closures, world_zones))
                if detour_cache is not None:
                    detour_cache[dkey] = dt
            if not dt.found:
                p.status = "airspace"
                p.reasons = shut + [{"kind": "no_detour", "text": w} for w in dt.warnings]
                pairs.append(p)
                continue
            p.via = [tuple(w) for w in dt.waypoints[1:-1]]
            p.detour_km = dt.extra_km
            p.reasons = [{"kind": "detour", "text":
                          f"обход {', '.join(dt.avoided)}: +{dt.extra_km:,.0f} км "
                          f"(+{dt.extra_share * 100:.1f}%) через {len(p.via)} т."}]
            p.reasons += [{"kind": "detour_warning", "text": w} for w in dt.warnings]
        try:
            for o, d in ((x, y), (y, x)):
                via = p.via if (o, d) == (x, y) else list(reversed(p.via))
                lkey = (o, d, tuple(via), aircraft, as_of, "year" if annual else month,
                        operator, ov_key, seats, aircraft_age)
                leg = leg_cache.get(lkey) if leg_cache is not None else None
                if leg is None:
                    args = dict(aircraft=aircraft, as_of=as_of, overrides=overrides,
                                operator=operator, via=via or None, seats=seats, aircraft_age=aircraft_age)
                    if split_seasons:
                        for code in (o, d):
                            if code not in seasons:
                                seasons[code] = _season_masks(store, info[code]["icao"], as_of)
                        leg = _annual_leg(econ, store, o, d, seasons[o] | seasons[d], **args)
                    else:
                        leg, _ = _leg(econ, store, o, d, month=month, **args)
                    if leg_cache is not None:
                        leg_cache[lkey] = leg
                leg = copy.deepcopy(leg)          # своё у каждой сети: цены накладываются
                oi, di = info[o]["icao"], info[d]["icao"]
                leg.market_fare_eur, leg.market_fare_src = market_fare(store, oi, di, as_of,
                                                                       fare_bands)
                if leg.market_fare_eur is None:
                    # Наблюдений нет — цена по формуле из наших же наблюдений
                    # (решение 212): пара не выпадает, а подпись говорит, что это оценка.
                    from .fare_model import estimate
                    est, esrc = estimate(store, oi, di, p.dist_km, as_of)
                    if est is not None:
                        leg.market_fare_eur, leg.market_fare_src = est, esrc
                leg.comp_week = comp.get(f"{oi}-{di}") if comp else None
                p.legs.append(leg)
        except (ArithmeticError, KeyError, ValueError, RuntimeError) as exc:
            p.status = "error"
            p.reasons.append({"kind": "error", "text": f"{o}→{d}: {exc}"})
            pairs.append(p)
            continue
        worst = min(p.legs, key=lambda l: (l.max_pax / l.seats if l.seats else 0, not l.limits))
        if worst.limits:
            p.status = "range"
            p.reasons.extend({"kind": "range", "text":
                              f"{worst.origin}→{worst.destination}: {limit['text']}"}
                             for limit in worst.limits)
        elif worst.max_pax < MIN_CAP_SHARE * worst.seats:
            p.status = "range"
            p.reasons = p.reasons + [{"kind": "range", "text":
                          f"{worst.origin}→{worst.destination}: поднимет {worst.max_pax} "
                          f"из {worst.seats} кресел — меньше половины"}]
        elif worst.max_pax < worst.seats:
            p.reasons = p.reasons + [{"kind": "range_partial", "text":
                          f"{worst.origin}→{worst.destination}: не больше "
                          f"{worst.max_pax} пассажиров из {worst.seats}"}]
        try:
            from .traffic import published
            pub = published(store, p.a_icao, p.b_icao, as_of, month)
        except Exception:                                  # noqa: BLE001
            pub = None
        if pub:
            p.market_pub_pax, p.market_pub_src = pub["pax_month"], pub["src"]
        c = sum((l.comp_week or 0.0) for l in p.legs) if comp else 0.0
        # Ноль наблюдённых рейсов — не «рынок пуст», а «не видели»: такая
        # оценка давала поток 0 и закрывала дорогу модели (нижнему ярусу).
        if c > 0:
            try:
                from .traffic import obs_seats
                observed_seats, why = obs_seats(store, p.a_icao, p.b_icao, as_of)
            except Exception:                              # noqa: BLE001
                observed_seats, why = None, ""
            p.market_est_pax = c * WEEKS_PER_MONTH * (observed_seats or MARKET_SEATS) * MARKET_LF
            p.market_est_src = (f"оценка: наблюдённые рейсы × "
                                f"{why or str(MARKET_SEATS) + ' кресел (типы не известны)'} × "
                                f"загрузка {MARKET_LF:.2f}")
        if p.market_pub_pax is None and p.market_est_pax is None:
            try:
                from .traffic_model import estimate_detail as _model
                pax, why, calc = _model(store, p.a_icao, p.b_icao, p.dist_km, as_of)
            except Exception as exc:                       # noqa: BLE001
                pax, why, calc = None, f"модель потока не посчиталась: {exc}", {}
            if pax is not None:
                p.market_model_pax, p.market_model_src = pax, why
                p.market_model_calc = calc
            else:
                p.market_model_src = why
        pairs.append(p)
    if progress:
        progress(len(todo), len(todo), "")
    apply_inputs(pairs, user_fares, user_market)
    return pairs


def apply_inputs(pairs: list[Pair], user_fares=None, user_market=None) -> list[Pair]:
    """Наложить заданные человеком цены и потоки на сложенную сеть.

    Отделено от `form_network`, потому что складывать сеть — это вызовы
    ядра на каждое плечо (секунды), а цены и потоки — ввод, который
    человек меняет чаще, чем состав аэропортов. Повторный вызов с другими
    вводами переписывает прежние: функция идемпотентна."""
    for p in pairs:
        for leg in p.legs:
            o, d = leg.origin, leg.destination
            given = _lookup(user_fares, o, d, directional=True)
            if given is None:
                given = _lookup(user_fares, o, d, directional=False)
            if given is not None:
                leg.fare_eur, leg.fare_src = float(given), "задано"
                leg.fare_kind = "input"
            else:
                leg.fare_eur, leg.fare_src = leg.market_fare_eur, leg.market_fare_src
                leg.fare_kind = ("none" if leg.fare_eur is None else
                                 "formula" if (leg.fare_src or "").startswith("оценка по формуле")
                                 else "market")
        given = _lookup(user_market, p.a, p.b, directional=False)
        if given is not None:
            p.market_pax_month, p.market_src = float(given), "задано"
            p.market_kind = "input"
        elif p.market_pub_pax is not None:
            p.market_pax_month, p.market_src = p.market_pub_pax, p.market_pub_src
            p.market_kind = "published"
        elif p.market_est_pax is not None:
            p.market_pax_month, p.market_src = p.market_est_pax, p.market_est_src
            p.market_kind = "adsb"
        elif p.market_model_pax is not None:
            p.market_pax_month, p.market_src = p.market_model_pax, p.market_model_src
            p.market_kind = "model"
        else:
            p.market_pax_month = None
            p.market_kind = "none"
            p.market_src = ("источника нет: в статистике пары нет, рейсов по паре не "
                            "наблюдали (ADS-B), поток не задан"
                            + (f"; {p.market_model_src}" if p.market_model_src else "")
                            + " — впишите своё число")
    return pairs


# ── симуляция ───────────────────────────────────────────────────────────

@dataclass
class PairResult:
    key: str
    freq_week: int
    seats_month: float
    pax_month: float
    revenue_month: float
    contribution_month: float      # вклад в парк: выручка минус свои рейсы, при lf_ref
    lf_own: float | None           # загрузка, при которой пара окупает свои рейсы (без парка)
    market_pax_month: float | None
    need_share: float | None
    freq_share: float | None
    s_share: float | None
    comp_week: float | None
    fare_conv: float = 1.0         # средний чек к минимуму, применённый к паре
    # pax_month is demand at network break-even, not the selected plan's traffic.
    carried_month: float = 0.0


@dataclass
class NetResult:
    fleet: int
    aircraft: str
    lease_eur_month: float
    lease_prov: str
    util_h_month: float
    util_prov: str
    hours_used: float
    lf_ref: float
    fare_mult: float
    fare_conv: float | None        # заданный человеком; None — по потоку пары (решение 210)
    alpha: float
    breakeven_lf: float | None
    profit_at_ref: float
    fare_mult_breakeven: float | None
    lease_breakeven: float | None
    fuel_price_now: float | None
    fuel_price_breakeven: float | None
    pairs: list = field(default_factory=list)
    excluded: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    # Оговорки ядра по плечам: тарифов нет, сборы по параметрике, ступени.
    # Отдельно от оговорок сети — у них разный адресат (решение 76).
    core_warnings: list = field(default_factory=list)
    maint_fh: float | None = None
    maint_fc: float | None = None
    maint_prov: str = "default"
    util_note: str = ""
    crews_per_ac: float | None = None   # экипажей по два пилота на борт при налёте сети
    pilot_h: float | None = None
    net_kind: str | None = None
    util_shares: dict | None = None


def _shift(leg: Leg, d: float) -> Leg:
    out = copy.copy(leg)
    out.fixed_eur = leg.fixed_eur + d
    if leg.parts.get("maintenance"):
        out.parts = {**leg.parts, "maintenance": [leg.parts["maintenance"][0] + d,
                                                  leg.parts["maintenance"][1]]}
    return out


def _pax(leg: Leg, lf: float) -> float:
    return min(lf * leg.seats, leg.max_pax)


def _net_rev(leg: Leg, k: float) -> float:
    return leg.fare_eur * k * (1 - DIST_RATE)


def _demand_pax(pair, freq, max_lf, demand):
    """Passengers per leg for a picked round trip, matching picksolve.choices."""
    share, limit = demand
    if not (0 < share <= 1 and 0 < limit <= 1000):
        raise ValueError("проверьте ограничения спроса")
    if pair.market_pax_month is None:
        raise ValueError(f"{pair.key} — нет данных о пассажиропотоке")
    observations = [leg.comp_week for leg in pair.legs if leg.comp_week is not None]
    competition = sum(observations) / len(observations) if observations else 0
    share = min(share, freq / (freq + competition))
    return min(limit, pair.market_pax_month * share / (2 * freq * WEEKS_PER_MONTH),
               *(_pax(leg, max_lf) for leg in pair.legs))


def _profit(flown, fleet_n, lease, lf, k, dfuel=0.0, cv=None, sold=None) -> float:
    """`k` — множитель к рыночной цене; `cv` — средний чек к минимуму по парам."""
    total = -fleet_n * lease
    for p, f in flown:
        m = f * WEEKS_PER_MONTH
        kp = k * (cv.get(p.key, 1.0) if cv else 1.0)
        for l in p.legs:
            pax = sold[p.key] if sold is not None else _pax(l, lf)
            fuel = l.fuel_kg0 + l.fuel_kg_per_pax * pax
            total += m * (pax * (_net_rev(l, kp) - l.per_pax_eur) - l.fixed_eur - dfuel * fuel)
    return total


def _bisect(fn, lo, hi, it=80):
    flo, fhi = fn(lo), fn(hi)
    if flo * fhi > 0:
        return None
    for _ in range(it):
        mid = (lo + hi) / 2
        fm = fn(mid)
        if (fm > 0) == (fhi > 0):
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def simulate(pairs: list[Pair], *, fleet: Fleet, fleet_n: int, freq=None,
             util_h_month=None, lease_eur_month=None, fare_mult=1.0,
             fare_conv=None, lf_ref=0.80, alpha=ALPHA,
             maint_fh=None, maint_fc=None, net_kind=None,
             window_h=None, turn_min=netutil.TURN_MIN,
             pilot_h=netutil.PILOT_H_YEAR, base=None, annual=False, demand=None) -> NetResult:
    if fleet_n < 1:
        raise ValueError("бортов меньше одного")
    warnings = []
    # ТОиР из поля сети: разница к ставке, с которой сложены плечи, —
    # в постоянную часть каждого рейса. Пары меняются на месте: витрина
    # передаёт сюда копию из кэша, командная строка — свежий состав.
    m_fh = fleet.maint_fh if maint_fh is None else float(maint_fh)
    m_fc = fleet.maint_fc if maint_fc is None else float(maint_fc)
    m_prov = fleet.maint_prov if maint_fh is None and maint_fc is None else "input"
    if (maint_fh is not None or maint_fc is not None) and fleet.maint_fh is None:
        raise ValueError("ставка ТОиР плеч неизвестна — состав сложен старой версией; "
                         "пересчитайте сеть")
    if m_prov == "input":
        for p in pairs:
            p.legs = [_shift(l, (m_fh - fleet.maint_fh) * l.block_h + (m_fc - fleet.maint_fc))
                      for l in p.legs]
    lease = float(lease_eur_month if lease_eur_month is not None else fleet.lease_eur_month)
    lease_prov = "input" if lease_eur_month is not None else fleet.lease_prov
    util_prov, util_note, nu = "input", "задан человеком", None
    if util_h_month is not None:
        util = float(util_h_month)

    excluded = [p for p in pairs if p.status != "ok"]
    ok = [p for p in pairs if p.status == "ok"]
    for p in ok:
        if not p.priced:
            excluded.append(p)
            p.reasons = [r for r in p.reasons if r.get("kind") != "no_fare"]
            p.reasons = p.reasons + [{"kind": "no_fare", "text": "нет цены: " + "; ".join(
                f"{l.origin}→{l.destination} — {l.fare_src}" for l in p.legs if not l.fare_eur)
                + " — задайте --fare"}]
    live = [p for p in ok if p.priced]
    if not live:
        raise ValueError("в сети не осталось ни одной пары с ценой и правом летать")

    rt_h = {p.key: sum(l.block_h for l in p.legs) for p in live}
    # Окно базы: задано человеком — его; иначе 18 ч калибровки, суженное ночным
    # запретом базы из справочника (night.py, шаг 4 плана network-calc).
    from . import night as _night
    win_note = None
    if base and len(str(base)) != 4:      # ИАТА из командной строки: база — общий конец пар
        from collections import Counter
        ends = Counter(x for p in live for x in (p.a, p.b))
        base = ends.most_common(1)[0][0] if ends else None
    if window_h is None:
        window_h, win_note = _night.base_window(base, netutil.WINDOW_H) if base else (netutil.WINDOW_H, None)
    if util_h_month is None:
        # Налёт из плеч сети (план network-calc): пиковый день по окну базы × годовой
        # коэффициент типа сети, откалиброванный по Form 41 T-2. Вес плеча — заданная
        # частота пары, у пар без частоты — один.
        wl = []
        for p in live:
            f = _lookup(freq, p.a, p.b, directional=False) if freq else None
            wl += [(l.block_h, float(f) if f else 1.0) for l in p.legs if f != 0]
        nu = netutil.network_util(wl or [(l.block_h, 1.0) for p in live for l in p.legs],
                                  net_kind, window_h, turn_min)
        util, util_prov, util_note = nu.h_month, "derived", nu.note + (f"; {win_note}" if win_note else "")
    # Заданные частоты закреплены; пары без своей частоты делят оставшиеся
    # часы парка поровну (решение 221). Ноль — пара выключена человеком.
    # Прежде пара без частоты при любой заданной молча выпадала из сети.
    f_of, rest = {}, []
    for p in live:
        f = _lookup(freq, p.a, p.b, directional=False) if freq else None
        if f is None:
            rest.append(p)
        else:
            f_of[p.key] = max(0, int(f))
    off = [k for k, f in f_of.items() if f == 0]
    if off:
        warnings.append("частота 0 — пары выключены: " + ", ".join(off))
    if rest:
        H = fleet_n * util - sum(f * WEEKS_PER_MONTH * rt_h[k] for k, f in f_of.items())
        f_eq = int(max(H, 0) // (WEEKS_PER_MONTH * sum(rt_h[p.key] for p in rest)))
        if f_eq < 1 and not f_of:
            if annual:
                raise ValueError(
                    f"Парк из {fleet_n} ВС при налёте {12 * util:.0f} ч/год на борт не обеспечит "
                    f"еженедельный оборот на каждой из {len(live)} линий. "
                    f"Задайте частоты вручную или увеличьте парк.")
            raise ValueError(
                f"{fleet_n} бортов при налёте {util:.0f} ч/мес не хватает даже на "
                f"рейс в неделю на каждой из {len(live)} пар — задайте частоты "
                f"вручную (--freq) или увеличьте парк")
        for p in rest:
            f_of[p.key] = f_eq
        if f_of.keys() - {p.key for p in rest}:
            warnings.append(f"частоты без заданных — на остаток часов парка: {f_eq} рейсов "
                            f"в неделю туда-обратно на {len(rest)} парах"
                            + ("" if f_eq else " — часов не осталось, эти пары не летаются"))
        else:
            warnings.append(f"частоты не заданы — разложено поровну: {f_eq} рейсов в "
                            f"неделю туда-обратно на каждой паре, сколько вывозит парк")
    flown = [(p, f_of[p.key]) for p in live if f_of[p.key] > 0]
    if not flown:
        raise ValueError("ни одна пара не летается: заданные частоты нулевые или заняли все "
                         "часы парка — добавьте борты или уменьшите частоты")
    hours = sum(f * WEEKS_PER_MONTH * rt_h[p.key] for p, f in flown)
    if hours > fleet_n * util * 1.0001:
        if annual:
            warnings.append(f"На борт требуется {12 * hours / fleet_n:.0f} ч/год при лимите "
                            f"{12 * util:.0f} ч/год. Увеличьте парк или сократите частоты.")
        else:
            warnings.append(f"налёт {hours / fleet_n:,.0f} ч/мес на борт выше принятого "
                            f"{util:,.0f}: расписание с такими частотами {fleet_n} бортами "
                            f"не выполнить — либо больше бортов, либо меньше рейсов")

    cv = {p.key: pair_conv(p.market_pax_month, fare_conv) for p, _ in flown}
    be_lf = _bisect(lambda x: _profit(flown, fleet_n, lease, x, fare_mult, cv=cv), 0.0, 1.0)
    # The break-even load remains a theoretical uniform threshold. Realised
    # revenue, fuel and price thresholds use the individual line loads.
    sold = ({p.key: _demand_pax(p, f, lf_ref, demand) for p, f in flown}
            if demand is not None else None)

    def carried(p, leg):
        return sold[p.key] if sold is not None else _pax(leg, lf_ref)

    if sold is not None:
        lf_ref = (sum(f * len(p.legs) * sold[p.key] for p, f in flown)
                  / sum(f * sum(leg.seats for leg in p.legs) for p, f in flown))
    pr_ref = _profit(flown, fleet_n, lease, lf_ref, fare_mult, cv=cv, sold=sold)
    be_k = _bisect(lambda k: _profit(flown, fleet_n, lease, lf_ref, k, cv=cv, sold=sold), 0.0, 20.0)
    be_lease = lease + pr_ref / fleet_n
    fuel_kg = sum(f * WEEKS_PER_MONTH * (l.fuel_kg0 + l.fuel_kg_per_pax * carried(p, l))
                  for p, f in flown for l in p.legs)
    cost_fuel = sum(f * WEEKS_PER_MONTH * (l.fuel_kg0 + l.fuel_kg_per_pax * carried(p, l))
                    * (l.fuel_price or 0.0) for p, f in flown for l in p.legs)
    p_now = cost_fuel / fuel_kg if fuel_kg else None
    p_be = (p_now + pr_ref / fuel_kg) if (p_now is not None and fuel_kg) else None

    lf_need = be_lf if be_lf is not None else None
    out_pairs = []
    for p, f in flown:
        m = f * WEEKS_PER_MONTH
        pax = sum((_pax(l, lf_need) if lf_need is not None else carried(p, l)) * m for l in p.legs)
        kp = fare_mult * cv[p.key]
        rev = sum(carried(p, l) * m * _net_rev(l, kp) for l in p.legs)
        contrib = sum(m * (carried(p, l) * (_net_rev(l, kp) - l.per_pax_eur)
                           - l.fixed_eur) for l in p.legs)
        cw = None
        if all(l.comp_week is not None for l in p.legs):
            cw = sum(l.comp_week for l in p.legs) / len(p.legs)
        fs = ss = None
        if cw is not None:
            fs = f / (f + cw) if (f + cw) else None
            ss = f ** alpha / (f ** alpha + cw ** alpha) if (f + cw) else None
        need = (pax / p.market_pax_month) if (p.market_pax_month and lf_need is not None) else None
        # Экономика пары без раскладки лизинга (решение 159): при какой
        # загрузке пара окупает свои рейсы и сколько при расчётной
        # загрузке приносит в парк. Сеть в нуле там, где сумма вкладов
        # равна лизингу парка; делить лизинг по парам нечем и незачем.
        lf_p = _bisect(lambda x: _profit([(p, f)], 0, 0.0, x, fare_mult, cv=cv),
                       0.0, 1.0)
        out_pairs.append(PairResult(p.key, f, sum(l.seats for l in p.legs) * m, pax, rev,
                                    contrib, lf_p, p.market_pax_month, need, fs, ss, cw,
                                    cv[p.key], carried_month=m * sum(carried(p, l) for l in p.legs)))

    est_legs = [f"{l.origin}→{l.destination}" for p, _ in flown for l in p.legs
                if (l.fare_src or "").startswith("оценка по формуле")]
    if est_legs:
        warnings.append(f"цена по формуле, а не по наблюдениям, на {len(est_legs)} плечах "
                        f"({', '.join(est_legs[:6])}{' …' if len(est_legs) > 6 else ''}): "
                        f"рынок по ним не собран — точность см. в подписи цены плеча")
    if fare_conv is None:
        warnings.append(f"средний чек к минимуму — {conv_text()} (подобрано по билетам США, "
                        f"переход от минимума агрегатора — по 13 парам); своё число — в поле "
                        f"«Средний чек к минимальному»")
    elif fare_conv == 1.0:
        warnings.append("медиана дневных минимумов принята за средний чек (--fare-conv 1): "
                        "минимум ниже среднего, выручка занижена на неизвестную величину")
    if any(r.s_share is not None for r in out_pairs):
        warnings.append(f"S-кривая — отраслевое допущение, не измерение: показатель "
                        f"{alpha} условный, конкуренты сложены в одного (это занижает "
                        f"нашу долю при показателе больше 1)")
    if any(p.market_src.startswith("оценка") for p, _ in flown):
        warnings.append("поток на паре — оценка по наблюдённым рейсам; спрос, который "
                        "создаёт новый перевозчик, не учтён — доля считается от "
                        "нынешнего потока")
    warnings.append("третья и четвёртая свободы считаются доступными: двусторонние "
                    "соглашения о воздушном сообщении не проверяются")
    warnings.append("расписание проверено суммой часов и окном базы "
                    f"{window_h:g} ч" + (f" ({win_note})" if win_note else "")
                    + "; время прилётов в другие аэропорты и ночёвки не проверяются")
    far = _night.notes([x for p, _ in flown for x in (p.a, p.b) if x != base])
    if far:
        warnings.append("ночные ограничения в аэропортах сети — проверьте, что рейсы ложатся в дневные часы: "
                        + "; ".join(far[:8]) + (" …" if len(far) > 8 else ""))
    duty = netutil.duty_notes([(f"{l.origin}→{l.destination}", l.block_h) for p, _ in flown
                               for l in p.legs[:1]], window_h, turn_min)
    if duty:
        warnings.append("смены экипажей (EASA, начало 06:00–13:29): " + "; ".join(duty[:6])
                        + (" …" if len(duty) > 6 else ""))
    if any(p.via for p, _ in flown):
        warnings.append("обход закрытого неба — кратчайший по границам зон с зазором "
                        f"{25} км, без структуры трасс и высотных ограничений; "
                        "границы вне Европы — данные сообщества VATSIM, не официальные")
    core = list(dict.fromkeys(w for p, _ in flown for l in p.legs for w in l.warnings))
    unconf = {r["id"]: r for p in pairs for r in p.reasons
              if r.get("certainty") == "reading_unconfirmed"}
    for r in unconf.values():
        warnings.append(f"закрытие {r['id']} записано без сверки с документом — "
                        f"подтвердить: {r.get('confirm_by') or r.get('source')}")

    return NetResult(fleet_n, fleet.aircraft, lease, lease_prov, util, util_prov, hours,
                     lf_ref, fare_mult, fare_conv, alpha, be_lf, pr_ref, be_k,
                     be_lease, p_now, p_be, out_pairs, excluded, warnings, core,
                     m_fh, m_fc, m_prov, util_note,
                     netutil.crews(hours / fleet_n, pilot_h), pilot_h,
                     nu.kind if nu else None, nu.shares if nu else None)


def annual_totals(net: NetResult) -> dict:
    """Годовые объёмы для сети с сезонно взвешенными плечами.

    Ставки и поля старого API остаются в расчёте на средний месяц.
    Пороговые загрузки, доли и множители уже найдены на годовой структуре затрат.
    """
    lease = 12 * net.fleet * net.lease_eur_month
    contribution = 12 * math.fsum(p.contribution_month for p in net.pairs)
    return dict(profit_at_ref=contribution - lease, contribution=contribution,
                fleet_lease=lease, hours_used=12 * net.hours_used,
                util_h=12 * net.util_h_month, seats=12 * math.fsum(p.seats_month for p in net.pairs))


# ── отчёт ───────────────────────────────────────────────────────────────

STATUS_RU = {"rights": "права", "airspace": "небо", "range": "дальность",
             "error": "ошибка", "ok": "нет цены"}


def _pct(x):
    return "—" if x is None else f"{x * 100:.0f}%"


def report(net: NetResult, pairs: list[Pair], *, base: str) -> str:
    L = []
    L.append(f"СЕТЬ  база {base} · {net.aircraft} × {net.fleet}")
    L.append("=" * 78)
    pax_h = "нужно пасс." if net.breakeven_lf is not None else f"пасс.@{net.lf_ref:.0%}"
    L.append(f"{'пара':<10}{'км':>7}{'рейс/нед':>9}{'кресел/мес':>11}{'рейсы в 0':>10}"
             f"{'вклад':>8}{pax_h:>12}{'поток/мес':>11}{'нужно':>7}{'частоты':>8}{'S':>6}")
    for r in net.pairs:
        p = next(x for x in pairs if x.key == r.key)
        L.append(f"{r.key:<10}{p.dist_km:>7,.0f}{r.freq_week:>9}{r.seats_month:>11,.0f}"
                 f"{_pct(r.lf_own) if r.lf_own is not None else '>100%':>10}"
                 f"{r.contribution_month / 1000:>8,.0f}"
                 f"{r.pax_month:>12,.0f}"
                 f"{(f'{r.market_pax_month:,.0f}' if r.market_pax_month else '—'):>11}"
                 f"{_pct(r.need_share):>7}{_pct(r.freq_share):>8}{_pct(r.s_share):>6}")
    L.append("")
    L.append(f"  рейсы в 0 — загрузка, при которой пара окупает свои рейсы, без парка;")
    L.append(f"  вклад — тыс. EUR/мес в лизинг парка при загрузке {net.lf_ref:.0%}; сеть в нуле,")
    L.append(f"  когда сумма вкладов равна лизингу парка ({net.fleet * net.lease_eur_month / 1000:,.0f} тыс.);")
    L.append("  нужно — доля нынешнего потока при безубыточной загрузке сети;")
    L.append("  частоты — наша доля рейсов; S — что даёт S-кривая (допущение)")
    over = [r.key for r in net.pairs if r.need_share is not None and r.need_share > 1]
    if over:
        L.append(f"  больше всего нынешнего потока нужно на: {', '.join(over)} — "
                 f"частоты выше, чем рынок способен заполнить")
    if net.excluded:
        L.append("\nНЕ В СЕТИ")
        for p in net.excluded:
            why = "; ".join(r["text"] for r in p.reasons) or "—"
            L.append(f"  {p.key:<10}{STATUS_RU.get(p.status, p.status):<10}{why}")
    det = [(p, r) for p in pairs if p.status == "ok"
           for r in p.reasons if r["kind"] == "detour"]
    if det:
        L.append("\nС ОБХОДОМ ЗАКРЫТОГО НЕБА")
        for p, r in det:
            L.append(f"  {p.key:<10}{r['text']}")
    partial = [(p, r) for p in pairs if p.status == "ok"
               for r in p.reasons if r["kind"] == "range_partial"]
    if partial:
        L.append("\nОГРАНИЧЕНО ДАЛЬНОСТЬЮ")
        for p, r in partial:
            L.append(f"  {p.key:<10}{r['text']}")

    L.append("\nПАРК")
    L.append(f"  лизинг        {net.lease_eur_month:>12,.0f} EUR/мес на борт   [{net.lease_prov}]")
    L.append(f"  налёт         {net.hours_used / net.fleet:>12,.0f} ч/мес на борт      "
             f"из принятых {net.util_h_month:,.0f} [{net.util_prov}]")
    if net.util_prov == "derived" and net.util_note:
        L.append(f"                {net.util_note}")
    if net.crews_per_ac is not None:
        L.append(f"  экипажи       {net.crews_per_ac:>12.1f} на борт (по два пилота, {net.pilot_h:,.0f} ч "
                 f"пилота в год, без резерва на отпуска и обучение)")
    L.append("\nУСЛОВИЯ")
    L.append(f"  цена          медиана рынка × {net.fare_mult:.2f}"
             + (f" × {net.fare_conv:.2f} (минимум → средний чек)" if net.fare_conv not in (None, 1)
                else f" × {conv_text('.')} (минимум → средний чек)"
                if net.fare_conv is None else ""))
    if net.breakeven_lf is not None:
        L.append(f"  безубыточная загрузка сети          {net.breakeven_lf * 100:5.1f}%")
    else:
        L.append("  безубыточной загрузки нет: сеть не окупается даже полными бортами")
    L.append(f"  при загрузке {net.lf_ref * 100:.0f}%: результат "
             f"{net.profit_at_ref:,.0f} EUR в месяц")
    if net.fare_mult_breakeven is not None:
        L.append(f"  цена в ноль при {net.lf_ref * 100:.0f}%      медиана × "
                 f"{net.fare_mult_breakeven:.2f}")
    if net.lease_breakeven is not None:
        L.append(f"  лизинг в ноль                      {net.lease_breakeven:,.0f} EUR/мес")
    if net.fuel_price_breakeven is not None:
        L.append(f"  топливо в ноль                     {net.fuel_price_breakeven:.3f} EUR/кг "
                 f"(сейчас {net.fuel_price_now:.3f})")
    L.append("\nОГОВОРКИ СЕТИ")
    for w in net.warnings:
        L.append(f"  - {w}")
    if net.core_warnings:
        L.append("\nОГОВОРКИ ЯДРА ПО ПЛЕЧАМ")
        for w in net.core_warnings[:20]:
            L.append(f"  - {w}")
        if len(net.core_warnings) > 20:
            L.append(f"  …и ещё {len(net.core_warnings) - 20} — fca econ по паре")
    return "\n".join(L)
