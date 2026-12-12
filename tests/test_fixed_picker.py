"""Fixed fleet and fixed timetable searches use the annual network model."""
import math
import unittest

from flightcostapp import network as net, pickbase, pickcache, picksolve


FLEET = dict(lease_eur_month=50000, lease_prov="test", maint_fh=60, maint_fc=16)
INPUTS = dict(costs={}, fares={}, market={}, unverified=set())


def fixture(code, fare=120, capacity=160, status="ok"):
    legs = [net.Leg(a, b, 1.4, 180, capacity, 3100, 7, 1200, 2, .8,
                    market_fare_eur=fare, market_fare_src="test", comp_week=14,
                    parts={"maintenance": [100, 0]})
            for a, b in (("FRA", code), (code, "FRA"))]
    return net.Pair("FRA", code, legs=legs, market_pub_pax=24000, market_pub_src="test",
                    status=status, via=[(50., 9.)], detour_km=75.)


def solve(pairs, mode="fleet", inputs=INPUTS, **settings):
    cfg = dict(pickbase.config("{}"), mode=mode, ac="A320", base="FRA", max=2,
               initial={}, locks=[])
    cfg.update(settings)
    return picksolve.solve("A320", [pickcache.pack(p, FLEET) for p in pairs], cfg, inputs)


class FixedPickerTests(unittest.TestCase):
    def test_exact_fleet_keeps_negative_lock_and_distinct_comparisons(self):
        pairs = [fixture("BCN", fare=3), fixture("AMS"), fixture("MAD"), fixture("LHR")]
        initial = {"FRA-BCN": 1, "FRA-AMS": 1}
        rows, _, approximate = solve(
            pairs, initial=initial, locks=["FRA-BCN"], min=3, maxFreq=5,
            hours=5000, pax=100, inputs=dict(INPUTS, costs={"lease": 61000, "maint_fc": 30}))
        self.assertFalse(approximate)
        result = {row["kind"]: row for row in rows}
        self.assertEqual(list(result), ["best", "one", "existing", "original", "unlocked"])
        self.assertEqual(result["original"]["F"], initial)
        self.assertEqual(set(result["best"]["F"]) - set(initial), {"FRA-MAD", "FRA-LHR"})
        self.assertEqual(len(set(result["one"]["F"]) - set(initial)), 1)
        self.assertEqual(set(result["existing"]["F"]), set(initial))
        self.assertNotIn("FRA-BCN", result["unlocked"]["F"])
        for row in rows:
            self.assertEqual(row["n"], 2)
            self.assertLess(row["h"], 2 * 5000 * .9)
            self.assertEqual(row["leaseSrc"], "input")
            self.assertAlmostEqual(row["v"], sum(l["v"] for l in row["lines"]) - 12 * 2 * 61000)
            self.assertAlmostEqual(row["stressV"],
                                   sum(l["stressV"] for l in row["lines"]) - 12 * 2 * 61000)
            if row["kind"] != "unlocked":
                locked = next(l for l in row["lines"] if l["key"] == "FRA-BCN")
                self.assertEqual(locked["f"], 1)
                self.assertLess(locked["v"], 0)
                self.assertEqual(locked["detourKm"], 75.)
                self.assertEqual(locked["legs"][0]["fixed_eur"], 3114)

    def test_exclusion_count_and_reason_for_unavailable_locked_pair(self):
        _, skipped, _ = solve([fixture("BCN", status="range"), fixture("AMS")],
                              initial={"FRA-BCN": 3}, locks=["FRA-BCN"])
        errors = pickbase._unique_exclusions(skipped)
        self.assertEqual([(e["key"], e["code"], e["kind"]) for e in errors],
                         [("FRA-BCN", "range", "best")])

    def test_impossible_locks_keep_unlocked_option(self):
        for bad, frequency, code in ((fixture("BCN", status="range"), 3, "range"),
                                     (fixture("BCN"), 20, "hours")):
            with self.subTest(code=code):
                rows, skipped, _ = solve([bad, fixture("AMS")], max=1, hours=800,
                                         initial={"FRA-BCN": frequency}, locks=["FRA-BCN"])
                self.assertEqual([r["kind"] for r in rows], ["unlocked"])
                self.assertEqual({e["kind"] for e in skipped if e["code"] == code and "kind" in e},
                                 {"best", "original"})
                self.assertNotEqual(rows[0]["F"].get("FRA-BCN"), frequency)

    def test_original_and_idle_lease_preserved(self):
        rows, _, _ = solve([fixture("BCN", fare=3)], initial={"FRA-BCN": 3},
                           max=8, estimated=False)
        self.assertEqual([(r["kind"], r["n"], r["F"]) for r in rows],
                         [("best", 8, {}), ("original", 8, {"FRA-BCN": 3})])
        self.assertEqual(rows[0]["v"], -12 * 8 * FLEET["lease_eur_month"])
        self.assertLess(rows[1]["v"], rows[0]["v"])

    def test_estimates_filter_only_added_routes(self):
        pairs = [fixture("BCN"), fixture("MAD")]
        for pair in pairs:
            pair.legs[0].market_fare_src = "оценка по формуле"
        rows, skipped, _ = solve(pairs, initial={"FRA-BCN": 3}, estimated=False,
                                 noFormulaFares=True)
        self.assertTrue(all("FRA-MAD" not in row["F"] for row in rows))
        self.assertEqual(rows[0]["lines"][0]["fareKinds"], ["formula", "market"])
        self.assertTrue(any(x["key"] == "FRA-MAD" and x["code"] == "fare" for x in skipped))

    def test_type_preserves_frequencies_carries_target_and_derives_fleet(self):
        pairs = [fixture("BCN", fare=3, capacity=100), fixture("AMS", fare=3)]
        initial = {"FRA-BCN": 1, "FRA-AMS": 6}
        rows, skipped, _ = solve(pairs, "type", initial=initial, max=1, hours=500, pax=100)
        self.assertEqual(skipped, [])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["kind"], row["F"]), ("type", initial))
        self.assertEqual(row["n"], math.ceil(row["h"] / (500 * .9)))
        self.assertGreater(row["n"], 1)
        self.assertTrue(all(l["pax"] == l["want"] for l in row["lines"]))
        self.assertLess(row["v"], 0)

    def test_type_rejects_capacity_and_unavailable_route_without_partial_rows(self):
        initial = {"FRA-AMS": 3, "FRA-BCN": 3}
        for pairs, code in (([fixture("AMS"), fixture("BCN", capacity=45)], "capacity"),
                            ([fixture("AMS"), fixture("BCN", status="range")], "range"),
                            ([fixture("AMS")], "data")):
            with self.subTest(code=code):
                rows, skipped, _ = solve(pairs, "type", initial=initial, pax=100)
                self.assertFalse(rows)
                self.assertTrue(any(e["key"] == "FRA-BCN" and e["code"] == code
                                    and e.get("kind") == "type" for e in skipped))
