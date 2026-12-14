"""Published BER positioning and international BNE services."""

import json
from pathlib import Path
import unittest

from flightcostapp import categories, charges, serve
from flightcostapp.parsers import airport_charges, openap_aircraft
from flightcostapp.store import Fact, Store


DATA = Path(__file__).resolve().parents[1] / "data" / "charges"
DAY = "2026-12-05"
PUBLIC = {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"}
BRISBANE_BASE = ("YBBN-2026-07-01.json", "YBBN-2026-07-01-passenger.json")
BRISBANE_NEW = "YBBN-2026-07-01-airport-services.json"
BERLIN_NEW = tuple(f"EDDB-{year}-verified-operations.json" for year in range(2026, 2030))
BERLIN_FIXED_NOISE = tuple(f"EDDB-{year}-01-01-noise-protection-fixed.json" for year in range(2027, 2030))


def load(name):
    return airport_charges.parse((DATA / name).read_bytes(), dict(PUBLIC))


class BerlinBrisbaneCharges(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        for name in ("EDDB-2026.json", *BERLIN_FIXED_NOISE, *BRISBANE_BASE):
            self.store.commit_facts(load(name))

    def install_supplements(self):
        return self.store.commit_facts(fact for name in (*BERLIN_NEW, BRISBANE_NEW) for fact in load(name))

    def history(self):
        return {row["id"]: dict(row) for row in self.store.db.execute(
            "SELECT * FROM facts WHERE domain='airport_charge'"
        )}

    def test_import_preserves_every_previous_column_and_editions_do_not_overlap(self):
        earlier = self.history()
        self.assertEqual(self.install_supplements(), {"added": 285, "unchanged": 0, "superseded": 0})
        after = self.history()
        self.assertEqual({key: after[key] for key in earlier}, earlier)
        self.assertEqual(self.install_supplements(), {"added": 0, "unchanged": 285, "superseded": 0})
        for year, amount in ((2026, 2.58), (2027, 2.65), (2028, 2.70), (2029, 2.75)):
            with self.subTest(year=year):
                day = f"{year}-12-05"
                report = {}
                rules = charges.load_rules(self.store, "EDDB", day, report=report)
                self.assertFalse(report["broken"] or report["duplicates"])
                positioning = [r for r in rules if r.code == "parking"]
                self.assertEqual(len(positioning), 7)
                self.assertTrue(all(r.base == "per_positioning" for r in positioning))
                refs = categories.load_specs(self.store, "EDDB", day)
                self.assertEqual([refs[k]["named"]["A320"] for k in ("noise_cat", "noise_cat_dep")], [5, 5])
                power, = [r for r in rules if r.code == "electricity_infra" and r.when["mtow_t"] == [60, 80]]
                self.assertEqual(power.rate, amount)

    def test_invalid_multi_rule_replacement_keeps_each_original_rule(self):
        document = json.loads((DATA / BERLIN_NEW[0]).read_bytes())
        rule = next(r for r in document["rules"] if r["code"] == "parking" and r["when"]["mtow_t"] == [60, 80])
        previous = charges.load_rules(self.store, "EDDB", DAY)
        rule["replaces_rule"][-1] = "EDDB/parking/12345678"
        document["rules"] = [rule]
        self.store.commit_facts(airport_charges.parse(json.dumps(document).encode(), dict(PUBLIC)))
        report = {}
        rules = charges.load_rules(self.store, "EDDB", DAY, report=report)
        self.assertTrue(report["broken"])
        self.assertEqual(rules, previous)

    def serve_route(self, airport, other, day, **conditions):
        calc = serve.Context(self.store, {"sources": {}})
        params = {"origin": airport, "destination": other, "ac": "A320", "seats": 170,
                  "lf": 148 / 170, "month": int(day[5:7]), "as_of": day,
                  "set": "~".join(f"charge_context.{airport}.{key}={value}" for key, value in conditions.items())}
        return calc.route(params)

    def route_reference_facts(self):
        aircraft = openap_aircraft.parse(b"", {"source_id": "test", "today": DAY})
        self.store.commit_facts(fact for fact in aircraft if fact.key.startswith("A320/"))
        self.store.commit_facts([
            Fact("airport", "BER", DAY, value_text="52.3667,13.5033|EDDB|DE|Berlin"),
            Fact("airport", "BCN", DAY, value_text="41.2971,2.0785|LEBL|ES|Barcelona"),
            Fact("airport", "BNE", DAY, value_text="-27.3842,153.1175|YBBN|AU|Brisbane"),
            Fact("airport", "AKL", DAY, value_text="-37.0081,174.7917|NZAA|NZ|Auckland"),
            Fact("aircraft", "A320/mtow_t", DAY, value=78, unit="t"),
            Fact("aircraft", "A320/span_m", DAY, value=35.8, unit="m"),
            Fact("fx", "AUD", DAY, value=1.6),
        ])

    def test_berlin_charges_and_unknown_inputs_through_calculator(self):
        self.install_supplements()
        self.route_reference_facts()
        scope = dict(stand="pier", park_h=1.5, parking_start_local_minute="12:00", arrival_local_minute="11:55",
                     departure_local_minute="13:40", stand_power_fitted=True, docking_fitted=True,
                     nox_lto_kg=11.282, checked_bags=100, waiting_area="main")
        for day, expected, parking, pier in ((DAY, 4154.92804, 492.75, 204.30),
                                             ("2027-01-01", 4136.12624, 540, 245.16)):
            with self.subTest(day=day):
                data = self.serve_route("BER", "BCN", day, **scope)
                lines = data["charge_lines"]
                self.assertAlmostEqual(sum(v for key, v in lines.items() if key.startswith("EDDB/")), expected)
                self.assertAlmostEqual(lines["EDDB/parking"], parking)
                self.assertAlmostEqual(lines["EDDB/parking_pier"], pier)
                self.assertEqual(data["charge_gaps"]["EDDB"]["lost_codes"], [])
        missing = {key: value for key, value in scope.items()
                   if key not in {"stand", "departure_local_minute", "nox_lto_kg", "checked_bags"}}
        gap = self.serve_route("BER", "BCN", DAY, **missing)["charge_gaps"]["EDDB"]
        self.assertTrue({"parking_pier", "emission", "baggage_processing"} <= set(gap["lost_codes"]))
        self.assertEqual(gap["partial_codes"], ["noise"])

    def test_berlin_midnight_rules_and_2027_operator_example(self):
        self.install_supplements()
        scenario = dict.fromkeys(charges.CONDITION_KEYS) | {
            **charges.EVENT_COUNTS, "mtow_t": 78, "park_h": 2.0, "stand": "pier", "pax": 148,
            "carrier_type": "passenger", "flight": "EEA", "dest": "schengen", "pax_type": "local",
            "parking_start_local_minute": 22 * 60, "arrival_local_minute": 22 * 60,
            "departure_local_minute": 0, "noise_cat": 5, "noise_cat_dep": 5,
            "stand_power_fitted": True, "docking_fitted": True, "waiting_area": "main",
            "nox_lto_kg": 11.282, "checked_bags": 0,
        }
        old = charges.evaluate(charges.load_rules(self.store, "EDDB", DAY), scenario)
        self.assertAlmostEqual(old["noise"], 112.48 * 8)
        self.assertAlmostEqual(old["parking"], (4 * 42.85 + 5 * 64.27 + 3 * 85.70) / 2)
        self.assertAlmostEqual(old["parking_pier"], 12 * 22.70 / 2)
        self.assertAlmostEqual(old["docking"], 12.85)
        rules = charges.load_rules(self.store, "EDDB", "2027-01-01")
        new = charges.evaluate(rules, scenario)
        self.assertAlmostEqual(new["noise"], 123.73 * 7)
        daily = next(r.rate for r in rules if r.code == "parking" and r.when["mtow_t"] == [60, 80])
        self.assertAlmostEqual(new["parking"], daily)
        self.assertAlmostEqual(new["parking_pier"], 12 * 27.24)
        example = charges.evaluate(rules, {**scenario, "parking_start_local_minute": 600, "park_h": 254 / 60})
        self.assertAlmostEqual(sum(example[code] for code in ("parking", "parking_pier", "electricity_infra", "docking")),
                               2300.26)

    def test_brisbane_runway_clock_cuss_and_estimates_through_calculator(self):
        self.install_supplements()
        self.route_reference_facts()
        conditions = {"cuss_supplies_charged": False, "stand": "pier"}
        for duration, parking in ((1, 0), (3, 0), (181 / 60, 8.58), (241 / 60, 17.16)):
            with self.subTest(duration=duration):
                data = self.serve_route("BNE", "AKL", DAY, **conditions, runway_turn_h=duration,
                                        parking_standard_rate=True)
                self.assertAlmostEqual(data["charge_lines"]["YBBN/parking"] * 1.6, parking)
                self.assertAlmostEqual(sum(v * 1.6 for k, v in data["charge_lines"].items() if k.startswith("YBBN/")),
                                       19171.92 + parking)
                self.assertNotIn("YBBN", data["charge_estimates"])
        unknown = self.serve_route("BNE", "AKL", DAY, **conditions)
        self.assertEqual(set(unknown["charge_estimates"]["YBBN"]), {"parking"})
        special = self.serve_route("BNE", "AKL", DAY, **conditions, runway_turn_h=6, parking_standard_rate=False)
        self.assertEqual(set(special["charge_estimates"]["YBBN"]), {"parking"})
        future = self.serve_route("BNE", "AKL", "2027-01-01", **conditions, runway_turn_h=1)
        self.assertEqual(set(future["charge_estimates"]["YBBN"]), {"security"})
        charged = self.serve_route("BNE", "AKL", DAY, runway_turn_h=1, cuss_supplies_charged=True,
                                   boarding_passes_printed=2, baggage_tags_printed=3, kiosk_receipts_printed=4)
        self.assertAlmostEqual(charged["charge_lines"]["YBBN/cuss"] * 1.6, 0.65)
        with self.assertRaisesRegex(ValueError, "целое количество"):
            charges.parse_context_value("checked_bags", "10.5")
