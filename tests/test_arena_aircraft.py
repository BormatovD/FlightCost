"""One-leg aircraft comparisons through the public HTTP handler."""

from contextlib import nullcontext
import http.client
from http.server import ThreadingHTTPServer
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from flightcostapp.arena_aircraft import _reference_flight
from flightcostapp.econ import great_circle_nm
from flightcostapp.probe import probe_url
from flightcostapp.serve import Context, _Handler
from flightcostapp.store import Fact, Store


def fact(domain, key, *, value=None, text=None):
    return Fact(domain=domain, key=key, valid_from="2000-01-01", value=value, value_text=text,
                unit="", source_id="test", extracted_by="test")


class ArenaAircraftPayloadLimit(unittest.TestCase):
    def test_passenger_mode_uses_lower_model_limit_after_successful_recalculation(self):
        infeasible = {"status": "infeasible", "max_pax": 125}
        feasible = {"status": "ok", "cost_total": 10_000, "cost_per_pax": 80,
                    "fuel_kg": 4_000, "block_h": 2.1, "cask": 8}
        leg = {"o": "FRA", "d": "BCN", "pax": None}
        kwargs = {"as_of": "2026-01-01"}
        ctx = SimpleNamespace(lock=nullcontext(), store=None)
        for mode, alternate, expected_pax in (("passengers", feasible, 125),
                                               ("passengers", infeasible, 165),
                                               ("flights", feasible, 165)):
            with self.subTest(mode=mode, alternate=alternate["status"]):
                ctx._compare_type = Mock(side_effect=(infeasible, alternate))
                with patch("flightcostapp.arena_aircraft.load_aircraft", return_value=SimpleNamespace(seats=200)):
                    actual_leg, result, target = _reference_flight(ctx, "A320", leg, kwargs,
                                                                  {"load_pct": 82.5, "annual_mode": mode})
                self.assertEqual(target, 165)
                self.assertEqual(actual_leg["pax"], expected_pax)
                self.assertIs(result, feasible if expected_pax == 125 else infeasible)
                self.assertEqual([call.args[1][0]["pax"] for call in ctx._compare_type.call_args_list],
                                 [165, 125] if mode == "passengers" else [165])


class ArenaAircraftHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "flightcost.db", shared=True)
        cls.addClassCleanup(store.db.close)
        rows = [fact("airport", "FRA", text="50.033,8.5718|EDDF|DE|Frankfurt"),
                fact("airport", "BCN", text="41.297,2.0785|LEBL|ES|Barcelona"),
                fact("airport", "SIN", text="1.35019,103.994|WSSS|SG|Singapore")]
        rows.extend(fact("airport_watch", code, value=1) for code in ("EDDF", "LEBL", "WSSS"))
        for code, seats, oew, mtow, fuel in (("A320", 170, 42.6, 78, 24),
                                            ("B738", 189, 41.4, 79, 21),
                                            ("E190", 100, 28, 51, 13),
                                            ("A319", 140, 40.1, 68, 23)):
            for key, value in (("seats_typical", seats), ("oew_t", oew),
                               ("mtow_t", mtow), ("fuel_capacity_t", fuel)):
                rows.append(fact("aircraft", f"{code}/{key}", value=value))
        rows.append(fact("aircraft", "B738/cruise_mach", value=0.789))
        rows.append(fact("aircraft", "B738/seats_max", value=199))
        rows.append(fact("aircraft_layout", "SU/A320", value=158))
        store.commit_facts(rows)
        cls.ctx = Context(store, {"sources": {}}, public=True)
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.http.ctx = cls.ctx
        cls.addClassCleanup(cls.http.server_close)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.http.shutdown)

    def get(self, endpoint="/api/arena-aircraft", ip="192.0.2.1", **changes):
        q = {"origin": "EDDF", "destination": "BCN", "types": "B738,A320",
             "pax": 125, "annual_hours": 3200, "prices": "B738:70000000,A320:50000000",
             "month": 11, "age": 10}
        q.update(changes)
        path = probe_url(endpoint + "?" + urlencode(q))
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=15)
        try:
            conn.request("GET", path, headers={"X-Forwarded-For": ip})
            result = conn.getresponse()
            return result.status, json.loads(result.read())
        finally:
            conn.close()

    def test_equal_passengers_and_correct_distance_and_capital_formula(self):
        status, result = self.get()
        self.assertEqual(status, 200, result)
        route = result["route"]
        self.assertEqual((route["origin"], route["destination"]), ("FRA", "BCN"))
        self.assertEqual((route["origin_icao"], route["destination_icao"]), ("EDDF", "LEBL"))
        self.assertEqual(route["distance_basis"], "great_circle")
        km = great_circle_nm(50.033, 8.5718, 41.297, 2.0785) * 1.852
        self.assertAlmostEqual(route["distance_km"], km)
        self.assertEqual([row["icao"] for row in result["rows"]], ["B738", "A320"])

        status, compare = self.get("/api/compare", seats=200)
        self.assertEqual(status, 200, compare)
        existing = {row["icao"]: row for row in compare["rows"]}
        self.assertEqual(result["pax"], 125)
        self.assertEqual((result["month"], result["age"]), (11, 10.0))
        for row in result["rows"]:
            with self.subTest(type=row["icao"]):
                self.assertEqual(row["status"], "ok", row)
                self.assertEqual(row["layout"], "*")
                self.assertEqual(row["price_source"], "manual")
                self.assertAlmostEqual(row["cost_per_pax"], row["cost_total"] / 125)
                self.assertAlmostEqual(row["lf"] * row["seats"], 125)
                self.assertAlmostEqual(row["rpk"], 125 * km)
                self.assertAlmostEqual(row["ask"], row["seats"] * km)
                self.assertAlmostEqual(row["cask"], row["cost_total"] / row["ask"] * 100)
                self.assertAlmostEqual(row["annual_rpk_per_million_eur"],
                                       (3200 / row["block_h"]) * row["rpk"] / (row["price_eur"] / 1e6))
                self.assertEqual({key: row[key] for key in ("fuel_kg", "cost_total", "cask", "block_h")},
                                 {key: existing[row["icao"]][key]
                                  for key in ("fuel_kg", "cost_total", "cask", "block_h")})

    def test_missing_price_and_seats_limit(self):
        status, result = self.get(ip="192.0.2.2", types="A320,E190,B738,A319", prices="A320:50000000")
        self.assertEqual(status, 200, result)
        a320, e190, b738, a319 = result["rows"]
        self.assertEqual([row["status"] for row in result["rows"]], ["ok", "too_small", "ok", "ok"])
        self.assertGreater(a320["annual_rpk_per_million_eur"], 0)
        self.assertEqual(e190["seats"], 100)
        self.assertIsNone(e190["cost_total"])
        for row in (b738, a319):
            self.assertIsNone(row["price_eur"])
            self.assertIsNone(row["price_source"])
            self.assertIsNone(row["annual_rpk_per_million_eur"])
            self.assertGreater(row["cost_total"], 0)

    def test_range_limits_keep_http_success_and_suppress_infeasible_metrics(self):
        status, result = self.get(ip="192.0.2.3", destination="SIN")
        self.assertEqual(status, 200, result)
        for row in result["rows"]:
            with self.subTest(type=row["icao"]):
                self.assertEqual(row["status"], "infeasible", row)
                self.assertTrue(row["limits"])
                self.assertTrue(row["why"])
                self.assertIsNotNone(row["price_eur"])
                self.assertIsNone(row["cost_total"])
                self.assertIsNone(row["rpk"])
                self.assertIsNone(row["annual_rpk_per_million_eur"])

    def test_utilization_and_purchase_price_change_only_capital_productivity(self):
        status, base = self.get(ip="192.0.2.5", types="A320,B738", prices="A320:50000000")
        self.assertEqual(status, 200, base)
        status, varied = self.get(ip="192.0.2.5", types="A320,B738", prices="A320:100000000",
                                  annual_hours="1600")
        self.assertEqual(status, 200, varied)
        old, new = base["rows"][0], varied["rows"][0]
        self.assertEqual(old["cost_total"], new["cost_total"])
        self.assertEqual(old["rpk"], new["rpk"])
        self.assertAlmostEqual(new["annual_rpk_per_million_eur"], old["annual_rpk_per_million_eur"] / 4)

    def test_equal_block_hour_ceiling_scales_whole_flights_and_annual_financials(self):
        status, result = self.get(ip="192.0.2.6", annual_mode="hours", fare_eur="180.50")
        self.assertEqual(status, 200, result)
        self.assertEqual((result["annual_mode"], result["annual_hours"], result["annual_pax"]), ("hours", 3200, None))
        self.assertEqual(result["fare_eur"], 180.5)
        self.assertEqual(result["annual_distribution_basis"], "fare")
        distance = result["route"]["distance_km"]
        for row in result["rows"]:
            with self.subTest(type=row["icao"]):
                self.assertEqual(row["annual_status"], "ok")
                n = math.floor(3200 / row["block_h"])
                pax = 125 * n
                self.assertEqual(row["annual_flights"], n)
                self.assertEqual(row["annual_pax"], pax)
                self.assertAlmostEqual(row["annual_block_h"], row["block_h"] * n)
                self.assertGreaterEqual(row["annual_idle_hours"], 0)
                self.assertLess(row["annual_idle_hours"], row["block_h"])
                self.assertAlmostEqual(row["annual_rpk"], pax * distance)
                self.assertAlmostEqual(row["annual_ask"], row["seats"] * distance * n)
                self.assertAlmostEqual(row["annual_fuel_kg"], row["fuel_kg"] * n)
                self.assertAlmostEqual(row["annual_rpk_per_million_eur"], pax * distance / (row["price_eur"] / 1e6))
                self.assertAlmostEqual(row["annual_revenue_eur"], 180.5 * pax)
                per_flight = {item["item"]: item["eur"] for item in row["cost_items"]}
                per_year = {item["item"]: item["eur"] for item in row["annual_cost_items"]}
                self.assertAlmostEqual(per_year["ownership"], row["lease_eur_month"] * 12)
                self.assertAlmostEqual(per_year["distribution"], row["annual_revenue_eur"] * 0.07)
                self.assertAlmostEqual(per_year["maintenance"], per_flight["maintenance"] * n)
                self.assertAlmostEqual(row["annual_cost_eur"], sum(per_year.values()))
                self.assertAlmostEqual(row["annual_profit_eur"], row["annual_revenue_eur"] - row["annual_cost_eur"])
                self.assertAlmostEqual(row["annual_margin"], row["annual_profit_eur"] / row["annual_revenue_eur"])

    def test_equal_annual_passengers_model_last_partially_loaded_flight(self):
        status, result = self.get(ip="192.0.2.7", annual_mode="passengers", annual_hours="", annual_pax="1001",
                                  fare_eur="210")
        self.assertEqual(status, 200, result)
        self.assertIsNone(result["annual_hours"])
        _, part = self.get(ip="192.0.2.7", pax=1)
        for row, partial in zip(result["rows"], part["rows"]):
            self.assertEqual(row["annual_status"], "ok", row)
            self.assertEqual(row["annual_last_flight_pax"], 1)
            self.assertEqual(row["annual_flights"], 9)
            self.assertEqual(row["annual_pax"], 1001)
            self.assertAlmostEqual(row["annual_fuel_kg"], 8 * row["fuel_kg"] + partial["fuel_kg"])
            self.assertAlmostEqual(row["annual_block_h"], 8 * row["block_h"] + partial["block_h"])
            self.assertEqual(row["annual_revenue_eur"], 1001 * 210)
            self.assertAlmostEqual(row["annual_rpk"], 1001 * result["route"]["distance_km"])
        self.assertNotEqual(result["rows"][0]["annual_block_h"], result["rows"][1]["annual_block_h"])

    def test_equal_flights_use_each_cabins_target_seat_load(self):
        status, result = self.get(ip="192.0.2.50", annual_mode="flights", annual_flights=1200,
                                  annual_hours="", pax="", load_pct="82.5", fare_eur="150")
        self.assertEqual(status, 200, result)
        self.assertEqual((result["annual_mode"], result["annual_flights"], result["load_pct"]),
                         ("flights", 1200, 82.5))
        self.assertIsNone(result["pax"])
        self.assertIsNone(result["annual_hours"])
        for row, pax_per_flight in zip(result["rows"], (155, 140)):
            with self.subTest(type=row["icao"]):
                self.assertEqual(row["annual_status"], "ok", row)
                self.assertEqual(row["annual_flights"], 1200)
                self.assertEqual(row["pax_per_flight"], pax_per_flight)
                self.assertEqual(row["target_pax_per_flight"], pax_per_flight)
                self.assertEqual(row["annual_pax"], pax_per_flight * 1200)
                self.assertAlmostEqual(row["annual_lf"], pax_per_flight / row["seats"])
                self.assertLessEqual(row["annual_lf"], 0.825)
                self.assertAlmostEqual(row["annual_block_h"], row["block_h"] * 1200)
                self.assertEqual(row["annual_revenue_eur"], row["annual_pax"] * 150)
                self.assertAlmostEqual(row["annual_cost_eur"], sum(item["eur"] for item in row["annual_cost_items"]))
                self.assertAlmostEqual(row["annual_margin"], row["annual_profit_eur"] / row["annual_revenue_eur"])

    def test_equal_passenger_target_uses_minimum_flights_for_each_type(self):
        volume = 200001
        status, result = self.get(ip="192.0.2.51", annual_mode="passengers", annual_pax=volume,
                                  annual_hours="", pax="", load_pct="82.5", fare_eur="150")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["annual_pax"], volume)
        self.assertIsNone(result["annual_flights"])
        first, second = result["rows"]
        self.assertEqual([first["annual_flights"], second["annual_flights"]], [1291, 1429])
        self.assertNotEqual(first["annual_block_h"], second["annual_block_h"])
        for index, (row, remainder) in enumerate(zip(result["rows"], (51, 81))):
            with self.subTest(type=row["icao"]):
                self.assertEqual(row["annual_status"], "ok", row)
                full_flights = row["annual_flights"] - 1
                self.assertEqual(row["annual_last_flight_pax"], remainder)
                self.assertEqual(full_flights * row["pax_per_flight"] + remainder, volume)
                self.assertEqual(row["annual_pax"], volume)
                self.assertEqual(row["annual_revenue_eur"], volume * 150)
                self.assertAlmostEqual(row["annual_lf"], volume / (row["annual_flights"] * row["seats"]))
                status, partial = self.get(ip="192.0.2.51", pax=remainder)
                self.assertEqual(status, 200, partial)
                self.assertAlmostEqual(row["annual_fuel_kg"],
                                       full_flights * row["fuel_kg"] + partial["rows"][index]["fuel_kg"])

    def test_equal_flights_reports_required_hours_when_one_aircraft_cannot_fly_them(self):
        status, result = self.get(ip="192.0.2.52", annual_mode="flights", annual_flights="10000",
                                  pax="", load_pct="82.5", fare_eur="150")
        self.assertEqual(status, 200, result)
        for row in result["rows"]:
            self.assertEqual(row["status"], "ok", row)
            self.assertEqual(row["annual_status"], "capacity", row)
            self.assertEqual(row["annual_flights"], 10_000)
            self.assertGreater(row["annual_block_h"], 8784)
            for key in ("annual_pax", "annual_lf", "annual_cost_eur", "annual_revenue_eur", "annual_margin"):
                self.assertIsNone(row[key])

    def test_selected_layout_sets_seats_on_full_and_partial_flights(self):
        volume = 1001
        status, result = self.get(ip="192.0.2.54", annual_mode="passengers", annual_pax=volume,
                                  load_pct="82.5", layouts="b738:max,A320:SU")
        self.assertEqual(status, 200, result)
        scenarios = (("max", 199, 164, 17, 7, "задано"), ("SU", 158, 130, 91, 8, "компоновка SU"))
        for row, (layout, seats, full_pax, partial_pax, flights, source) in zip(result["rows"], scenarios):
            with self.subTest(type=row["icao"]):
                self.assertEqual((row["layout"], row["seats"], row["seats_source"]), (layout, seats, source))
                self.assertEqual(row["annual_status"], "ok", row)
                self.assertEqual((row["pax_per_flight"], row["annual_last_flight_pax"]), (full_pax, partial_pax))
                self.assertEqual(row["annual_flights"], flights)
                self.assertAlmostEqual(row["annual_ask"], flights * seats * result["route"]["distance_km"])
                self.assertAlmostEqual(row["annual_lf"], volume / (seats * flights))
                route_layout = {"seats": seats} if layout == "max" else {"operator": layout}
                status, partial = self.get("/api/route", ip="192.0.2.55", ac=row["icao"],
                                           lf=partial_pax / seats, **route_layout)
                self.assertEqual(status, 200, partial)
                self.assertEqual((partial["route"]["seats"], partial["route"]["pax"]), (seats, partial_pax))
                self.assertAlmostEqual(row["annual_fuel_kg"],
                                       (flights - 1) * row["fuel_kg"] + partial["route"]["fuel_kg"])

    def test_certificate_layout_accepts_passenger_count_above_typical_cabin(self):
        status, result = self.get(ip="192.0.2.56", layouts="B738:max,A320:*", pax=195)
        self.assertEqual(status, 200, result)
        certificate, typical = result["rows"]
        self.assertEqual((certificate["layout"], certificate["status"], certificate["seats"]), ("max", "ok", 199))
        self.assertAlmostEqual(certificate["lf"], 195 / 199)
        self.assertEqual((typical["layout"], typical["status"], typical["seats"]), ("*", "too_small", 170))

    def test_small_annual_target_can_fly_a_partial_leg_despite_nominal_seat_limit(self):
        status, result = self.get(ip="192.0.2.8", types="A320,E190", prices="A320:50000000", annual_mode="passengers",
                                  annual_pax=80)
        self.assertEqual(status, 200, result)
        e190 = result["rows"][1]
        self.assertEqual((e190["status"], e190["annual_status"]), ("too_small", "ok"))
        self.assertEqual((e190["annual_pax"], e190["annual_flights"], e190["annual_last_flight_pax"]), (80, 1, 80))
        self.assertGreater(e190["annual_cost_eur"], 0)
        self.assertIsNone(e190["annual_revenue_eur"])
        self.assertIsNone(e190["annual_profit_eur"])

    def test_annual_calendar_capacity_reports_required_hours_without_realized_economics(self):
        status, result = self.get(ip="192.0.2.9", annual_mode="passengers", annual_pax="1000000", fare_eur="150")
        self.assertEqual(status, 200, result)
        for row in result["rows"]:
            self.assertEqual(row["status"], "ok")
            self.assertEqual(row["annual_status"], "capacity")
            self.assertEqual(row["annual_flights"], 8000)
            self.assertGreater(row["annual_block_h"], 8784)
            for key in ("annual_pax", "annual_cost_eur", "annual_revenue_eur", "annual_margin", "annual_rpk_per_million_eur"):
                self.assertIsNone(row[key])

    def test_annual_cost_at_break_even_and_zero_fare_are_distinct(self):
        status, no_fare = self.get(ip="192.0.2.40", annual_mode="hours")
        self.assertEqual(status, 200, no_fare)
        self.assertEqual(no_fare["annual_distribution_basis"], "break_even")
        status, zero_fare = self.get(ip="192.0.2.40", annual_mode="hours", fare_eur="0")
        self.assertEqual(status, 200, zero_fare)
        self.assertEqual(zero_fare["annual_distribution_basis"], "fare")
        status, no_departures = self.get(ip="192.0.2.40", annual_mode="hours", annual_hours="0.01")
        self.assertEqual(status, 200, no_departures)
        for absent, zero, grounded in zip(no_fare["rows"], zero_fare["rows"], no_departures["rows"]):
            self.assertIsNone(absent["annual_revenue_eur"])
            self.assertIsNone(absent["annual_profit_eur"])
            self.assertEqual(zero["annual_revenue_eur"], 0)
            self.assertAlmostEqual(zero["annual_profit_eur"], -zero["annual_cost_eur"])
            self.assertIsNone(zero["annual_margin"])
            self.assertAlmostEqual(absent["annual_cost_eur"] * 0.93, zero["annual_cost_eur"])
            self.assertEqual(grounded["annual_flights"], 0)
            self.assertEqual(grounded["annual_rpk"], 0)
            self.assertAlmostEqual(grounded["annual_cost_eur"], grounded["annual_ownership_cost_eur"])

    def test_validation(self):
        cases = (("origin", {"origin": "ZZZZ"}), ("destination", {"destination": "FRA"}),
                 ("types", {"types": "A320"}), ("types", {"types": "A320,a320"}),
                 ("types", {"types": "B738,A320,E190,A319,A359"}),
                 ("types", {"types": "A320,ZZZZ", "prices": ""}),
                 ("pax", {"pax": "125.5"}), ("pax", {"pax": "0"}),
                 ("annual_hours", {"annual_hours": "NaN"}), ("annual_hours", {"annual_hours": 8785}),
                 ("prices", {"prices": "A320:inf"}), ("prices", {"prices": "A320:0"}),
                 ("prices", {"prices": "A320:10,a320:100"}), ("prices", {"prices": "E190:1"}),
                 ("layouts", {"layouts": "A320:* ,a320:SU"}), ("layouts", {"layouts": "E190:*"}),
                 ("layouts", {"layouts": "A320:max"}), ("layouts", {"layouts": "B738:SU"}),
                 ("layouts", {"layouts": "A320:"}), ("layouts", {"layouts": "A320"}),
                 ("annual_mode", {"annual_mode": "days"}),
                 ("annual_flights", {"annual_mode": "flights", "load_pct": "82.5", "annual_flights": "12.5"}),
                 ("annual_flights", {"annual_mode": "flights", "load_pct": "82.5", "annual_flights": "1000000001"}),
                 ("load_pct", {"annual_mode": "flights", "annual_flights": "1200"}),
                 ("load_pct", {"annual_mode": "flights", "annual_flights": "1200", "load_pct": "101"}),
                 ("load_pct", {"annual_mode": "passengers", "annual_pax": "200", "load_pct": "NaN"}),
                 ("annual_pax", {"annual_mode": "passengers", "annual_pax": "200.5"}),
                 ("annual_pax", {"annual_mode": "passengers", "annual_pax": "1000000001"}),
                 ("fare_eur", {"annual_mode": "hours", "fare_eur": "-1"}),
                 ("fare_eur", {"annual_mode": "hours", "fare_eur": "NaN"}),
                 ("age", {"age": "-1"}), ("month", {"month": "13"}))
        for i, (field, values) in enumerate(cases, 10):
            with self.subTest(values=values):
                status, result = self.get(ip=f"192.0.2.{i}", **values)
                self.assertEqual(status, 400, result)
                self.assertEqual(result["kind"], "bad_request")
                self.assertEqual(result["field"], field)

    def test_shares_compare_rate_limit(self):
        for _ in range(self.ctx.HEAVY_PER_MIN):
            status, _ = self.get(ip="192.0.2.4", types="")
            self.assertEqual(status, 400)
        self.assertEqual(self.get("/api/compare", ip="192.0.2.4")[0], 429)
