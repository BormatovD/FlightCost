"""Annual network price evidence, scenario arithmetic and independent optimization."""
import unittest
from unittest.mock import patch

from flightcostapp import netfares as nf, network, pickbase, pickcache, picksolve
from flightcostapp.store import Store, Fact
from tests.test_pickbase import fixture, FLEET, INPUTS


class AnnualFares(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        self.day = "2026-12-12"

    def test_published_direct_bands_only_and_no_duplicate_departure(self):
        for band, start, base in (("d15_30", 1, 100), ("d61_120", 5, 200)):
            k = f"EDDF-VIDP/{band}/direct"
            self.store.commit_facts([Fact("market_fare", k, self.day, "EUR", base+2, '{"n_days":5}')])
            self.store.add_observations([
                dict(kind="fare_min_daily", key=k, observed_at=f"2027-01-{i+start:02}",
                     note="2026-12-09", value=base+i, unit="EUR", ref=str(i)) for i in range(5)])
        self.store.add_observations([
            dict(kind="fare_min_daily", key=k, observed_at="2027-01-11",
                 note="2026-12-14", value=9999, unit="EUR", ref="future"),
            dict(kind="fare_min_daily", key=k.replace("d61_120","d08_14"),
                 observed_at="2026-12-25", note=self.day, value=1, unit="EUR", ref="unpublished")])
        table = nf.profiles(self.store, [("FRA","DEL","EDDF","VIDP")], self.day)
        self.assertEqual(table["FRA-DEL"]["price"], 152)
        self.assertEqual(table["FRA-DEL"]["kind"], "sparse")
        self.assertIn("9 дат", table["FRA-DEL"]["src"])
        self.assertEqual(table["DEL-FRA"]["kind"], "paired")
        self.assertEqual(table["DEL-FRA"]["price"], 152)
        self.assertFalse(nf.profiles(self.store, [("FRA","DEL","EDDF","VIDP")], "2026-12-01"))

    def test_paid_pooled_pair_converted_once_and_user_wins(self):
        facts = []
        for month, mean, count in (("07",100,200), ("08",200,100), ("09",300,100), ("12",999,100)):
            for kind, v, unit in (("pax",count,"pax"), ("mean",mean,"USD")):
                facts.append(Fact("fare_paid", f"DEL-FRA/2026-{month}/direct/{kind}",
                                  f"2026-{month}-01", unit, v))
        self.store.commit_facts(facts)
        with patch.object(nf.fx, "resolve", return_value=(1.25, "test")):
            table = nf.profiles(self.store, [("FRA","DEL","EDDF","VIDP")], self.day)
        p = fixture("DEL")
        for conv in (1, 1.25, 2):
            network.apply_inputs([p])
            stress = nf.apply(p, table, conv)
            self.assertAlmostEqual(p.legs[0].fare_eur*conv, 140)
            self.assertAlmostEqual(stress[1]*conv, 126)
        network.apply_inputs([p], {"FRA-DEL": 100})
        self.assertEqual(nf.apply(p, table, 1.5), [90, 90])
        self.assertEqual([leg.fare_kind for leg in p.legs], ["input", "input"])

    def test_scenario_cap_and_regional_reference_only_affect_downside(self):
        quote = dict(center=120, sparse=True, spread=.3, src="test")
        obs = nf.observed(quote, 20)
        p = fixture("DEL")
        network.apply_inputs([p])
        prices = nf.apply(p, {"FRA-DEL": obs, "DEL-FRA": dict(obs,kind="paired")}, 1.25)
        self.assertEqual(prices, [60,60])
        self.assertEqual(p.legs[0].fare_eur, 120)
        self.assertEqual(nf.observed(dict(quote,sparse=False), 20)["spread"], .3)

    def test_check_search_revisits_unselected_lines_and_preserves_paid_fares(self):
        # Only one destination fits. Marked-up offers beat paid fares at 1.6, not at 1.25.
        cfg = dict(pickbase.config('{"max":1,"min":3,"maxFreq":3,"hours":500,"conv":1.6}'),
                   ac="A320", base="FRA", resilience=True)
        profiles = {key:dict(kind="paid", price=165, spread=.1, src="test")
                    for key in ["FRA-LHR", "LHR-FRA"]}
        blobs = [pickcache.pack(fixture(d), FLEET) for d in ["DEL", "LHR"]]
        def checked(**updates):
            return picksolve.solve_checked("A320", blobs, dict(cfg, **updates), dict(INPUTS, profiles=profiles))
        rows, _, limited, best = checked()
        self.assertFalse(limited)
        self.assertEqual(rows[0]["F"], {"FRA-DEL": 3})
        self.assertEqual(best["F"], {"FRA-LHR": 3})
        self.assertGreater(best["v"], rows[0]["checkV"])
        self.assertEqual(rows[0]["lines"][0]["checkConv"], 1.25)
        self.assertAlmostEqual(best["v"], checked(conv=1.25)[0][0]["v"])
        for cv in (1.25, 1.1):
            capped, _, _, same = checked(conv=cv)
            self.assertEqual(capped[0]["v"], same["v"])
            self.assertEqual(capped[0]["v"], capped[0]["checkV"])
        for mode in ("type", "fleet"):
            locked, _, _, again = checked(mode=mode, initial={"FRA-DEL": 3}, locks=["FRA-DEL"], pax=100)
            self.assertEqual(again["F"], {"FRA-DEL": 3})
            self.assertEqual(locked[0]["checkV"], again["v"])
        _, _, _, free = checked(mode="fleet", initial={"FRA-DEL": 3}, locks=[])
        self.assertEqual(free["F"], {"FRA-LHR": 3})

    def test_check_never_increases_a_low_custom_factor(self):
        cfg = dict(pickbase.config('{"conv":1.1}'), ac="A320", base="FRA")
        rows, _, _, best = picksolve.solve_checked("A320", [pickcache.pack(fixture("DEL"), FLEET)], cfg, INPUTS)
        self.assertEqual(rows[0]["v"], best["v"])
        self.assertEqual(best["lines"][0]["conv"], 1.1)

    def test_stress_optimizer_can_pick_a_different_route_and_reconciles(self):
        cfg = dict(pickbase.config('{"max":1,"min":3,"maxFreq":3,"hours":500,"conv":1.25}'),
                   ac="A320", base="FRA", resilience=True)
        profiles = {key:dict(kind="paired", price=140, spread=.5, src="test")
                    for key in ["FRA-DEL","DEL-FRA"]}
        rows, _, approx = picksolve.solve("A320",
            [pickcache.pack(fixture(d), FLEET) for d in ["DEL","LHR"]], cfg,
            dict(INPUTS,profiles=profiles))
        self.assertFalse(approx)
        self.assertEqual([r["F"] for r in rows], [{"FRA-DEL":3},{"FRA-LHR":3}])
        self.assertLess(rows[0]["stressV"], rows[1]["stressV"])
        for row in rows:
            l = row["lines"][0]
            impact = (sum(l["fares"])-sum(l["stressFares"]))*l["conv"]*(1-network.DIST_RATE)
            self.assertAlmostEqual(row["v"]-row["stressV"], impact*l["pax"]*3*picksolve.WEEKS)
            self.assertAlmostEqual(row["stressV"], l["stressV"]-row["lease"]*12)
