"""Finavia's published EFHK day turnaround, slots and short-stay parking."""

from pathlib import Path
from types import SimpleNamespace
import unittest

from flightcostapp import charges, econ, serve
from flightcostapp.parsers import airport_charges, openap_aircraft
from flightcostapp.store import Fact, Store


DAY = "2026-12-04"
TARIFFS = Path(__file__).resolve().parents[1] / "data" / "charges"
SOURCE = {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"}


class HelsinkiCharges(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        for name in ("EFHK-2026.json", "EFHK-2027-updates.json"):
            self.store.commit_facts(airport_charges.parse((TARIFFS / name).read_bytes(), SOURCE))
        self.additions = airport_charges.parse(
            (TARIFFS / "EFHK-2026-slot-short-parking.json").read_bytes(), SOURCE,
        )
        aircraft = openap_aircraft.parse(b"", {"source_id": "test", "today": DAY})
        self.store.commit_facts(fact for fact in aircraft if fact.key.startswith("A320/"))
        self.store.commit_facts([
            Fact("airport", "HEL", DAY, value_text="60.3172,24.9633|EFHK|FI|Helsinki"),
            Fact("airport", "FRA", DAY, value_text="50.0333,8.5706|EDDF|DE|Frankfurt"),
            Fact("aircraft", "A320/mtow_t", DAY, value=78, unit="t"),
        ])
        self.server = serve.Context(self.store, {"sources": {}})

    def route(self, **context):
        conditions = {
            "arrival_local_minute": "12:00",
            "departure_local_minute": "14:00",
            "pfc_pax": 148,
            "park_h": 2,
            "stand": "pier",
            "stand_power_fitted": True,
            **context,
        }
        result = self.server.route({
            "origin": "HEL", "destination": "FRA", "ac": "A320",
            "seats": 170, "lf": 148 / 170, "as_of": DAY,
            "set": "~".join(f"charge_context.HEL.{key}={value}"
                            for key, value in conditions.items() if value is not None),
        })
        self.assertEqual(result["route"]["pax"], 148)
        return result

    def test_supplement_adds_three_facts_without_changing_live_or_future_facts(self):
        def history():
            return {row["id"]: tuple(row) for row in self.store.db.execute(
                "SELECT * FROM facts WHERE domain = 'airport_charge'"
            )}

        before = history()
        self.assertEqual(len(self.additions), 3)
        self.assertEqual(self.store.commit_facts(self.additions),
                         {"added": 3, "superseded": 0, "unchanged": 0})
        after = history()
        self.assertEqual(len(after), len(before) + 3)
        self.assertEqual({key: after[key] for key in before}, before)
        for fact in self.additions:
            self.assertIsNone(self.store.get("airport_charge", fact.key, "2025-12-31"))
            self.assertIsNotNone(self.store.get("airport_charge", fact.key, "2026-12-31"))
            self.assertIsNone(self.store.get("airport_charge", fact.key, "2027-01-01"))

    def test_daytime_a320_pier_keeps_existing_lines_and_matches_finavia(self):
        before = self.route()
        self.store.commit_facts(self.additions)
        after = self.route()
        self.assertEqual({key: value for key, value in after["charge_lines"].items() if value},
                         {key: value for key, value in before["charge_lines"].items() if value}
                         | {"EFHK/slot_coordination": 1.45})
        self.assertNotIn("EFHK", after["charge_estimates"])
        gaps = after["charge_gaps"]["EFHK"]
        self.assertEqual(gaps["lost_codes"], [])
        self.assertIn("parking", gaps["calculated_codes"])
        self.assertNotIn("parking", gaps["priced_codes"])
        expected = {
            "landing": 494.09, "passenger": 1740.48, "security": 927.96,
            "security_state": 133.20, "prm": 81.40, "electricity_infra": 21.84,
            "slot_coordination": 1.45,
        }
        for article, amount in expected.items():
            with self.subTest(article=article):
                self.assertAlmostEqual(after["charge_lines"][f"EFHK/{article}"], amount)
        total = sum(v for code, v in after["charge_lines"].items() if code.startswith("EFHK/"))
        self.assertAlmostEqual(total, 3400.42)

    def test_short_parking_boundary_and_unknown_duration(self):
        self.store.commit_facts(self.additions)
        for hours, expected in ((None, None), (0, None), (1.999, 0), (2, 0), (2.001, 122.46)):
            with self.subTest(hours=hours):
                result = self.route(park_h=hours)
                lines = result["charge_lines"]
                gaps = result["charge_gaps"]["EFHK"]
                if expected is None:
                    self.assertNotIn("parking", gaps["calculated_codes"])
                    self.assertIn("park_h", gaps["missing_input"])
                else:
                    self.assertIn("parking", gaps["calculated_codes"])
                    self.assertAlmostEqual(lines.get("EFHK/parking", 0), expected)

    def test_power_fitted_is_independent_of_stand_type_and_short_parking(self):
        self.store.commit_facts(self.additions)
        for stand in ("pier", "apron"):
            for fitted in (True, False, None):
                with self.subTest(stand=stand, fitted=fitted):
                    result = self.route(stand=stand, stand_power_fitted=fitted)
                    lines = result["charge_lines"]
                    gaps = result["charge_gaps"]["EFHK"]
                    self.assertIn("parking", gaps["calculated_codes"])
                    self.assertEqual("electricity_infra" in gaps["calculated_codes"], fitted is not None)
                    if fitted is None:
                        self.assertNotIn("EFHK/electricity_infra", lines)
                    else:
                        self.assertAlmostEqual(lines.get("EFHK/electricity_infra", 0),
                                               21.84 if fitted else 0)
                    self.assertEqual("stand_power_fitted" in gaps["missing_input"], fitted is None)
                    self.assertEqual("electricity_infra" in gaps["lost_codes"], fitted is None)

    def test_unknown_stand_does_not_infer_apron_supervision(self):
        self.store.commit_facts(self.additions)
        result = self.route(stand=None, stand_power_fitted=None)
        lines = result["charge_lines"]
        gaps = result["charge_gaps"]["EFHK"]
        self.assertNotIn("EFHK/pax_supervision", lines)
        self.assertNotIn("EFHK/electricity_infra", lines)
        self.assertIn("stand", gaps["missing_input"])
        self.assertIn("stand_power_fitted", gaps["missing_input"])
        self.assertIn("pax_supervision", gaps["lost_codes"])
        self.assertIn("electricity_infra", gaps["lost_codes"])
        apron = self.route(stand="apron", stand_power_fitted=False)
        self.assertAlmostEqual(apron["charge_lines"]["EFHK/pax_supervision"], 54.40)
        self.assertIn("electricity_infra", apron["charge_gaps"]["EFHK"]["calculated_codes"])
        self.assertNotIn("electricity_infra", apron["charge_gaps"]["EFHK"]["priced_codes"])

    def test_slot_uses_landing_count_for_all_weight_bands(self):
        self.store.commit_facts(self.additions)
        slot = [rule for rule in charges.load_rules(self.store, "EFHK", DAY)
                if rule.code == "slot_coordination"]
        for mtow in (1, 4, 20, 78, 250):
            for legs, expected in (([("EDDF", "EFHK")], 1.45),
                                   ([("EFHK", "EDDF")], 0),
                                   ([("EFHK", "EDDF"), ("EDDF", "EFHK")], 1.45)):
                with self.subTest(mtow=mtow, legs=legs):
                    events = econ.rotation_events("EFHK", legs)
                    context = econ.charge_context(
                        {"icao": "EFHK", "country": "FI"}, {"icao": "EDDF", "country": "DE"},
                        SimpleNamespace(icao="A320", mtow_t=mtow, seats=170),
                        pax=148, month=12, events=events,
                    )
                    out = charges.evaluate(slot, context)
                    self.assertAlmostEqual(out.get("slot_coordination", 0), expected)
