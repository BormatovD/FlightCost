"""Check that a selected schedule has identical economics in the editor."""
import unittest

from flightcostapp import network as net, pickbase, pickcache, picksolve


class NetworkPick(unittest.TestCase):
    def setUp(self):
        self.fleet = net.Fleet("A320", 250000, "input", 200, "input")
        self.pairs = []
        for airport, market, fare, hours, cost in (
                ("BCN", 65000, 115, 2, 11000), ("MAD", 24000, 122, 2.5, 9300),
                ("CDG", 85000, 105, 1, 7700)):
            legs = [net.Leg(a, b, hours, 180, 180, cost, 11, 1500, 3, 0.9,
                            fare_eur=fare, fare_kind="input", comp_week=20)
                    for a, b in (("FRA", airport), (airport, "FRA"))]
            self.pairs.append(net.Pair("FRA", airport, legs=legs, market_pax_month=market,
                                       market_kind="published"))
        self.freqs = {"FRA-BCN": 7, "FRA-MAD": 7, "FRA-CDG": 0}

    def simulate(self, freqs, monthly=180):
        return net.simulate(self.pairs, fleet=self.fleet, fleet_n=2, freq=freqs,
                            util_h_month=monthly, lf_ref=.9, fare_conv=1.25, annual=True,
                            demand=(.15, 144))

    def test_demand_caps_and_costs(self):
        n = self.simulate(self.freqs)
        flights = 14 * net.WEEKS_PER_MONTH
        passengers = (flights * 144, 24000 * .15)
        self.assertAlmostEqual(n.lf_ref, sum(passengers) / (2 * flights * 180))
        for row, pair, count in zip(n.pairs, self.pairs, passengers):
            leg = pair.legs[0]
            revenue = count * leg.fare_eur * 1.25 * (1 - net.DIST_RATE)
            self.assertAlmostEqual(row.carried_month, count)
            self.assertAlmostEqual(row.revenue_month, revenue)
            self.assertAlmostEqual(row.contribution_month,
                                   revenue - leg.per_pax_eur * count - flights * leg.fixed_eur)
        self.assertAlmostEqual(n.profit_at_ref, sum(p.contribution_month for p in n.pairs) - 500000)
        low_frequency = self.simulate({**self.freqs, "FRA-MAD": 1})
        self.assertLess(low_frequency.pairs[1].revenue_month, n.pairs[1].revenue_month)
        self.assertGreater(low_frequency.pairs[1].revenue_month, n.pairs[1].revenue_month / 7)

    def test_annual_picker_matches_editor_and_exhaustive_search(self):
        for hours in (2400, 4000):
            with self.subTest(hours=hours):
                self.check_annual_budget(hours)

    def check_annual_budget(self, hours):
        available = hours * .9
        self.pairs[0].via = [(47.25, 8.5)]
        self.pairs[0].detour_km = 50.7
        initial = {k: v for k, v in self.freqs.items() if v}
        inputs = dict(costs={}, unverified=set(),
                      fares={f"{leg.origin}-{leg.destination}": leg.fare_eur
                             for pair in self.pairs for leg in pair.legs},
                      market={p.key: p.market_pax_month for p in self.pairs})
        blobs = [pickcache.pack(p, vars(self.fleet)) for p in self.pairs]

        def run(mode):
            cfg = dict(pickbase.config("{}"), hours=hours, mode=mode, base="FRA", ac="A320", max=2,
                       conv=1.25, pax=144, initial=initial, locks=list(initial))
            rows, _, limited = picksolve.solve("A320", blobs, cfg, inputs)
            self.assertFalse(limited)
            return max(rows, key=lambda r: r["v"]) if mode == "base" else rows[0]

        picked, fixed, base = (run(mode) for mode in ("fleet", "type", "base"))
        for row in (picked, fixed):
            line = next(l for l in row["lines"] if l["k"] == "BCN")
            self.assertEqual(line["via"], [(47.25, 8.5)])
            self.assertEqual(line["detourKm"], 50.7)
            self.assertEqual(line["fares"], [115, 115])
            self.assertEqual(line["fareKinds"], ["input", "input"])
            self.assertEqual(line["seatsPerFlight"], 180)
            self.assertEqual(line["conv"], 1.25)
        for row in (picked, fixed, base):
            self.assertIsNone(row["why"])
            freqs = {p.key: row["F"].get(p.key, 0) for p in self.pairs}
            result = net.simulate(self.pairs, fleet=self.fleet, fleet_n=row["n"], freq=freqs,
                                  util_h_month=available / 12, lf_ref=.9, fare_conv=1.25,
                                  annual=True, demand=(.15, 144))
            self.assertAlmostEqual(row["v"], net.annual_totals(result)["profit_at_ref"])
            self.assertAlmostEqual(row["h"], 12 * result.hours_used)
            self.assertLessEqual(row["h"], available * row["n"])
        candidates = [self.simulate({**self.freqs, "FRA-CDG": f}, available / 12) for f in (0, *range(3, 15))]
        self.assertAlmostEqual(picked["v"], max(12 * n.profit_at_ref for n in candidates
                                               if n.hours_used <= 2 * available / 12))
        self.assertEqual(fixed["F"], {"FRA-BCN": 7, "FRA-MAD": 7})
