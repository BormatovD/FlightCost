"""Regression cases for fuel units, weight variants and payload checks."""
import json
import unittest
from dataclasses import replace

from flightcostapp import fuel, passports
from flightcostapp.parsers import aircraft_user, openap_aircraft


class TestPassports(unittest.TestCase):
    def test_reference_units_and_variant(self):
        spec = passports.verified("B3XM", 90000)
        self.assertEqual((spec["fuel_l"], spec["fuel_kg"]), (25816, 20730))
        self.assertFalse(passports.verified("B3XM", 82000))
        self.assertFalse(passports.verified("USER:B3XM", 90000))
        self.assertFalse(passports.verified("E170", 39000))
        self.assertEqual(passports.verified("B77W", 351500)["fuel_kg"], 145570)

    def test_import(self):
        facts = openap_aircraft.parse(b"", dict(source_id="aircraft_openap", today="2026-12-12"))
        rec = {f.key: f for f in facts}
        self.assertEqual(len(facts), len(rec))
        self.assertEqual(rec["B3XM/fuel_capacity_t"].value, 20.73)
        self.assertEqual(rec["B3XM/fuel_capacity_l"].unit, "l")
        self.assertIn("boeing.com", rec["B3XM/mzfw_t"].source_note)
        self.assertEqual(rec["A320/fuel_capacity_t"].confidence, "derived")
        self.assertAlmostEqual(rec["A320/fuel_capacity_t"].value, 24.209 * .785)
        self.assertEqual(fuel.airframe_from_openap("B3XM").mfc_kg, 20730)

    def test_every_registered_variant_reaches_reference_import(self):
        facts = openap_aircraft.parse(b"", dict(source_id="aircraft_openap", today="2026-12-14"))
        for path in (passports.PATH.parent / "catalog").glob("*.json"):
            facts.extend(aircraft_user.parse(path.read_bytes(), {"source_id": aircraft_user.CATALOG}))
        imported = {f.key: f for f in facts if f.extracted_by == "manufacturer_passport@1"}
        for ac, spec in json.loads(passports.PATH.read_text()).items():
            with self.subTest(ac=ac):
                self.assertAlmostEqual(imported[ac + "/fuel_capacity_t"].value * 1000, spec["fuel_kg"])
                self.assertAlmostEqual(imported[ac + "/mlw_t"].value * 1000, spec["mlw_kg"])
                if spec["mzfw_kg"]:
                    self.assertAlmostEqual(imported[ac + "/mzfw_t"].value * 1000, spec["mzfw_kg"])
                if spec.get("fuel_l"):
                    self.assertEqual(imported[ac + "/fuel_capacity_l"].value, spec["fuel_l"])

    def test_large_tank_exception_is_unit_specific(self):
        from flightcostapp.refresh import load_registry
        from flightcostapp.validate import _check
        from flightcostapp.store import Fact
        from unittest.mock import Mock
        store = Mock()
        store.latest_before.return_value = None
        rules = load_registry()["sources"]["aircraft_openap"]["validators"]
        fact = Fact(domain="aircraft", key="A388/fuel_capacity_l", value=323546,
                    unit="l", source_id="aircraft_openap", valid_from="2026-12-12")
        for item, high in ((fact, False), (replace(fact, unit="t"), True),
                           (replace(fact, value=400000), True)):
            findings = _check([item], rules, store, "aircraft", None)
            self.assertEqual(any(e.code == "range.high" for e in findings), high)

    def test_user_has_priority(self):
        fields = dict.fromkeys(aircraft_user.REQUIRED, 10)
        fields.update(mtow_t=90, oew_t=40, fuel_capacity_t=18, mzfw_t=64)
        doc = dict(icao="B3XM", valid_from="2026-12-12", source="test", publisher="test",
                   source_url="https://example.org", checked_at="2026-12-12", fields=fields)
        facts = aircraft_user.parse(json.dumps(doc).encode(), {"source_id": "aircraft_user"})
        self.assertEqual({f.key:f.value for f in facts}["B3XM/fuel_capacity_t"], 18)

    def test_each_bound_and_exact_limit(self):
        f = fuel.Airframe("A320", 40000, 78000, 19000)
        mass = fuel.pax_mass("A320", 78)[0]
        dry = 40000 + 150 * mass
        for key, frame in (
            ("mzfw", replace(f, mzfw_kg=dry)),
            ("mlw", replace(f, mlw_kg=dry + 2000)),
            ("mtow", replace(f, mtow_kg=dry + 12000)),
        ):
            self.assertTrue(fuel.mass_limits(frame, 150, 10000, 2000, taxi_in_min=0).ok)
            r = fuel.mass_limits(frame, 151, 10000, 2000, taxi_in_min=0)
            self.assertEqual(r.max_pax, 150)
            self.assertEqual([x["key"] for x in r.limits], [key])
        self.assertTrue(fuel.mass_limits(f, 0, 17000, 2000).ok)
        self.assertEqual(fuel.mass_limits(f, 0, 17001, 2000).limits[0]["key"], "fuel_capacity")
        self.assertFalse(fuel.mass_limits(replace(f, mlw_kg=dry + 2000), 150, 10000, 2000).ok)

    def test_empirical_cannot_bypass_tanks(self):
        frame = fuel.Airframe("A320", 40000, 78000, 1000)
        burn = fuel.fit_burn([(1., 2500.), (2., 4500.)])
        r = fuel.trip_fuel("A320", 900, 0, frame=frame, burn=burn)
        self.assertEqual(r.feasible.limits[0]["key"], "fuel_capacity")

class FrankfurtRange(unittest.TestCase):
    def test_a320_standard_tanks_exclude_boston_and_montreal(self):
        # FRA snapshot, 2026-12-26. Even the empty flights require more than
        # the standard CFM tank capacity. Only tank mass changes in this test.
        spec = passports.verified("A320", 78000)
        frame = replace(fuel.airframe_from_openap("A320"), oew_kg=42600,
                        mtow_kg=78000, mlw_kg=66000, mzfw_kg=62500)
        self.assertAlmostEqual(frame.mfc_kg, spec["fuel_l"] * .785)
        for dest, trip, reserve in (("BOS", 17860.91, 1825.26), ("YUL", 17738.41, 1819.84)):
            with self.subTest(dest=dest):
                limited = fuel.mass_limits(frame, 0, trip, reserve)
                self.assertFalse(limited.ok)
                self.assertEqual([x["key"] for x in limited.limits], ["fuel_capacity"])
                self.assertTrue(fuel.mass_limits(replace(frame, mfc_kg=24210), 0, trip, reserve).ok)
