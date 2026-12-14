"""Malta's day, mixed-night and short-parking tariff with preserved facts."""

import json
from pathlib import Path
import unittest

from flightcostapp import charges, econ
from flightcostapp.parsers.airport_charges import parse
from flightcostapp.store import Store


DAY = "2026-12-04"
CHARGES = Path(__file__).resolve().parents[1] / "data" / "charges"
SUPPLEMENT = CHARGES / "LMML-2026-night-short-parking.json"


def load_document(blob):
    return parse(blob, {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"})


class MaltaTariffSupplement(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        self.store.commit_facts(load_document((CHARGES / "LMML-2026.json").read_bytes()))
        self.added = load_document(SUPPLEMENT.read_bytes())

    def quote(self, arrival="12:00", departure="14:00", *, month=12, hours=2, rotation=True):
        legs = [("EDDF", "LMML")]
        if rotation:
            legs.append(("LMML", "EDDF"))
        loading, report = {}, {}
        rules = charges.load_rules(self.store, "LMML", DAY, report=loading)
        ctx = dict.fromkeys(charges.CONDITION_KEYS) | econ.rotation_events("LMML", legs) | {
            "mtow_t": 78, "pax": 148, "pfc_pax": 148, "pax_type": "local", "ac_group": 1,
            "month": month, "park_h": hours, "occupied_area_m2": 35.8 * 37.6,
            "arrival_local_minute": None if arrival is None else charges.parse_context_value(
                "arrival_local_minute", arrival),
            "departure_local_minute": None if departure is None else charges.parse_context_value(
                "departure_local_minute", departure),
        }
        out = charges.evaluate(rules, ctx, report=report, unpriced=loading["unpriced"],
                               unknown_estimate_inputs=("park_h",) if hours == 0 else ())
        return out, report

    def test_day_supplement_preserves_history_and_existing_amounts(self):
        def history():
            return {row["id"]: dict(row) for row in self.store.db.execute(
                "SELECT * FROM facts WHERE domain='airport_charge'"
            )}

        before = history()
        self.assertIn("landing_night", self.quote()[1]["lost_codes"])
        self.assertEqual(self.store.commit_facts(self.added),
                         {"added": 16, "unchanged": 0, "superseded": 0})
        after = history()
        self.assertEqual({key: after[key] for key in before}, before)
        out, report = self.quote(hours=6)
        self.assertEqual(report["lost_codes"], [])
        self.assertEqual(report["unpriced"], [])
        self.assertEqual(set(report["calculated_codes"]),
                         {"landing", "landing_night", "passenger", "parking", "security", "prm"})
        self.assertAlmostEqual(sum(out.values()), 3163.50)

    def test_mixed_rotation_has_one_markup_and_ambiguous_rotations_still_show_gap(self):
        self.store.commit_facts(self.added)
        confirmed = [(1, "05:59", "06:01"), (12, "18:59", "19:01"),
                     (7, "04:59", "05:01"), (7, "19:59", "20:01")]
        for month, arrival, departure in confirmed:
            with self.subTest(month=month, arrival=arrival, departure=departure):
                out, report = self.quote(arrival, departure, month=month)
                self.assertAlmostEqual(out["landing_night"], 70.115)
                self.assertEqual(report["unpriced"], [])
        for arrival, departure in [("21:00", "23:00"), ("12:00", "19:00"), ("12:00", None)]:
            with self.subTest(arrival=arrival, departure=departure):
                out, report = self.quote(arrival, departure)
                self.assertNotIn("landing_night", out)
                self.assertIn("landing_night", report["lost_codes"])
        out, report = self.quote("18:59", "19:01", rotation=False)
        self.assertNotIn("landing_night", out)
        self.assertIn("landing_night", report["lost_codes"])

    def test_confirmed_zero_does_not_replace_other_parking_cases(self):
        self.store.commit_facts(self.added)
        for hours, expected in [(0, None), (6.0001, 13.50), (24, 13.50), (24.0001, None)]:
            with self.subTest(hours=hours):
                out, report = self.quote(hours=hours)
                self.assertEqual(out.get("parking"), expected)
                self.assertEqual(any(e["code"] == "parking" and e.get("estimate")
                                     for e in report["unpriced"]), expected is None)

    def test_exact_resolution_cannot_dismiss_another_notice_for_the_same_code(self):
        self.store.commit_facts(self.added)
        separate_notice = {
            "code": "landing_night", "reason": "another unresolved rule",
            "_fact_key": "LMML/_unpriced/aabbccdd",
        }
        rule = charges.Rule("landing_night", "per_movement", 0,
                            resolves_unpriced="LMML/_unpriced/848513d2")
        ctx = dict.fromkeys(charges.CONDITION_KEYS)
        report = {}
        charges.evaluate([rule], ctx, report=report, unpriced=[separate_notice])
        self.assertEqual(report["partial_codes"], ["landing_night"])
        self.assertEqual(report["unpriced"], [{"code": "landing_night", "reason": "another unresolved rule"}])

    def test_parser_refuses_cross_airport_resolution(self):
        document = json.loads(SUPPLEMENT.read_bytes())
        document["rules"][1]["resolves_unpriced"] = "EFHK/_unpriced/aabbccdd"
        with self.assertRaisesRegex(ValueError, "resolves_unpriced"):
            load_document(json.dumps(document).encode())
