"""Annual network search, compared with complete enumeration and the network editor."""
import itertools
import json
import random
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flightcostapp import network as net, pickbase, pickcache, picksolve


def fixture(code, fare=120):
    legs = [net.Leg(a, b, 1.4, 180, 160, 3100, 7, 1200, 2, .8,
                    market_fare_eur=fare, market_fare_src="test", comp_week=14,
                    parts={"maintenance": [100, 0]})
            for a,b in (("FRA", code), (code, "FRA"))]
    return net.Pair("FRA", code, legs=legs, market_pub_pax=24000, market_pub_src="test")


FLEET = dict(lease_eur_month=50000, lease_prov="test", maint_fh=60, maint_fc=16)
INPUTS = dict(costs={}, fares={}, market={}, unverified=set())


class BaseSearchTests(unittest.TestCase):
    def test_hours_before_reserve_and_explicit_overrides(self):
        for mode, extra in (("base", {}), ("fleet", {"types": ["A320"]}),
                            ("type", {"initial": {"FRA-BRU": 3}})):
            cfg = pickbase.config(json.dumps(dict(mode=mode, **extra)))
            self.assertEqual((cfg["hours"], cfg["reserve"]), (4000, 10))
            self.assertEqual(cfg["hours"] * (1 - cfg["reserve"] / 100), 3600)
        custom = pickbase.config('{"hours":2400,"reserve":0}')
        self.assertEqual((custom["hours"], custom["reserve"]), (2400, 0))


    def test_pareto_matches_enumeration(self):
        rng = random.Random(570)
        for _ in range(50):
            groups = [[dict(key=str(j), h=rng.randint(1, 25), v=rng.randint(1, 70))
                       for i in range(3)] for j in range(5)]
            answers, limited = picksolve.optimize(groups, 15, 3)
            self.assertFalse(limited)
            for n in range(1, 4):
                capacity = n * 15
                lines = answers.get(max((k for k in answers if k <= n), default=0), [])
                best = max(sum(x["v"] for x in options if x) for options in
                           itertools.product(*([None, *g] for g in groups))
                           if sum(x["h"] for x in options if x) <= capacity)
                self.assertEqual(best, sum(x["v"] for x in lines))

    def test_more_than_ten_aircraft_and_sparse_budgets(self):
        groups = [[dict(key=str(j), h=30, v=400)] for j in range(30)]
        cfg = pickbase.config('{"max": 25}')
        plans, limited = picksolve.optimize(groups, 30, cfg["max"])
        self.assertFalse(limited)
        self.assertEqual(len(plans[25]), 25)
        self.assertEqual(len(plans[11]), 11)
        # One tenth of a block hour per aircraft, with an enormous ceiling.
        cap = 2**53 - 1
        plans, limited = picksolve.optimize(groups, .1, cap)
        self.assertFalse(limited)
        self.assertEqual(len(plans), 31)
        self.assertEqual(len(plans[9000]), 30)
        self.assertEqual(plans[9000], plans[cap])

    def test_annual_profit_roundtrip_uses_editor_equations(self):
        blobs = [pickcache.pack(fixture(d), FLEET) for d in ["LHR","BCN","MAD"]]
        cfg = pickbase.config('{"max":2,"conv":1.25,"mult":1.02}')
        cfg.update(ac="A320", base="FRA")
        inputs = dict(INPUTS, fares={"FRA-BCN":145}, costs={"lease":73000,"maint_fc":30})
        rows, _, _ = picksolve.solve("A320", blobs, cfg, inputs)
        self.assertEqual(len(rows),2)
        for row in rows:
            pairs = [pickcache.unpack(b)[0] for b in blobs]
            net.apply_inputs(pairs,inputs["fares"])
            model = net.simulate(pairs, fleet=net.Fleet("A320",50000,"test",200,"test",60,16),
                                 fleet_n=row["n"], freq={p.key:row["F"].get(p.key,0) for p in pairs},
                                 util_h_month=180, lf_ref=.9, fare_conv=1.25, fare_mult=1.02,
                                 demand=(.15,1000), annual=True, lease_eur_month=73000, maint_fc=30)
            self.assertAlmostEqual(row["v"], net.annual_totals(model)["profit_at_ref"])
            self.assertAlmostEqual(row["h"], model.hours_used*12)
            for line in row["lines"]:
                self.assertEqual(line["fares"], [leg["fare_eur"] for leg in line["legs"]])
                self.assertEqual(line["seatsPerFlight"], 180)
                result = next(p for p in model.pairs if p.key == line["key"])
                self.assertAlmostEqual(result.carried_month * 12,
                                       line["pax"] * 2 * line["f"] * picksolve.WEEKS)

    def test_copied_schedule_accepts_airport_outside_map_shortlist(self):
        picker = pickbase.Picker()
        self.addCleanup(picker.queue.shutdown)
        catalogue = [("IST", "LTFM"), ("ISB", "OPIS"), ("FRA", "EDDF")]
        picker.market_store = ("v1", SimpleNamespace(_airport_icao_pairs=lambda today: catalogue))
        ctx = SimpleNamespace(
            store=SimpleNamespace(path=Path("snapshot")), ws=None, resolve=str.upper,
            airports=lambda: [dict(key="IST", icao="LTFM")],
            aircraft=lambda: [dict(icao="A320", usable=True)],
            _pairs_q=lambda value: {}, _kwargs=lambda *a, **kw: {"operator": "*"})
        job = pickbase.Job(None)
        job.stop.set()  # Validate the schedule and count markets without starting workers.
        with patch.object(pickcache, "version", return_value="v1"):
            cfg = pickbase.config('{"mode":"type","types":["A320"],"initial":{"IST-ISB":3}}')
            picker._search(job, ctx, cfg, {"base": "IST"})
            self.assertEqual(job.progress["markets"], 1)
            cfg["initial"] = {"IST-XYZ": 3}
            with self.assertRaisesRegex(ValueError, "Invalid route"):
                picker._search(job, ctx, cfg, {"base": "IST"})

    def test_full_scope_persistence_partial_and_bypass(self):
        with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(max_workers=2) as pool:
            path = Path(d) / "snapshot"
            picker = pickbase.Picker()
            picker.pool = pool
            picker.workers = 2
            cfg = dict(pickbase.config("{}"), ac="A320", base="FRA")
            specs = {f"T{i}":{"aircraft":f"T{i}"} for i in range(7)}
            codes = [f"A{i:02}" for i in range(28)]
            def build(path, ver, guest, base, batch, kw):
                return {d:pickcache.pack(fixture(d, 300 if d=="A27" else 10), FLEET) for d in batch}
            def run(expected, version="v1"):
                db = pickcache.connect(path)
                job = pickbase.Job(None)
                try:
                    rows, skipped, _ = picker._calculate(job, db, str(path), version, None,
                                                         cfg, specs, codes, INPUTS)
                finally:
                    db.close()
                self.assertEqual(job.progress["done"], len(codes)*7)
                self.assertEqual(job.progress["cached"], expected)
                self.assertEqual(job.progress["finished"], 7)
                self.assertEqual(len(skipped), (len(codes)-1)*7)
                self.assertEqual({r["ac"] for r in rows}, set(specs))
                self.assertTrue(all("FRA-A27" in r["F"] for r in rows))
            with patch.object(pickcache, "build", build):
                run(0)
                cfg.update(share=20, reserve=5)
                run(196)
                codes.append("Z99")
                run(196)
                run(0, version="v2")
                cfg.update(fresh=True)
                run(0)

    def test_spawned_worker_handles_cold_and_warm_batches(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as d:
            snapshot = Path(d) / "snapshot"
            snapshot.touch()
            picker = pickbase.Picker()
            picker.workers = 1
            specs = {"A320": {"aircraft": "A320"}}
            cfg = dict(pickbase.config("{}"), ac="A320", base="FRA")
            version = pickcache.version(snapshot)
            with closing(pickcache.connect(snapshot)) as db:
                def run():
                    job = pickbase.Job(None)
                    rows, skipped, _ = picker._calculate(job, db, str(snapshot), version, None,
                                                         cfg, specs, ["BCN"], INPUTS)
                    return job.progress["cached"], rows, skipped

                try:
                    # An empty snapshot must return a diagnostic, not kill the pool.
                    hits, rows, skipped = run()
                    self.assertEqual((hits, rows), (0, []))
                    self.assertEqual(skipped[0]["key"], "FRA-BCN")
                    scope = pickcache.scope(version, "FRA", specs["A320"], None)
                    pickcache.save(db, scope, {"BCN": pickcache.pack(fixture("BCN"), FLEET)})
                    hits, rows, skipped = run()
                    self.assertEqual((hits, skipped), (1, []))
                    self.assertEqual(rows[0]["lines"][0]["key"], "FRA-BCN")
                finally:
                    if picker.pool:
                        picker.pool.shutdown()
                    picker.queue.shutdown()

    def test_report_for_empty_search(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from flightcostapp.pickreport import report
        payload = dict(rows=[], excluded=[dict(ac="AT76", key="FRA-LAX", why="range")],
                       config=dict(pickbase.config("{}"), base="FRA"),
                       progress=dict(types=1, markets=1, done=1), version="test", as_of="2026-12-12")
        book = load_workbook(BytesIO(report(payload, 0)))
        self.assertEqual(book.sheetnames, ["Итог", "Исключения"])
        self.assertEqual(book["Исключения"]["D11"].value, "range")

    def test_fare_filter_works_independently_of_flow_estimates(self):
        pair = fixture("DEL")
        pair.legs[1].market_fare_src = "оценка по формуле (межрегиональные)"
        blob = pickcache.pack(pair, FLEET)
        cfg = dict(pickbase.config("{}"), ac="A320", base="FRA")
        inputs = dict(INPUTS, unverified={"DEL"})
        rows, _, _ = picksolve.solve("A320", [blob], cfg, inputs)
        self.assertEqual(rows[0]["lines"][0]["fareKinds"], ["market", "formula"])
        strict = dict(pickbase.config('{"noFormulaFares":true}'), ac="A320", base="FRA")
        rows, skips, _ = picksolve.solve("A320", [blob], strict, inputs)
        self.assertFalse(rows)
        self.assertEqual(skips[0]["code"], "fare")
        rows, _, _ = picksolve.solve("A320", [blob], strict,
                                     dict(inputs, fares={"FRA-DEL": 105, "DEL-FRA": 110}))
        line = rows[0]["lines"][0]
        self.assertEqual(line["fareKinds"], ["input", "input"])
        self.assertTrue(line["estimated"])
        self.assertTrue(pickbase.config('{"estimated":false}')["noFormulaFares"])

    def test_strict_excludes_estimates_and_ignores_initial_exception(self):
        b = pickcache.pack(fixture("AMS"), FLEET)
        cfg = dict(pickbase.config('{"estimated":false}'), ac="A320")
        rows, skips, _ = picksolve.solve("A320", [b], cfg, dict(INPUTS, unverified={"AMS"}))
        self.assertEqual(rows, [])
        self.assertEqual(skips[0]["code"], "estimate")

    def test_picker_version_tracks_deployed_geometry(self):
        from flightcostapp import airspace, zones
        with tempfile.TemporaryDirectory() as d:
            snapshot = Path(d) / "snapshot"
            world = Path(d) / "world.json"
            with patch.object(airspace, "WORLD_PATH", world), patch.object(zones, "ZONES_WORLD", world):
                before = pickcache.version(snapshot)
                world.write_text("{}")
                loaded = pickcache.version(snapshot)
                self.assertNotEqual(loaded, before)
                world.write_text('{"zones":[]}')
                self.assertNotEqual(pickcache.version(snapshot), loaded)

    def test_limit_at_admission_only_and_do_not_keep_address(self):
        picker = pickbase.Picker()
        self.addCleanup(picker.queue.shutdown)
        addresses = []
        def allow(address):
            addresses.append(address)
            return len(addresses) == 1
        ctx = SimpleNamespace(ws=None, allow=allow)
        with patch.object(picker.queue, "submit") as submit:
            status = picker.request(ctx, {}, "test")
            job = picker.lookup(ctx, status["job"])
            self.assertFalse(hasattr(job, "ip"))
            self.assertIn("error", picker.request(ctx, {}, "test"))
            self.assertEqual(len(picker.jobs), 1)
            submit.assert_called_once()
            self.assertTrue(picker.request(ctx, {"job": job.id}, "test")["pending"])
            self.assertTrue(picker.request(ctx, {"job": job.id, "cancel": "1"}, "test")["cancelled"])
            self.assertEqual(addresses, ["test", "test"])

    def test_job_lifetime_and_visibility(self):
        p = pickbase.Picker()
        job = pickbase.Job("one")
        p.jobs[job.id] = job
        with self.assertRaises(ValueError):
            p.lookup(SimpleNamespace(ws="two"), job.id)
        ctx = SimpleNamespace(ws="one")
        result = p.request(ctx, {"job":job.id, "cancel":"1"}, "")
        self.assertTrue(result["cancelled"])
        self.assertTrue(job.stop.is_set())
        with self.assertRaises(ValueError):
            p.export(ctx, dict(job=job.id))

    def test_reject_invalid_settings(self):
        for spec in ({"max":-1},{"max":1.5},{"max":2**53},{"types":"A320"},{"min":8,"maxFreq":2},
                     {"model":True,"estimated":False},{"hours":float("nan")}):
            with self.assertRaises(ValueError):
                pickbase.config(json.dumps(spec))

    def test_background_index_uses_a_single_thread(self):
        picker = pickbase.Picker()
        self.addCleanup(picker.queue.shutdown)
        threads = []
        def check(*args):
            threads.append(threading.get_ident())
            return {}
        with patch.object(picker, "_search", check):
            for _ in range(3):
                picker.request(SimpleNamespace(ws=None,allow=lambda ip:True), {}, "")
                picker.queue.submit(lambda:None).result(5)
        self.assertEqual(len(threads),3)
        self.assertEqual(len(set(threads)),1)
