"""Полнота начисления по услугам и проверка типового года на месячных тарифах."""
import unittest

from flightcostapp import charge_coverage as fees, charges
from flightcostapp.charges import Rule


class AirportCoverage(unittest.TestCase):
    def context(self, **values):
        return {**dict.fromkeys(charges.CONDITION_KEYS), **charges.EVENT_COUNTS,
                "pax": 100, "mtow_t": 78, "cargo_kg": 0, "park_h": 0, "pax_type": "local",
                "flight": "domestic", "month": None, **values}

    def price(self, rules, *, excluded=(), ticket=(), unpriced=(), park_given=False, **values):
        return fees.price_airport(rules, self.context(**values), fx=lambda _: None, unpriced=unpriced,
                                  excluded=set(excluded), ticket=set(ticket), park_given=park_given,
                                  budgets=lambda: dict.fromkeys(fees.CORE, 20),
                                  regular=fees.regular_operation(values))

    def test_tax_does_not_replace_services(self):
        lines, report, estimates = self.price([Rule("municipal_tax", "per_turnaround", 35)])
        self.assertEqual(lines, {"municipal_tax": 35})
        self.assertEqual(estimates, dict.fromkeys(fees.CORE, 20))
        self.assertTrue(all(v["status"] == "estimate" for v in report["coverage"].values()))

    def test_zero_exemptions_and_pass_through_have_priority(self):
        rules = [Rule("landing", "per_turnaround", 0)]
        _, report, estimates = self.price(rules, excluded=["prm"], ticket=["passenger"])
        rows = report["coverage"]
        self.assertEqual((rows["landing"]["status"], rows["landing"]["eur"]), ("zero", 0))
        self.assertEqual(rows["prm"]["status"], "excluded")
        self.assertEqual(rows["passenger"]["reason"], "ticket")
        self.assertEqual(estimates, {"security": 20})

    def test_time_not_entered_differs_from_zero(self):
        rules = [Rule("parking", "per_hour", 15)]
        for entered, status in [(True, "zero"), (False, "missing")]:
            _, report, estimates = self.price(rules, park_given=entered)
            self.assertEqual(report["coverage"]["parking"]["status"], status)
            self.assertNotIn("parking", estimates)

    def test_only_international_tariff(self):
        rules = [Rule("landing", "per_turnaround", 123, when={"flight": ["EEA", "INTL"]}),
                 Rule("passenger", "per_turnaround", 60)]
        self.assertEqual(self.price(rules)[2]["landing"], 20)
        lines, _, estimates = self.price(rules, flight="INTL")
        self.assertEqual(lines["landing"], 123)
        self.assertNotIn("landing", estimates)
        for override in ({"carrier_type": "cargo"}, {"ferry": True}, {"return_technical": True},
                         {"revenue_landing": False}, {"pax_type": "transfer"}):
            self.assertNotIn("landing", self.price(rules, **override)[2])

    def test_unknown_contract_does_not_double_count_partial_rate(self):
        rules = [Rule("landing", "per_turnaround", 100),
                 Rule("landing", "per_turnaround", 40, when={"fee_status": "non_signatory"})]
        lines, report, estimates = self.price(rules)
        self.assertEqual(lines["landing"], 100)
        self.assertNotIn("landing", estimates)
        self.assertEqual(report["coverage"]["landing"]["status"], "partial")
        self.assertIn("fee_status", report["coverage"]["landing"]["inputs"])

    def test_explicit_airline_terms_take_priority(self):
        rules = [Rule("landing", "per_turnaround", amount, when={"fee_status": status})
                 for amount, status in [(100, "signatory"), (130, "non_signatory")]]
        ap = dict(country="US", icao="KSFO")
        uses = {"fee_status", "body_class", "revenue_landing"}
        default = fees.operating_defaults(ap, rules, uses, {}, 3.95)
        self.assertEqual(default["fee_status"], "non_signatory")
        self.assertEqual(default["body_class"], "narrow")
        options = fees.landing_options(rules, self.context(**default), default, lambda _: None)
        self.assertEqual(sorted(o["eur"] for o in options), [100, 130])
        explicit = fees.operating_defaults(ap, rules, uses, {"fee_status": "signatory"}, 5.2)
        self.assertNotIn("fee_status", explicit)
        self.assertEqual(explicit["body_class"], "wide")
        self.assertEqual(fees.operating_defaults(ap, rules, uses, {"ferry": True}, 3.95), {})

    def test_average_is_day_weighted_after_pricing(self):
        rules = [Rule("landing", "per_turnaround", 180, when={"month": 2}),
                 Rule("landing", "per_turnaround", 45, when={"month": [2, 12]})]
        lines, report, estimates = self.price(rules)
        seasonal = report["seasonal"]
        self.assertEqual(report["coverage"]["landing"]["status"], "partial")
        self.assertAlmostEqual(estimates["landing"], 20 * 31 / 365.25)
        self.assertAlmostEqual(lines["landing"], (180 * 28.25 + 45 * 306) / 365.25)
        totals = []
        for month in range(1, 13):
            charges_, month_report, extra = self.price(rules, month=month)
            self.assertNotIn("seasonal", month_report)
            self.assertFalse(charges_.keys() & extra.keys())
            totals.append(sum(charges_.values()) + sum(extra.values()))
        self.assertEqual((seasonal["min_eur"], seasonal["max_eur"]), (min(totals), max(totals)))
        self.assertAlmostEqual(seasonal["mean_eur"], sum(
            value * weight for value, weight in zip(totals, fees.MONTH_DAYS)) / 365.25)
