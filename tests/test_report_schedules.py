"""Annual network comparison is evaluated from frequencies, never supplied profits."""
import json
from pathlib import Path
import unittest

from flightcostapp.fleetreport import build
from flightcostapp.fleetreport_doc import render
from flightcostapp.network import DIST_RATE
from flightcostapp.serve import Context


class ReportSchedules(unittest.TestCase):
    def setUp(self):
        self.types = ["A320", "A20N"]
        self.q = dict(period="year", hub_only="1", base="FRA", pick_share=".15", pick_pax="1000",
                      plans="A320:3:BCN=5|A20N:2:LIS=4,MAD=2", comparison="own")

    def test_schedule_switch(self):
        own = Context._report_schedules(self.q, self.types)
        self.assertEqual(own["A20N"], dict(fleet="2", airports="FRA,LIS,MAD", freqs="FRA-LIS:4,FRA-MAD:2"))
        fixed = Context._report_schedules(dict(self.q, comparison="fixed"), self.types)
        self.assertEqual(fixed["A20N"], own["A320"])
        self.assertEqual(fixed["A320"], own["A320"])
        self.assertEqual(Context._report_schedules({}, self.types), {})

    def test_same_schedule_can_require_different_fleets(self):
        q = dict(self.q, comparison="sized")
        with self.assertRaises(ValueError):
            Context._report_schedules(q, self.types)
        with self.assertRaises(ValueError):
            Context._report_schedules(dict(q, plans=""), self.types)
        q["plans"] = "A320:3:BCN=5,MAD=2|A20N:2:MAD=2,BCN=5"
        plans = Context._report_schedules(q, self.types)
        self.assertEqual([plans[t]["fleet"] for t in self.types], ["3", "2"])
        with self.assertRaises(ValueError):
            Context._report_schedules(dict(q, plans=q["plans"].replace("BCN=5", "BCN=4", 1)), self.types)

    def test_reject_incomplete_or_ambiguous_request(self):
        for bad in ("", "A320:3:BCN=5", "A320:0:BCN=5|A20N:1:MAD=2", "A320:3:BCN=5|A20N:2:FRA=2",
                    "A320:3:BCN=5|A20N:1:MAD=2,MAD=3", "A320:3:BCN=5|A320:2:MAD=3"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Context._report_schedules(dict(self.q, plans=bad), self.types)

    def test_annual_contributions_and_incomplete_schedules(self):
        source = json.loads((Path(__file__).parent / "fixtures" / "fleetreport_network.json").read_text())
        data = {t: source[t] for t in self.types}
        demand = {"share": .15, "pax": 1000}
        for i, res in enumerate(data.values()):
            res["network"]["pick_demand"] = demand
            res["network"]["fleet"] = 3
            res["pairs"] = res["pairs"][i:i+1]
            res["network"]["pairs"] = res["network"]["pairs"][i:i+1]
            for leg in res["pairs"][0]["legs"]:
                leg["stress_fare_eur"] = leg["fare_eur"] * .8
        inputs = dict(pick_demand=demand, comparison="own", reference="A320")
        rep = build(data, context=dict(base="FRA", inputs=inputs))
        self.assertFalse(rep["partial_pairs"])
        for t in rep["types"]:
            p = t["plan"]
            self.assertAlmostEqual(sum(x["contribution"] for x in p["pairs"]) - p["cost"]["ownership"], p["result"])
            self.assertAlmostEqual(p["stress_result"], p["result"] - .2*p["revenue"]*(1-DIST_RATE))
        page = render(rep)
        self.assertIn("Устойчивость сети", page)
        self.assertIn("опережает", page)
        inputs["comparison"] = "fixed"
        page = render(build(data, context=dict(base="FRA", inputs=inputs)))
        self.assertIn("Частоты различаются", page)
        self.assertNotIn("опережает", page)
