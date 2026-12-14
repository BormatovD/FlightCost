"""Published Aena parking and recovery surcharge for the five airports."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from flightcostapp import charges, econ, serve
from flightcostapp.parsers import airport_charges, openap_aircraft
from flightcostapp.store import Fact, Store


DAY = "2026-12-04"
DATA = Path(__file__).resolve().parents[1] / "data" / "charges"
PRICES = {
    "LEMD": (82.510740, 160.669200),
    "LEBL": (78.707304, 145.668666),
    "LEPA": (77.989392, 128.107608),
    "GCLP": (77.989392, 128.107608),
    "GCTS": (77.989392, 128.107608),
}


def parse_file(name):
    return parse_document((DATA / name).read_bytes())


def parse_document(blob):
    return airport_charges.parse(blob, {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"})


class AenaCharges(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        for code in PRICES:
            self.store.commit_facts(parse_file(f"{code}-2026.json"))
        self.additions = [fact for code in PRICES for fact in parse_file(f"{code}-2026-aena-parking.json")]

    def quote(self, airport="LEPA", stand="apron", hours=1.5, start="12:00", *, mtow=78, noise=4,
              night=False, other_charges=()):
        loading, report = {}, {}
        rules = charges.load_rules(self.store, airport, DAY, report=loading)
        context = econ.charge_context(
            {"icao": airport, "country": "ES"}, {"icao": "EDDF", "country": "DE"},
            SimpleNamespace(icao="A320", mtow_t=mtow, seats=170), pax=148, month=12,
            events=charges.EVENT_COUNTS,
            stand=stand, park_h=hours, noise_cat=noise, parking_start_local_minute=start,
        )
        context["night"] = night
        out = charges.evaluate(rules + list(other_charges), context, report=report,
                               unpriced=loading["unpriced"])
        return out, report

    def test_supplements_preserve_history_and_charge_one_stand_and_one_border_fee(self):
        def history():
            return {row["id"]: dict(row) for row in self.store.db.execute(
                "SELECT * FROM facts WHERE domain='airport_charge'"
            )}

        before = history()
        self.assertEqual(self.store.commit_facts(self.additions), {"added": 25, "superseded": 0, "unchanged": 0})
        after = history()
        self.assertEqual({key: after[key] for key in before}, before)
        for airport, (remote, bridge) in PRICES.items():
            for stand, code, amount in (("apron", "parking", remote), ("pier", "parking_pier", bridge)):
                with self.subTest(airport=airport, stand=stand):
                    out, report = self.quote(airport, stand)
                    self.assertAlmostEqual(out[code], amount)
                    self.assertEqual(set(out).intersection({"parking", "parking_pier"}), {code})
                    self.assertEqual(report["lost_codes"], [])
                    self.assertIn("noise", report["calculated_codes"])
                    self.assertAlmostEqual(out["border"], (sum(out.values()) - out["border"]) * .0012)

    def test_remote_parking_free_night_and_daily_caps(self):
        self.store.commit_facts(self.additions)
        for hours, start, mtow, amount in [
            (15 / 60, "12:00", 78, 12.998232), (16 / 60, "12:00", 78, 25.996464),
            (7, "23:30", 78, 51.992928), (6, "00:00", 78, 0),
            (24, "12:00", 250, 2227.74), (48, "12:00", 250, 3441.92),
            (24.25, "12:00", 250, 2227.74 + .166644 * 250),
        ]:
            with self.subTest(hours=hours, start=start, mtow=mtow):
                out, report = self.quote(hours=hours, start=start, mtow=mtow)
                self.assertIn("parking", report["calculated_codes"])
                self.assertAlmostEqual(out.get("parking", 0), amount)

    def test_border_adds_calculated_noise_but_skips_unlisted_sources(self):
        self.store.commit_facts(self.additions)
        external = charges.Rule("other_public_charge", "per_movement", 100, events="landing")
        for airport in ("LEBL", "LEPA"):
            out, report = self.quote(airport, noise=2, other_charges=(external,))
            self.assertAlmostEqual(out["noise"], out["landing"] * .20)
            self.assertAlmostEqual(out["border"], (sum(out.values()) - out["border"] - 100) * .0012)
            self.assertEqual(report["partial_codes"], [])

    def test_missing_stand_or_clock_flags_incomplete_calculation(self):
        self.store.commit_facts(self.additions)
        for stand, start, lost in [(None, "12:00", {"parking", "parking_pier"}),
                                   ("apron", None, {"parking"})]:
            with self.subTest(stand=stand):
                out, report = self.quote(stand=stand, start=start)
                self.assertEqual(set(report["lost_codes"]), lost)
                self.assertIn("border", report["partial_codes"])
                self.assertEqual(set(out).intersection({"parking", "parking_pier"}), set())
        out, report = self.quote(noise=2, night=None)
        self.assertIn("noise", report["lost_codes"])
        self.assertIn("border", report["partial_codes"])

    def test_narrow_rule_cannot_replace_the_old_scope(self):
        document = json.loads((DATA / "LEPA-2026-aena-parking.json").read_bytes())
        bridge = next(rule for rule in document["rules"] if rule["code"] == "parking_pier")
        bridge["when"]["park_h"] = [0, 1]
        self.store.commit_facts(parse_document(json.dumps(document).encode()))
        loading = {}
        rules = charges.load_rules(self.store, "LEPA", DAY, report=loading)
        self.assertTrue(loading["broken"])
        old, = [rule for rule in rules if rule.code == "parking_pier"]
        self.assertEqual(old.base, "per_hour_above")
        out, _ = self.quote(stand="pier")
        self.assertAlmostEqual(out["parking_pier"], 170.810144)

    def test_route_uses_clock_and_documented_bridge_time(self):
        self.store.commit_facts(self.additions)
        aircraft = openap_aircraft.parse(b"", {"source_id": "test", "today": DAY})
        self.store.commit_facts(fact for fact in aircraft if fact.key.startswith("A320/"))
        self.store.commit_facts([
            Fact("airport", "PMI", DAY, value_text="39.5517,2.7388|LEPA|ES|Palma"),
            Fact("airport", "FRA", DAY, value_text="50.0333,8.5706|EDDF|DE|Frankfurt"),
            Fact("aircraft", "A320/mtow_t", DAY, value=78, unit="t"),
        ])
        server = serve.Context(self.store, {"sources": {}})
        params = {"origin": "PMI", "destination": "FRA", "ac": "A320",
                  "seats": 170, "lf": 148 / 170, "as_of": DAY, "month": 12}

        def run(**conditions):
            return server.route({**params, "set": "~".join(f"charge_context.PMI.{key}={value}"
                                                           for key, value in conditions.items())})

        base = {"stand": "pier", "park_h": 7, "noise_cat": 4,
                "arrival_local_minute": "23:30", "departure_local_minute": "06:30"}
        full = run(**base)
        reduced = run(**base, bridge_billable_h=1)
        self.assertAlmostEqual(full["charge_lines"]["LEPA/parking_pier"], 597.835504)
        self.assertAlmostEqual(reduced["charge_lines"]["LEPA/parking_pier"], 85.405072)
        self.assertEqual(reduced["charge_gaps"]["LEPA"]["lost_codes"], [])
        night = run(**{**base, "noise_cat": 2})
        self.assertAlmostEqual(night["charge_lines"]["LEPA/noise"],
                               night["charge_lines"]["LEPA/landing"] * .4)
        gap = run(**{**base, "noise_cat": 2, "departure_local_minute": "07:10"})
        self.assertIn("noise", gap["charge_gaps"]["LEPA"]["lost_codes"])
