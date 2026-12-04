"""ACSA hub ticket fees alongside the unchanged Gazette operating records."""

import json
from pathlib import Path
import unittest

from flightcostapp.parsers import airport_charges
from flightcostapp.serve import Context
from flightcostapp.store import Fact, Store


CATALOG = Path(__file__).resolve().parents[1] / "data" / "charges"


class AcsaHubPscTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        start = "2024-01-01"
        self.store.commit_facts([
            Fact("airport", "JNB", start, value_text="-26.139,28.246|FAOR|ZA|Johannesburg"),
            Fact("airport", "CPT", start, value_text="-33.969,18.598|FACT|ZA|Cape Town"),
            Fact("airport", "PLZ", start, value_text="-33.985,25.617|FAPE|ZA|Gqeberha"),
            Fact("airport", "GBE", start, value_text="-24.555,25.918|FBSK|BW|Gaborone"),
            Fact("airport", "MSU", start, value_text="-29.462,27.553|FXMM|LS|Maseru"),
            Fact("airport", "WDH", start, value_text="-22.480,17.471|FYWH|NA|Windhoek"),
            Fact("airport", "SHO", start, value_text="-26.359,31.717|FDSK|SZ|Manzini"),
            Fact("airport", "HRE", start, value_text="-17.932,31.093|FVHA|ZW|Harare"),
            Fact("aircraft", "A320/mtow_t", start, value=78),
            Fact("aircraft", "A320/seats_typical", start, value=170),
            Fact("fx", "ZAR", start, value=20),
        ])
        self.context = Context(self.store, {"sources": {}})

    def load_tariff(self, file_name):
        facts = airport_charges.parse((CATALOG / file_name).read_bytes(),
                                       {"source_id": "test", "node": "src_airport_tariff"})
        self.store.commit_facts(facts)

    def route(self, origin, destination, *, as_of="2026-12-04", **values):
        return self.context.route({
            "origin": origin, "destination": destination, "as_of": as_of,
            "ac": "A320", "seats": "170", "lf": str(148 / 170), **values,
        })

    def ticket_inputs(self, destination, **changes):
        return {
            "ticket_final": destination, "ticket_initial_issue": "2026-03-15",
            "ticket_fee_event": "local_departure", "ticket_fee_pax": "148", **changes,
        }

    def test_domestic_both_directions_keep_operating_cost_and_show_one_ticket_charge(self):
        for hub in ("FAOR", "FACT"):
            self.load_tariff(f"{hub}-2026.json")
        self.load_tariff("FAPE-2026-04-01-acsa.json")

        for hub in ("FAOR", "FACT"):
            for origin, destination in ((hub, "FAPE"), ("FAPE", hub)):
                with self.subTest(origin=origin, destination=destination):
                    parking = "~".join((f"charge_context.{hub}.park_h=1", f"charge_context.{hub}.stand=apron"))
                    estimate = self.route(origin, destination, set=parking)
                    exact = self.route(origin, destination, set=parking, **self.ticket_inputs(destination))
                    fees = exact["ticket_fees"]
                    self.assertEqual((fees["airport"], fees["event"], fees["payer"], fees["estimated"]),
                                     (origin, "local_departure", "passenger", False))
                    self.assertEqual(len(fees["lines"]), 1)
                    line = fees["lines"][0]
                    self.assertEqual((line["code"], line["amount"], line["tax_basis"]),
                                     ("psc", 17879.88, "published_includes_vat"))
                    self.assertEqual(estimate["cost"], exact["cost"])
                    self.assertEqual(estimate["answer"], exact["answer"])
                    self.assertNotIn(f"{hub}/passenger", exact["charge_lines"])
                    self.assertNotIn("passenger", exact["charge_estimates"].get(hub, {}))
                    self.assertAlmostEqual(exact["charge_lines"][f"{hub}/landing"] * 20, 5692.05)
                    self.assertIn("parking", exact["charge_gaps"][hub]["calculated_codes"])
                    self.assertEqual(exact["charge_lines"][f"{hub}/parking"], 0)
                    expected_estimate = estimate["ticket_fees"]
                    if origin == hub:
                        self.assertTrue(expected_estimate["estimated"])
                        self.assertEqual(expected_estimate["lines"][0]["amount"], 17879.88)
                    else:
                        self.assertIsNone(expected_estimate)

    def test_all_departure_zones_and_parking_bridge(self):
        for hub in ("FAOR", "FACT"):
            self.load_tariff(f"{hub}-2026.json")
            for destination, rate in (("FAPE", 120.81), ("FBSK", 250.47), ("FXMM", 250.47),
                                      ("FYWH", 250.47), ("FDSK", 250.47), ("FVHA", 330.05)):
                with self.subTest(hub=hub, destination=destination):
                    exact = self.route(hub, destination, **self.ticket_inputs(destination))
                    self.assertEqual(exact["ticket_fees"]["lines"][0]["rate"], rate)
            inputs = self.ticket_inputs("FAPE", ticket_fee_pax="0")
            scenario = f"charge_context.{hub}.park_h=4.01~charge_context.{hub}.stand=pier"
            quote = self.route(hub, "FAPE", set=scenario, **inputs)
            self.assertEqual(quote["ticket_fees"]["lines"][0]["amount"], 0)
            self.assertAlmostEqual(quote["charge_lines"][f"{hub}/parking"] * 20, 1429.60)
            self.assertAlmostEqual(quote["charge_lines"][f"{hub}/parking_pier"] * 20, 1429.60)

    def test_historical_and_unrelated_raw_passenger_fees_are_not_removed(self):
        previous = {
            "icao": "FAOR", "valid_from": "2025-04-01", "source_url": "https://example.com/prior",
            "rules": [{"code": "passenger", "base": "per_departing_pax", "rate": 99, "currency": "ZAR",
                       "valid_to": "2026-04-01", "source_note": "Annexure C §1; §6"}],
        }
        unrelated = {
            "icao": "FACT", "valid_from": "2026-04-01", "source_url": "https://example.com/other",
            "rules": [{"code": "passenger", "base": "per_departing_pax", "rate": 20, "currency": "ZAR",
                       "source_note": "Contractual terminal service"}],
        }
        for document in (previous, unrelated):
            self.store.commit_facts(airport_charges.parse(json.dumps(document).encode(),
                                    {"source_id": "test", "node": "src_airport_tariff"}))
        self.load_tariff("FAOR-2026.json")

        prior = self.route("FAOR", "FAPE", as_of="2026-03-31", **self.ticket_inputs("FAPE"))
        self.assertAlmostEqual(prior["charge_lines"]["FAOR/passenger"] * 20, 99 * 148)
        self.assertIsNone(prior["ticket_fees"])
        unrelated = self.route("FACT", "FAPE", **self.ticket_inputs("FAPE"))
        self.assertAlmostEqual(unrelated["charge_lines"]["FACT/passenger"] * 20, 20 * 148)
        self.assertIsNone(unrelated["ticket_fees"])
        current = self.route("FAOR", "FAPE", as_of="2026-04-01", **self.ticket_inputs("FAPE"))
        self.assertNotIn("FAOR/passenger", current["charge_lines"])
        self.assertEqual(current["ticket_fees"]["lines"][0]["amount"], 17879.88)

    def test_ambiguous_embarkation_or_disembarkation_is_separate_and_unpriced(self):
        self.load_tariff("FAOR-2026.json")
        for inputs, reason in (
            (self.ticket_inputs("FYWH"), "needs_direct_disembarkation"),
            (self.ticket_inputs("FAPE", ticket_fee_event="international_connection"), "needs_direct_disembarkation"),
            (self.ticket_inputs("FAPE", ticket_initial_issue=""), "needs_confirmed_ticket"),
            (self.ticket_inputs("FAPE", set="charge_context.FAOR.pax_type=transit"), "needs_direct_disembarkation"),
        ):
            with self.subTest(inputs=inputs):
                quote = self.route("FAOR", "FAPE", **inputs)
                self.assertEqual(quote["ticket_fees"]["unpriced"]["reason"], reason)
                self.assertEqual(quote["ticket_fees"]["lines"], [])
                self.assertNotIn("FAOR/passenger", quote["charge_lines"])
        arrival = self.route("FAPE", "FAOR", **self.ticket_inputs("FAOR", ticket_fee_event="arrival"))
        self.assertIsNone(arrival["ticket_fees"])


if __name__ == "__main__":
    unittest.main()
