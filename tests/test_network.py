"""Симулятор сети без базы: права, небо, дальность, линейность, пороги.

Ядро подменено линейной моделью с известными коэффициентами — так
проверяется сама сеть: восстанавливает ли она постоянную часть и добавку
на пассажира, сходятся ли пороги, режут ли пары права и закрытия. Права
читаются из настоящего `data/rights/closures.yaml`: тест заодно ловит
поломанный файл данных.
"""

from __future__ import annotations

import math
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from flightcostapp import network as N
from flightcostapp.rights import load_closures, pair_rights

ROOT = Path(__file__).resolve().parents[1]

AP = {  # код: (lat, lon, ИКАО, страна)
    "FRA": (50.0333, 8.5706, "EDDF", "DE"),
    "BCN": (41.2971, 2.0785, "LEBL", "ES"),
    "DME": (55.4088, 37.9063, "UUDD", "RU"),
    "OVB": (55.0126, 82.6507, "UNNT", "RU"),
    "ALA": (43.3521, 77.0405, "UAAA", "KZ"),
    "DEL": (28.5562, 77.1000, "VIDP", "IN"),
}
ICAO = {v[2]: k for k, v in AP.items()}


def airport_fn(store, code, as_of):
    lat, lon, icao, iso = AP[code]
    return {"lat": lat, "lon": lon, "icao": icao, "country": iso, "name": code}


def gc_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    return 3440.065 * math.acos(min(1, math.sin(p1) * math.sin(p2)
                                    + math.cos(p1) * math.cos(p2) * math.cos(dl)))


@dataclass
class Cross:
    zones: dict


def crossing_fn(la1, lo1, la2, lo2, nm):
    """Зоны по концам; Алматы–Барселона идёт через Украину (как в жизни)."""
    a = next(v for v in AP.values() if (v[0], v[1]) == (la1, lo1))
    b = next(v for v in AP.values() if (v[0], v[1]) == (la2, lo2))
    z = {a[2][:2]: nm / 2, b[2][:2]: nm / 2}
    if {a[2], b[2]} == {"UAAA", "LEBL"}:
        z["UK"] = 300.0
    return Cross(z)


@dataclass
class Step:
    node: str
    value: float
    prov: str


@dataclass
class Res:
    aircraft: str
    block_h: float
    fuel_kg: float
    cost: dict
    inputs: dict
    max_pax: int | None
    feasible: bool
    warnings: list = field(default_factory=list)
    trace: list = field(default_factory=list)

    @property
    def cost_total(self):
        return sum(self.cost.values())


SEATS = 220
FIX_PER_KM, FIX0, PER_PAX = 2.5, 3000.0, 12.0
FUEL_PRICE = 0.8


def fake_core(store, o, d, *, load_factor, util_mode, aircraft, via=None, **kw):
    pts = [AP[o][:2]] + [tuple(w) for w in (via or [])] + [AP[d][:2]]
    km = sum(gc_nm(*p, *q) for p, q in zip(pts, pts[1:])) * 1.852
    pax = load_factor * SEATS
    fuel = 3.0 * km + 2.0 * pax
    cost = {"fuel": fuel * FUEL_PRICE,
            "other": FIX0 + FIX_PER_KM * km + PER_PAX * pax,
            "distribution": 999.0}            # сеть обязана её выбросить
    cap = SEATS if km < 6000 else max(0, int(SEATS * (1 - (km - 6000) / 1500)))
    return Res(aircraft, km / 800 + 0.5, fuel, cost,
               {"seats": SEATS, "pax": pax}, cap, pax <= cap,
               warnings=[f"нет тарифа для {AP[d][2]}"],
               trace=[Step("d_fleet", 400_000.0, "default"),
                      Step("v_util", 330.0, "default")])


class FakeStore:
    def __init__(self, fares=None, freq=None):
        self.fares, self.freq = fares or {}, freq or {}

    def get(self, domain, key, as_of=None):
        if domain == "market_fare" and key in self.fares:
            v, cur = self.fares[key]
            return {"value": v, "currency": cur, "value_text": '{"n_days": 40}'}
        return None

    def current(self, domain, as_of=None):
        return {f"frequency/{k}": {"value": v} for k, v in self.freq.items()} \
            if domain == "observed" else {}


UA_RING = [(52.3, 23.6), (51.9, 31.8), (52.4, 33.4), (50.4, 36.5), (49.9, 40.1), (47.1, 38.2),
           (45.3, 36.6), (44.4, 33.8), (46.1, 30.2), (48.4, 22.1), (49.6, 22.6), (51.5, 23.6)]
WORLD = {"UKBV": {"prefix": "UK", "rings": [UA_RING]}}


def form(store=None, airports=("FRA", "BCN", "DME", "OVB", "ALA", "DEL"), base="ALA",
         world_zones=WORLD, econ=None, **kw):
    return N.form_network(store or FakeStore(), airports, base=base, aircraft="A21N",
                          as_of="2026-10-07", econ=econ or fake_core, crossing_fn=crossing_fn,
                          airport_fn=airport_fn, gc_nm=gc_nm, world_zones=world_zones, **kw)


def all_fares(eur=150.0):
    return {f"{AP[x][2]}-{AP[y][2]}/d15_30/direct": (eur, "EUR")
            for x in AP for y in AP if x != y}


class Rights(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.cl = load_closures()

    def test_data_file_loads_and_expands_groups(self):
        ids = {c.id for c in self.cl}
        self.assertIn("eu-ban-ru-carriers", ids)
        eu = next(c for c in self.cl if c.id == "eu-ban-ru-carriers")
        self.assertIn("DE", eu.countries)
        self.assertIn("ED", eu.zones)

    def test_freedoms(self):
        kz = lambda a, b: pair_rights("KZ", a, b, "2026-10-07", self.cl)
        self.assertTrue(kz("KZ", "DE").ok)
        self.assertEqual(kz("RU", "RU").reasons[0]["kind"], "cabotage")
        self.assertEqual(kz("DE", "ES").reasons[0]["kind"], "seventh_freedom")

    def test_common_market(self):
        self.assertTrue(pair_rights("DE", "ES", "FR", "2026-10-07", self.cl).ok)

    def test_closures_by_carrier_and_date(self):
        ru = pair_rights("RU", "RU", "DE", "2026-10-07", self.cl)
        self.assertIn("eu-ban-ru-carriers", [r.get("id") for r in ru.reasons])
        self.assertTrue(pair_rights("RU", "RU", "DE", "2021-01-01", self.cl).ok,
                        "закрытие обязано действовать только со своей даты")
        self.assertFalse(pair_rights("DE", "DE", "RU", "2026-10-07", self.cl).ok)


class Formation(unittest.TestCase):
    def test_hub_topology_forms_one_pair_per_spoke(self):
        airports = ("BCN", "FRA", "DME", "OVB", "FRA")
        pairs = form(airports=airports, base="FRA", hub_only=True)
        self.assertEqual([(p.a, p.b) for p in pairs],
                         [("FRA", "BCN"), ("FRA", "DME"), ("FRA", "OVB")])
        self.assertEqual(len(form(airports=airports, base="FRA")), 6)


    def test_training_set_from_almaty(self):
        st = {p.key: p.status for p in form(FakeStore(all_fares()))}
        got = {k: v for k, v in st.items() if "ALA" in k}
        self.assertEqual(got["FRA-ALA"], "ok")
        self.assertEqual(got["BCN-ALA"], "ok", "путь через Украину — с обходом")
        self.assertEqual(got["DME-ALA"], "ok")
        self.assertEqual(got["OVB-ALA"], "ok")
        self.assertEqual(got["ALA-DEL"], "ok")
        self.assertEqual(st["DME-OVB"], "rights")
        self.assertEqual(st["FRA-BCN"], "rights")

    def test_closed_sky_gets_a_detour_and_longer_legs(self):
        pairs = {p.key: p for p in form(FakeStore(all_fares()))}
        p = pairs["BCN-ALA"]
        self.assertTrue(p.via, "точки обхода")
        self.assertGreater(p.detour_km, 0)
        self.assertEqual(p.reasons[0]["kind"], "detour")
        straight = pairs["DME-ALA"]
        # плечо с обходом длиннее прямой: ядро получило via
        direct_km = gc_nm(*AP["BCN"][:2], *AP["ALA"][:2]) * 1.852
        self.assertGreater(p.legs[0].block_h, direct_km / 800 + 0.5)
        # обратное плечо идёт теми же точками в обратном порядке
        self.assertAlmostEqual(p.legs[0].block_h, p.legs[1].block_h, places=6)

    def test_detour_survives_base_search_cache_and_optimization(self):
        from flightcostapp import pickbase, pickcache, picksolve

        cfg = dict(pickbase.config('{"max": 25, "share": 50}'), base="ALA", ac="A21N")
        inputs = dict(costs={}, fares={"ALA-BCN": 900, "BCN-ALA": 900},
                      market={"ALA-BCN": 85000}, unverified=set())
        fleet = dict(lease_eur_month=50000, lease_prov="test", maint_fh=60, maint_fc=16)
        for base, dest in (("ALA", "BCN"), ("BCN", "ALA")):
            with self.subTest(base=base):
                pair, = form(FakeStore(all_fares()), airports=[base, dest], base=base, hub_only=True)
                self.assertTrue(pair.via)
                blob = pickcache.pack(pair, fleet)
                cached, _ = pickcache.unpack(blob)
                self.assertEqual(cached.via, pair.via)
                self.assertEqual(cached.detour_km, pair.detour_km)
                plans, skipped, _ = picksolve.solve("A21N", [blob], dict(cfg, base=base), inputs)
                self.assertTrue(plans, skipped)
                line = plans[0]["lines"][0]
                self.assertEqual(line["via"], pair.via)
                self.assertEqual(line["detourKm"], pair.detour_km)
                self.assertAlmostEqual(line["h"], sum(l.block_h for l in pair.legs)
                                       * picksolve.WEEKS * line["f"])

    def test_no_world_file_means_no_detour_and_a_named_reason(self):
        pairs = {p.key: p for p in form(FakeStore(all_fares()), world_zones={})}
        p = pairs["BCN-ALA"]
        self.assertEqual(p.status, "airspace")
        self.assertIn("zones_world.json", p.reasons[-1]["text"])
        self.assertTrue(p.reasons[-1]["missing_boundaries"])
        from flightcostapp import pickbase, pickcache, picksolve
        cfg = dict(pickbase.config("{}"), ac="A21N", base="ALA")
        plans, skipped, _ = picksolve.solve("A21N", [pickcache.pack(p, None)], cfg, {"costs": {}})
        self.assertFalse(plans)
        self.assertEqual(skipped[0]["code"], "boundaries")

    def test_range_cuts_long_pairs(self):
        # Перевозчик ЕС из Барселоны: BCN–DEL 6 774 км поднимает меньше половины
        st = {p.key: p for p in form(FakeStore(all_fares()), base="BCN")}
        self.assertEqual(st["BCN-DEL"].status, "range")
        self.assertIn("поднимет", st["BCN-DEL"].reasons[0]["text"])

    def test_zero_one_and_unspecified_capacity(self):
        from flightcostapp.econ import pax_count

        for cap, expected in ((None, SEATS), (0, 0), (1, 1)):
            with self.subTest(cap=cap):
                def limited_core(store, o, d, *, load_factor, **kw):
                    pax = pax_count(SEATS, load_factor)
                    result = fake_core(store, o, d, load_factor=pax / SEATS, **kw)
                    result.max_pax = cap
                    result.feasible = cap is None or pax <= cap
                    return result

                pair, = form(airports=("FRA", "BCN"), base="FRA", econ=limited_core)
                self.assertEqual([leg.max_pax for leg in pair.legs], [expected, expected])
                self.assertEqual(pair.status, "ok" if cap is None else "range")
                if cap == 1:
                    self.assertAlmostEqual(pair.legs[0].per_pax_eur, PER_PAX + 2.0 * FUEL_PRICE)

    def test_capacity_is_checked_against_other_limits_at_the_allowed_load(self):
        def limited_core(store, o, d, *, load_factor, **kw):
            result = fake_core(store, o, d, load_factor=load_factor, **kw)
            if {o, d} == {"FRA", "BCN"}:
                result.max_pax = SEATS
                result.feasible = False
                result.feasibility = {"limits": [{"key": "fuel_capacity", "text": "не хватает баков"}]}
            else:
                result.max_pax = SEATS
                result.feasible = result.inputs["pax"] <= 130
            return result

        blocked, partial = form(airports=("FRA", "BCN", "DEL"), base="FRA", hub_only=True,
                                econ=limited_core)
        self.assertEqual(blocked.status, "range")
        self.assertIn("не хватает баков", blocked.reasons[0]["text"])
        self.assertEqual([leg.max_pax for leg in blocked.legs], [0, 0])
        self.assertEqual(partial.status, "ok")
        self.assertEqual([leg.max_pax for leg in partial.legs], [130, 130])
        self.assertEqual(partial.reasons[0]["kind"], "range_partial")

    def test_full_load_payload_estimate_does_not_exclude_a_feasible_partial_load(self):
        def limited_core(store, o, d, *, load_factor, **kw):
            result = fake_core(store, o, d, load_factor=load_factor, **kw)
            pax = round(result.inputs["pax"])
            result.max_pax = min(SEATS, (130 - pax) * 2 + 130) if pax < SEATS else 0
            result.feasible = pax <= 130
            return result

        pair, = form(airports=("FRA", "BCN"), base="FRA", econ=limited_core)
        self.assertEqual(pair.status, "ok")
        self.assertEqual([leg.max_pax for leg in pair.legs], [130, 130])

    def test_a_pair_core_error_does_not_stop_the_rest_of_the_network(self):
        def failing_core(store, o, d, **kw):
            if (o, d) == ("BCN", "FRA"):
                raise ZeroDivisionError("сбой расчёта")
            return fake_core(store, o, d, **kw)

        broken, normal = form(airports=("FRA", "BCN", "DEL"), base="FRA", hub_only=True,
                              econ=failing_core)
        self.assertEqual(broken.status, "error")
        self.assertIn("BCN→FRA: сбой расчёта", broken.reasons[0]["text"])
        self.assertEqual(normal.status, "ok")

    def test_linear_parts_recovered(self):
        p = next(x for x in form(FakeStore(all_fares())) if x.key == "DME-ALA")
        leg = p.legs[0]
        km = p.dist_km
        self.assertAlmostEqual(leg.per_pax_eur, PER_PAX + 2.0 * FUEL_PRICE, places=6)
        self.assertAlmostEqual(leg.fixed_eur, FIX0 + FIX_PER_KM * km + 3.0 * km * FUEL_PRICE,
                               delta=1e-6 * leg.fixed_eur)
        self.assertAlmostEqual(leg.fuel_price, FUEL_PRICE, places=9)
        self.assertFalse(any("нелинейна" in w for w in leg.warnings))

    def test_non_eur_fare_is_refused_not_relabelled(self):
        fares = {"UUDD-UAAA/d15_30/direct": (9000.0, "RUB")}
        p = next(x for x in form(FakeStore(fares)) if x.key == "DME-ALA")
        self.assertIsNone(p.legs[0].fare_eur)
        self.assertIn("RUB", p.legs[0].fare_src)

    def test_market_estimate_from_observed_frequency(self):
        freq = {"UUDD-UAAA/2026-09-01": 14, "UAAA-UUDD/2026-09-14": 14}  # окно 14 сут
        p = next(x for x in form(FakeStore(all_fares(), freq)) if x.key == "DME-ALA")
        self.assertAlmostEqual(p.legs[0].comp_week, 7.0)
        self.assertAlmostEqual(p.market_pax_month,
                               14.0 * N.WEEKS_PER_MONTH * N.MARKET_SEATS * N.MARKET_LF)
        self.assertTrue(p.market_src.startswith("оценка"))
        self.assertEqual((p.market_kind, p.legs[0].fare_kind), ("adsb", "market"))

    def test_observed_seats_do_not_replace_explicit_layout_on_the_next_pair(self):
        freq = {"EDDF-LEBL/2026-09-01": 2, "LEBL-EDDF/2026-09-01": 2}
        with (patch(__name__ + ".fake_core", wraps=fake_core) as core,
              patch("flightcostapp.traffic.obs_seats", return_value=(201, "наблюдение"))):
            pairs = form(FakeStore(all_fares(), freq), airports=("FRA", "BCN", "DEL"),
                         base="FRA", hub_only=True, seats=180)

        self.assertEqual([(p.key, p.status) for p in pairs], [("FRA-BCN", "ok"), ("FRA-DEL", "ok")])
        self.assertAlmostEqual(pairs[0].market_est_pax, 28 * N.WEEKS_PER_MONTH * 201 * N.MARKET_LF)
        self.assertEqual({call.kwargs["seats"] for call in core.call_args_list}, {180})

    def test_unobserved_pair_is_not_an_empty_market(self):
        # Наблюдения есть только по DME–ALA. У OVB–ALA рейсов не видели —
        # это не «поток 0», а отсутствие оценки: дорога модели открыта.
        freq = {"UUDD-UAAA/2026-09-01": 14, "UAAA-UUDD/2026-09-14": 14}
        p = next(x for x in form(FakeStore(all_fares(), freq)) if x.key == "OVB-ALA")
        self.assertIsNone(p.market_est_pax)
        self.assertNotEqual(p.market_kind, "adsb")
        fares = {"UUDD-UAAA/d15_30/direct": (9000.0, "RUB")}
        q = next(x for x in form(FakeStore(fares)) if x.key == "DME-ALA")
        self.assertEqual(q.legs[0].fare_kind, "none")


class AnnualNetwork(unittest.TestCase):
    def test_calendar_weights_and_cache(self):
        from flightcostapp.charges import Rule
        rules = {"EDDF": [Rule("landing", "flat", 100, when={"month": [3, 10]})],
                 "LEBL": [Rule("landing", "flat", 100, when={"month": 2})]}
        seen = []

        def seasonal_core(store, o, d, **kw):
            month = kw["month"]
            seen.append(month)
            result = fake_core(store, o, d, **kw)
            result.cost["other"] += (100 if 4 <= month <= 10 else 0)
            if month == 2:
                result.cost["other"] += 2 * result.inputs["pax"]
            return result

        store = FakeStore(all_fares(145))
        cache = {}
        def build(**kw):
            return N.form_network(store, ["FRA", "BCN"], base="FRA", aircraft="A21N",
                                  as_of="2026-10-07", econ=seasonal_core, crossing_fn=crossing_fn,
                                  airport_fn=airport_fn, gc_nm=gc_nm, world_zones=WORLD,
                                  leg_cache=cache, **kw)

        with patch("flightcostapp.charges.load_rules", side_effect=lambda _, ap, date: rules[ap]), \
                patch("flightcostapp.traffic.published", return_value=None) as flow:
            annual = build(annual=True, month=11)
            self.assertIsNone(flow.call_args.args[-1])
            self.assertEqual(set(seen), {1, 2, 4})
            seen.clear()
            build(annual=True)
            self.assertEqual(seen, [])
            november = build(month=11)
            self.assertEqual(set(seen), {11})
            fleet = N.Fleet("A21N", 180000, "input", 250, "input")
            def calc(pairs, **kw):
                return N.simulate(pairs, fleet=fleet, fleet_n=2, util_h_month=250, freq={"FRA-BCN": 7}, **kw)
            annual_warn = N.simulate(annual, fleet=fleet, fleet_n=1, util_h_month=10,
                                     freq={"FRA-BCN": 7}, annual=True)
            self.assertTrue(any("при лимите 120 ч/год" in w for w in annual_warn.warnings))
            with self.assertRaisesRegex(ValueError, "12 ч/год на борт"):
                N.simulate(annual, fleet=fleet, fleet_n=1, util_h_month=1, annual=True)
            net = calc(annual, annual=True)
            totals = N.annual_totals(net)
            self.assertAlmostEqual(totals["seats"], 2 * SEATS * 365.25)
            self.assertAlmostEqual(totals["fleet_lease"], 180000 * 2 * 12)
            self.assertAlmostEqual(totals["util_h"], 3000)
            self.assertAlmostEqual(totals["hours_used"], 365.25 * sum(l.block_h for l in annual[0].legs))
            self.assertAlmostEqual(totals["profit_at_ref"], net.profit_at_ref * 12)
            self.assertAlmostEqual(calc(november).profit_at_ref * 12 - totals["profit_at_ref"],
                                   2 * (214 * 100 + 28.25 * SEATS * 0.8 * 2), places=5)
            months = [build(month=m) for m in range(1, 13)]
            def year(lf):
                return sum(calc(p, lf_ref=lf).profit_at_ref * days / (365.25 / 12)
                           for p, days in zip(months, N.MONTH_DAYS))
            self.assertAlmostEqual(year(0.8), totals["profit_at_ref"], places=5)
            self.assertAlmostEqual(year(net.breakeven_lf), 0, places=5)


class Simulation(unittest.TestCase):

    def setUp(self):
        freq = {f"{AP[x][2]}-{AP[y][2]}/2026-09-01": 21
                for x in AP for y in AP if x != y}
        freq.update({f"{AP[x][2]}-{AP[y][2]}/2026-09-21": 21
                     for x in AP for y in AP if x != y})
        self.pairs = form(FakeStore(all_fares(260.0), freq))
        self.fleet = N.Fleet("A21N", 400_000.0, "default", 330.0, "default")

    def sim(self, **kw):
        kw.setdefault("fleet_n", 4)
        return N.simulate(self.pairs, fleet=self.fleet, **kw)

    def test_maint_field_shifts_fixed_cost_without_reforming(self):
        """ТОиР из поля сети (решение 194): +100 EUR/ч и +50 EUR/цикл —
        минус ровно Σ рейсов в месяц · (100 · блок + 50)."""
        import copy as _c
        self.fleet.maint_fh, self.fleet.maint_fc = 500.0, 700.0
        base = N.simulate(_c.deepcopy(self.pairs), fleet=self.fleet, fleet_n=4)
        more = N.simulate(_c.deepcopy(self.pairs), fleet=self.fleet, fleet_n=4,
                          maint_fh=600.0, maint_fc=750.0)
        legs = {p.key: p.legs for p in self.pairs}
        extra = sum(x.freq_week * N.WEEKS_PER_MONTH * sum(100 * l.block_h + 50 for l in legs[x.key])
                    for x in base.pairs)
        self.assertAlmostEqual(base.profit_at_ref - more.profit_at_ref, extra, delta=1.0)
        self.assertEqual((more.maint_fh, more.maint_prov), (600.0, "input"))

    def flown(self, net):
        f = {r.key: r.freq_week for r in net.pairs}
        return [(p, f[p.key]) for p in self.pairs if p.key in f]

    @staticmethod
    def cv(net):
        return {r.key: r.fare_conv for r in net.pairs}

    def test_fare_conv_by_pair_volume(self):
        """Без заданного числа — плавно растёт с потоком пары (подбор по
        билетам США, 09.11.2026); заданное число — всем парам одинаково."""
        self.assertEqual(N.pair_conv(None), N.pair_conv(N.CONV_Q_DEFAULT))
        self.assertEqual(N.pair_conv(10), N.pair_conv(N.CONV_Q_MIN))
        lo, mid, hi = N.pair_conv(5_000), N.pair_conv(80_000), N.pair_conv(300_000)
        self.assertLess(lo, mid)
        self.assertLess(mid, hi)
        self.assertAlmostEqual(mid, N.CONV_K * 80_000 ** N.CONV_BETA / N.CONV_CACHE_P10, places=3)
        self.assertTrue(1.3 < lo < 1.5 and 1.85 < hi < 2.0)
        self.assertEqual(N.pair_conv(10 ** 6, 1.0), 1.0)
        net = self.sim()
        self.assertIsNone(net.fare_conv)
        self.assertTrue(any("по потоку пары" in w for w in net.warnings))
        one = self.sim(fare_conv=1.0)
        self.assertTrue(all(r.fare_conv == 1.0 for r in one.pairs))
        self.assertGreater(net.profit_at_ref, one.profit_at_ref)

    def test_breakeven_lf_zeroes_profit(self):
        net = self.sim()
        self.assertIsNotNone(net.breakeven_lf)
        pr = N._profit(self.flown(net), 4, net.lease_eur_month, net.breakeven_lf, 1.0, cv=self.cv(net))
        self.assertAlmostEqual(pr, 0.0, delta=1.0)

    def test_thresholds_are_consistent(self):
        net = self.sim()
        again = self.sim(lease_eur_month=net.lease_breakeven)
        self.assertAlmostEqual(again.profit_at_ref, 0.0, delta=1.0)
        pr = N._profit(self.flown(net), 4, net.lease_eur_month, net.lf_ref,
                       net.fare_mult_breakeven, cv=self.cv(net))
        self.assertAlmostEqual(pr, 0.0, delta=1.0)
        pr = N._profit(self.flown(net), 4, net.lease_eur_month, net.lf_ref, 1.0,
                       dfuel=net.fuel_price_breakeven - net.fuel_price_now, cv=self.cv(net))
        self.assertAlmostEqual(pr, 0.0, delta=1.0)

    def test_auto_frequency_fits_fleet_hours(self):
        net = self.sim()
        self.assertEqual(net.util_prov, "derived", "налёт — из плеч сети, а не 300 ч справочника")
        self.assertLessEqual(net.hours_used, 4 * net.util_h_month + 1e-6)
        self.assertTrue(any("поровну" in w for w in net.warnings))

    def test_overbooked_schedule_is_said(self):
        net = self.sim(freq={"FRA-ALA": 30, "DME-ALA": 30}, fleet_n=1)
        self.assertTrue(any("не выполнить" in w for w in net.warnings))

    def test_given_frequencies_locked_rest_share_left_hours(self):
        """Решение 221: заданная частота закреплена, пары без неё делят
        оставшиеся часы парка поровну; 0 — пара выключена."""
        full = self.sim()
        keys = [r.key for r in full.pairs]
        net = self.sim(freq={keys[0]: 2, keys[1]: 0})
        f = {r.key: r.freq_week for r in net.pairs}
        self.assertEqual(f[keys[0]], 2)
        self.assertNotIn(keys[1], f)
        rest = [k for k in keys[2:]]
        self.assertTrue(rest and all(f[k] == f[rest[0]] and f[k] >= 1 for k in rest))
        self.assertLessEqual(net.hours_used, 4 * net.util_h_month + 1e-6)
        self.assertTrue(any("выключены" in w for w in net.warnings))
        self.assertTrue(any("остаток часов" in w for w in net.warnings))

    def test_fleet_cannot_cover_one_flight(self):
        with self.assertRaises(ValueError):
            self.sim(fleet_n=1, util_h_month=10)

    def test_s_curve_degenerates_to_frequency_share(self):
        net = self.sim(alpha=1.0)
        for r in net.pairs:
            self.assertAlmostEqual(r.s_share, r.freq_share, places=12)

    def test_need_share_is_pax_over_market(self):
        net = self.sim()
        for r in net.pairs:
            self.assertAlmostEqual(r.need_share, r.pax_month / r.market_pax_month)

    def test_unpriced_pair_leaves_with_reason(self):
        fares = all_fares(260.0)
        fares.pop("UNNT-UAAA/d15_30/direct")
        pairs = form(FakeStore(fares))
        net = N.simulate(pairs, fleet=self.fleet, fleet_n=4)
        ex = {p.key: p for p in net.excluded}
        self.assertIn("OVB-ALA", ex)
        self.assertEqual(ex["OVB-ALA"].reasons[-1]["kind"], "no_fare")

    def test_pair_economics_without_lease_allocation(self):
        """Решение 159: у пары — загрузка, при которой она окупает свои
        рейсы, и вклад в парк; сеть в нуле, когда сумма вкладов равна
        лизингу парка. Лизинг по парам не делится."""
        net = self.sim(freq={"FRA-ALA": 3, "DME-ALA": 7, "OVB-ALA": 7, "ALA-DEL": 7})
        lfs = [r.lf_own for r in net.pairs if r.lf_own is not None]
        self.assertEqual(len(lfs), len(net.pairs))
        # ниже самой лёгкой пары все вклады отрицательны — лизинг не покрыть
        self.assertLessEqual(min(lfs) - 1e-9, net.breakeven_lf)
        total = sum(r.contribution_month for r in net.pairs)
        self.assertAlmostEqual(total - 4 * net.lease_eur_month, net.profit_at_ref, delta=1.0)
        # вклад пары при её собственной нулевой загрузке равен нулю
        f = {r.key: r.freq_week for r in net.pairs}
        for r in net.pairs:
            p = next(x for x in self.pairs if x.key == r.key)
            self.assertAlmostEqual(N._profit([(p, f[r.key])], 0, 0.0, r.lf_own, 1.0, cv=self.cv(net)), 0.0, delta=1.0)

    def test_report_renders(self):
        net = self.sim()
        txt = N.report(net, self.pairs, base="ALA")
        for must in ("СЕТЬ", "НЕ В СЕТИ", "С ОБХОДОМ", "BCN-ALA", "безубыточная загрузка", "рейсы в 0",
                     "ОГОВОРКИ СЕТИ", "ОГОВОРКИ ЯДРА"):
            self.assertIn(must, txt)


class Invariants(unittest.TestCase):

    def test_distribution_rate_matches_core(self):
        """Вторая запись доли дистрибуции объявлена (решение 102) и
        сверяется с ядром: разойтись молча они не должны."""
        src = (ROOT / "flightcostapp" / "econ.py").read_text(encoding="utf-8")
        m = re.search(r"dist_rate\s*=\s*([0-9.]+)", src)
        self.assertIsNotNone(m, "в econ.py не нашлась dist_rate")
        self.assertAlmostEqual(float(m.group(1)), N.DIST_RATE)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class CoreCaches(unittest.TestCase):
    """Сборка сети зовёт ядро сотни раз: дорогое, что не меняется между
    рейсами, обязано создаваться один раз (решение 206)."""

    def test_fuel_flow_and_its_failure_are_cached(self):
        from flightcostapp import fuel
        try:
            import openap  # noqa: F401
        except ImportError:
            self.skipTest("нет openap")
        fuel._flow_or_error.cache_clear()
        for icao in ("A320", "A320", "A21N", "A21N"):
            try:
                fuel._flow(icao)
            except Exception:                              # noqa: BLE001
                pass
        info = fuel._flow_or_error.cache_info()
        self.assertEqual((info.misses, info.hits), (2, 2))

    def test_tcz_map_read_once(self):
        from flightcostapp import econ
        econ._TCZ_CACHE.clear()
        a = econ._tcz_map()
        self.assertIs(econ._tcz_map(), a)

    def test_frequency_cache_changes_with_snapshot_and_date(self):
        from flightcostapp.store import Fact, Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "observed.db")
            self.addCleanup(store.db.close)
            def observation(day, value):
                return Fact(domain="observed", key=f"frequency/EDDF-LEBL/{day}",
                            valid_from=day, value=value, source_id="fixture", extracted_by="test")

            store.commit_facts([observation("2026-10-01", 1)])
            self.assertEqual(N.observed_frequency(store, "2026-09-30"), ({}, 0))
            with patch.object(store, "current", wraps=store.current) as current:
                self.assertEqual(N.observed_frequency(store, "2026-10-03"), ({"EDDF-LEBL": 7}, 1))
                self.assertEqual(N.observed_frequency(store, "2026-10-03"), ({"EDDF-LEBL": 7}, 1))
                self.assertEqual(current.call_count, 1)
                store.commit_facts([observation("2026-10-02", 3)])
                self.assertEqual(N.observed_frequency(store, "2026-10-03"), ({"EDDF-LEBL": 14}, 2))
                self.assertEqual(current.call_count, 2)

    def test_network_starts_same_formation_once_and_scopes_guest_facts(self):
        from flightcostapp.guest import GuestDB
        from flightcostapp.serve import Context
        from flightcostapp.store import Fact, Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "base.db", shared=True)
            guests = GuestDB(Path(tmp) / "users.db")
            self.addCleanup(store.db.close)
            self.addCleanup(guests.db.close)
            ctx = Context(store, {}, gdb=guests)
            ready = Barrier(4)

            def start(form_key, airports, base, kw, ov, scope, snapshot):
                job = {"progress": {}}
                ctx._net_jobs[form_key] = job
                return job

            def call(_):
                ready.wait(timeout=2)
                return ctx.network({"airports": "FRA,BCN"})

            with (patch.object(Context, "_start_net_job", side_effect=start) as jobs,
                  patch.object(Context, "resolve", side_effect=lambda code: code)):
                with ThreadPoolExecutor(max_workers=4) as executor:
                    self.assertTrue(all(result["pending"] for result in executor.map(call, range(4))))
                self.assertEqual(jobs.call_count, 1)
                guest = ctx.for_request(guests.create())
                self.assertTrue(guest.network({"airports": "FRA,BCN"})["pending"])
                guests.replace_facts(guest.ws, "aircraft", "A320/", [
                    Fact(domain="aircraft", key="A320/seats", value=171,
                         valid_from="2026-01-01", source_id="fixture", extracted_by="test")
                ])
                self.assertTrue(guest.network({"airports": "FRA,BCN"})["pending"])
                self.assertEqual(jobs.call_count, 3)
                public, guest_before, guest_after = (x.args[-2] for x in jobs.call_args_list)
                self.assertNotEqual(public, guest_before)
                self.assertNotEqual(guest_before, guest_after)

    def test_network_freezes_guest_inputs_and_drops_stale_publication(self):
        from concurrent.futures import Future
        from pickle import dumps, loads
        from threading import Event, Semaphore
        from time import monotonic, sleep

        from flightcostapp import netpool
        from flightcostapp.guest import GuestDB
        from flightcostapp.serve import Context
        from flightcostapp.store import Fact, Store

        class WorkerPool:
            def submit(self, job_id, job, path, guest, *args):
                future = Future()
                try:
                    snapshot = loads(dumps(guest))
                    future.set_result(netpool.build(job_id, path, snapshot, *args))
                except Exception as exc:
                    future.set_exception(exc)
                return future

            def forget(self, job_id):
                pass

        class ContextForTest(Context):
            @classmethod
            def _net_setup(cls, public=False):
                pass

        q = {"airports": "FRA,BCN", "as_of": "2026-11-25"}
        for use_pool in (False, True):
            for action in ("edit", "delete"):
                with self.subTest(pool=use_pool, action=action), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    store = Store(root / "base.db", shared=True)
                    guests = GuestDB(root / "users.db")
                    self.addCleanup(store.db.close)
                    self.addCleanup(guests.db.close)
                    ContextForTest._net_sem = Semaphore(0)
                    ContextForTest._net_pool = WorkerPool() if use_pool else None
                    ContextForTest._net_queue = []
                    pool_state = {"legs": {}, "detours": {}}
                    ready, release = Event(), Event()
                    seen, public_seeds = [], []

                    def read_type(st):
                        row = st.get("aircraft", "A320/seats", q["as_of"])
                        return row["value"] if row else None

                    def form(st, *args, leg_cache, **kwargs):
                        if getattr(st, "ws", None):
                            seen.append(read_type(st))
                            ready.set()
                            if not release.wait(timeout=3):
                                raise TimeoutError("guest mutation did not reach the test barrier")
                            seen.append(read_type(st))
                        else:
                            public_seeds.append(dict(leg_cache))
                        leg_cache[("FRA", "BCN")] = read_type(st)
                        return []

                    def write(value):
                        guests.replace_facts(guest_ctx.ws, "aircraft", "A320/", [
                            Fact(domain="aircraft", key="A320/seats", value=value,
                                 valid_from="2026-11-01", source_id="fixture", extracted_by="test")
                        ], as_of=q["as_of"])

                    def wait_finished():
                        end = monotonic() + 3
                        while monotonic() < end:
                            with ctx._net_lock:
                                if not ctx._net_jobs:
                                    return
                                self.assertFalse([job["error"] for job in ctx._net_jobs.values()
                                                  if job["error"]])
                            sleep(0.01)
                        self.fail("network job did not finish")

                    ctx = ContextForTest(store, {}, gdb=guests)
                    guest_ctx = ctx.for_request(guests.create())
                    if action == "delete":
                        write(777)
                    with (patch.object(ContextForTest, "resolve", side_effect=lambda code: code),
                          patch.object(N, "form_network", side_effect=form),
                          patch.object(netpool, "_state", pool_state),
                          patch.object(netpool, "_store", return_value=store)):
                        self.assertTrue(guest_ctx.network(q)["pending"])
                        if action == "edit":
                            write(777)  # Факт добавлен после постановки, до старта.
                        ContextForTest._net_sem.release()
                        self.assertTrue(ready.wait(timeout=3))
                        if action == "edit":
                            write(888)  # Повторная правка до публикации.
                        else:
                            guests.delete(guest_ctx.ws)
                        release.set()
                        wait_finished()
                        self.assertEqual(seen, [None, None] if action == "edit" else [777, 777])
                        self.assertFalse(ctx._net_cache)
                        self.assertFalse(ctx._leg_cache)
                        self.assertFalse(pool_state["legs"])

                        self.assertTrue(ctx.network(q)["pending"])
                        ContextForTest._net_sem.release()
                        wait_finished()
                        self.assertEqual(public_seeds, [{}])
                        self.assertEqual(len(ctx._net_cache), 1)
                        self.assertEqual(next(iter(ctx._leg_cache))[-1], "shared")
                        if action == "edit":
                            self.assertTrue(guest_ctx.network(q)["pending"])
                            ContextForTest._net_sem.release()
                            wait_finished()
                            self.assertEqual(seen[-2:], [888, 888])
                            self.assertEqual(len(ctx._net_cache), 2)
                            shared, private = ctx._leg_cache.values()
                            self.assertEqual(shared, {("FRA", "BCN"): None})
                            self.assertEqual(private, {("FRA", "BCN"): 888})
