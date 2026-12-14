"""Avinor mass bands, per-movement rounding and local time inputs."""
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from flightcostapp import charges, econ, serve
from flightcostapp.parsers import airport_charges, openap_aircraft
from flightcostapp.store import Fact, Store


DAY = "2026-02-01"
ENKR = {"icao": "ENKR", "country": "NO"}
ENGM = {"icao": "ENGM", "country": "NO"}
TARIFFS = Path(charges.__file__).resolve().parents[1] / "data" / "charges"


def load_avinor_documents(store):
    for icao in ("ENGM", "ENKR"):
        files = sorted(TARIFFS.glob(f"{icao}-*.json"))
        facts = airport_charges.parse(
            b"\n".join(path.read_bytes() for path in files),
            {"source_id": "airport_charges_tier1"},
        )
        store.commit_facts(facts)


def context(mtow=78.0, events=None, **inputs):
    aircraft = SimpleNamespace(icao="A320", mtow_t=mtow, mlw_t=66.0, seats=170)
    return econ.charge_context(
        ENKR, ENGM, aircraft, pax=148, month=2, carrier_type="passenger",
        events=charges.EVENT_COUNTS if events is None else events, **inputs,
    )


class AvinorCharges(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        load_avinor_documents(self.store)

    def rules(self, icao):
        return [
            rule for rule in charges.load_rules(self.store, icao, DAY)
            if rule.code in {"landing", "night_movement", "parking"}
        ]

    def test_started_tonnes_and_nearest_nok(self):
        cases = (
            (75.000, 8349, 5844),
            (75.001, 8410, 5887),
            (78.000, 8531, 5971),
            (150.000, 12887, 9021),
            (150.001, 12911, 9037),
        )
        for mtow, engm, enkr in cases:
            for icao, expected in (("ENGM", engm), ("ENKR", enkr)):
                with self.subTest(icao=icao, mtow=mtow):
                    out = charges.evaluate(
                        self.rules(icao),
                        context(mtow, arrival_local_minute=360, departure_local_minute=360),
                        fx=lambda _: 10,
                    )
                    self.assertAlmostEqual(out["landing"], expected / 10)
                    self.assertNotIn("night_movement", out)

    def test_night_is_charged_per_event_and_rounded_before_fx(self):
        cases = (
            ("00:00", "06:00", 2986),
            ("06:00", "05:59", 2986),
            ("05:59", "00:00", 5972),
            ("06:00", "06:00", 0),
        )
        for arrival, departure, expected in cases:
            with self.subTest(arrival=arrival, departure=departure):
                conditions = charges.parse_context_sets([
                    f"charge_context.ENKR.arrival_local_minute={arrival}",
                    f"charge_context.ENKR.departure_local_minute={departure}",
                ])["ENKR"]
                out = charges.evaluate(
                    self.rules("ENKR"), context(**conditions), fx=lambda _: 10,
                )
                self.assertAlmostEqual(out.get("night_movement", 0), expected / 10)
                self.assertAlmostEqual(out["landing"], 597.1)

    def test_route_accepts_separate_time_inputs_per_airport(self):
        aircraft = openap_aircraft.parse(b"", {"source_id": "test", "today": DAY})
        self.store.commit_facts(fact for fact in aircraft if fact.key.startswith("A320/"))

        def fact(domain, key, **values):
            return Fact(
                domain=domain, key=key, valid_from=DAY, source_id="test",
                extracted_by="test", **values,
            )

        self.store.commit_facts([
            fact("airport", "KKN", value_text="69.7258,29.8913|ENKR|NO|Kirkenes"),
            fact("airport", "OSL", value_text="60.1939,11.1004|ENGM|NO|Oslo"),
            fact("aircraft", "A320/mtow_t", value=78, unit="t"),
            fact("fx", "NOK", value=10, unit="NOK/EUR"),
        ])
        route = serve.Context(self.store, {"sources": {}})
        out = route.route({
            "origin": "KKN", "destination": "OSL", "ac": "A320",
            "seats": "170", "lf": "0.87", "as_of": DAY,
            "set": "charge_context.KKN.arrival_local_minute=00:00~"
                   "charge_context.KKN.departure_local_minute=06:00~"
                   "charge_context.KKN.pfc_pax=148~"
                   "charge_context.ENGM.arrival_local_minute=06:00~"
                   "charge_context.ENGM.departure_local_minute=06:00",
        })
        self.assertAlmostEqual(out["charge_lines"]["ENKR/landing"], 597.1)
        self.assertAlmostEqual(out["charge_lines"]["ENGM/landing"], 853.1)
        self.assertAlmostEqual(out["charge_lines"]["ENKR/night_movement"], 298.6)
        self.assertNotIn("ENGM/night_movement", out["charge_lines"])
        self.assertEqual(out["charge_lines"]["ENKR/parking"], 0)
        self.assertFalse(out["charge_gaps"]["ENKR"]["missing_input"])

    def test_arrival_only_has_no_takeoff_charge(self):
        events = econ.rotation_events("ENKR", [("ENGM", "ENKR")])
        report = {}
        out = charges.evaluate(
            self.rules("ENKR"), context(events=events, arrival_local_minute=0),
            fx=lambda _: 1, report=report,
        )
        self.assertEqual(out.get("landing", 0), 0)
        self.assertEqual(out["night_movement"], 2986)
        self.assertNotIn("departure_local_minute", report["missing_input"])

    def test_legacy_context_without_times_keeps_base_and_reports_unknown(self):
        ctx = context()
        ctx.pop("arrival_local_minute")
        ctx.pop("departure_local_minute")
        report = {}
        out = charges.evaluate(self.rules("ENKR"), ctx, fx=lambda _: 1, report=report)
        self.assertEqual(out["landing"], 5971)
        self.assertNotIn("night_movement", out)
        self.assertEqual(
            set(report["missing_input"]),
            {"arrival_local_minute", "departure_local_minute"},
        )

    def test_parking_included_suppresses_regional_parking_estimate(self):
        load_report, report = {}, {}
        rules = charges.load_rules(self.store, "ENKR", DAY, report=load_report)
        out = charges.evaluate(
            rules, context(arrival_local_minute=360, departure_local_minute=360, pfc_pax=148),
            fx=lambda _: 1, report=report, unpriced=load_report["unpriced"],
        )
        self.assertEqual(out.get("parking", 0), 0)
        self.assertIn("parking", report["calculated_codes"])
        self.assertNotIn("parking", {entry["code"] for entry in report["unpriced"]})

    def test_mass_bands_validated_and_stored_with_rule(self):
        landing, = [rule for rule in self.rules("ENGM") if rule.code == "landing"]
        self.assertEqual([tuple(band) for band in landing.mass_bands],
                         [(6, 1), (75, 0.5), (150, 0.2)])
        self.assertEqual(landing.round_amount, "nearest_unit")
        self.assertFalse(charges.self_check([landing]))
        for invalid in (
            [[6, 1], [6, 0.5]], [[75, 1], [6, 0.5]], [[6, -1]], [[-6, 1]],
        ):
            with self.subTest(bands=invalid):
                self.assertTrue(charges.self_check([replace(landing, mass_bands=invalid)]))

    def test_legacy_engm_landing_facts_are_replaced_on_effective_date(self):
        legacy = (
            ("ff67c1e7", 121, "per_tonne_mtow", 0),
            ("cd370d4f", -60.5, "per_tonne_above", 75),
            ("c60a9b15", -36.3, "per_tonne_above", 150),
        )
        for suffix, rate, base, threshold in legacy:
            rule = charges.Rule(
                code="landing", base=base, rate=rate, currency="NOK",
                events="takeoff", threshold=threshold,
            )
            self.store.commit_facts([Fact(
                domain="airport_charge", key=f"ENGM/landing/{suffix}", value=rate,
                value_text=rule.to_json(), unit=base, currency="NOK", valid_from=DAY,
                source_id="airport_charges_tier1", extracted_by="test",
            )])
        ctx = {"source_id": "airport_charges_tier1"}
        facts = airport_charges.parse((TARIFFS / "ENGM-2026.json").read_bytes(), ctx)
        self.store.retire_missing(
            "airport_charge", ctx["source_id"], prefixes=ctx["parsed_prefixes"],
            keep={fact.key for fact in facts}, as_of=None,
        )
        old_keys = {f"ENGM/landing/{suffix}" for suffix, *_ in legacy}
        current = self.store.current("airport_charge", DAY, prefixes=["ENGM/"])
        self.assertTrue(old_keys.isdisjoint(current))
        retained = {
            row["key"]: row["valid_to"]
            for row in self.store.db.execute(
                "SELECT key, valid_to FROM facts WHERE key LIKE 'ENGM/landing/%'"
            )
            if row["key"] in old_keys
        }
        self.assertEqual(retained, dict.fromkeys(old_keys, DAY))

    def test_local_time_input_is_a_minute_within_day(self):
        key = "arrival_local_minute"
        self.assertEqual(charges.parse_context_value(key, "00:00"), 0)
        self.assertEqual(charges.parse_context_value(key, "23:59"), 1439)
        for value in ("24:00", "05:60", "-1", "1440", "359.5", True):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                charges.parse_context_value(key, value)


if __name__ == "__main__":
    unittest.main()
