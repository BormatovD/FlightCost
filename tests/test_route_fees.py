"""Покрытие терминальных ставок и отдельные аэропортовые сборы."""

import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from flightcostapp import econ, serve
from flightcostapp.charges import Rule
from flightcostapp.store import Fact, Store


DAY = "2026-12-01"


@unittest.skipUnless(importlib.util.find_spec("openap"), "openap не установлен")
class RouteFees(unittest.TestCase):
    def setUp(self):
        from flightcostapp.parsers.openap_aircraft import parse
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "route.db")
        self.addCleanup(self.store.db.close)
        self.store.commit_facts([
            Fact(domain="airport", key="IST", value_text="41.27,28.75|LTFM|TR|Istanbul",
                 valid_from=DAY, source_id="test", extracted_by="test"),
            Fact(domain="airport", key="DXB", value_text="25.25,55.36|OMDB|AE|Dubai",
                 valid_from=DAY, source_id="test", extracted_by="test"),
            *[f for f in parse(b"", {"source_id": "aircraft_openap", "today": DAY})
              if f.key.startswith("A320/")],
        ])

        def rules(store, icao, day, report):
            if icao == "LTFM":
                return [Rule("approach", "per_movement", 74.4, events="landing")]
            passenger = {"carrier_type": "passenger"}
            return [Rule("passenger", "per_departing_pax", 10, events="takeoff", when=passenger),
                    Rule("pfc", "per_quantity", 5, quantity_key="pfc_pax", quantity_unit=1, events="takeoff",
                         when=passenger)]

        self.enterContext(patch.object(econ, "load_rules", rules))
        self.enterContext(patch.object(econ, "_tcz_map", return_value={}))

    def route(self, **context):
        return econ.route_economics(self.store, "IST", "DXB", aircraft="A320", as_of=DAY,
                                    load_factor=.82, charge_ctx={"OMDB": context})

    def add_rate(self, icao, rate, currency="EUR"):
        self.store.commit_facts([Fact(domain="terminal_rate", key=icao, value=rate,
                                      currency=currency, value_text='{"m_exp":0}',
                                      valid_from=DAY, source_id="test", extracted_by="test")])

    def test_missing_partial_and_explicit_zero(self):
        missing = self.route()
        self.assertEqual(missing.charge_lines["LTFM/approach"], 74.4)
        self.assertIn("landing", missing.charge_estimates["LTFM"])
        self.assertNotIn("passenger", missing.charge_estimates["OMDB"])
        estimated = sum(sum(parts.values()) for parts in missing.charge_estimates.values())
        self.assertGreater(estimated, 0)
        self.assertAlmostEqual(missing.cost["airport_charges"], (sum(missing.charge_lines.values()) + estimated) / 2)
        for charge in missing.inputs["terminal_charges"].values():
            self.assertEqual(charge["status"], "missing_rate")
            self.assertIsNone(charge["eur_per_rotation"])
            self.assertIn(charge["warning"], missing.warnings)
        self.add_rate("OMDB", 120)
        partial = self.route()
        self.assertEqual(partial.cost["terminal"], 60)
        self.assertEqual(partial.inputs["terminal_charges"]["LTFM"]["status"], "missing_rate")
        self.add_rate("LTFM", 0)
        complete = self.route()
        self.assertEqual(complete.cost["terminal"], 60)
        self.assertEqual(complete.inputs["terminal_charges"]["LTFM"],
                         {"status": "applied", "eur_per_rotation": 0.0})

    def test_missing_exchange_rate(self):
        self.add_rate("OMDB", 120, "AED")
        self.assertEqual(self.route().inputs["terminal_charges"]["OMDB"]["status"], "missing_fx")

    def test_dubai_defaults_and_pfc(self):
        regular = self.route()
        self.assertEqual(regular.charge_lines["OMDB/passenger"], 10 * regular.inputs["pax"])
        self.assertNotIn("OMDB/pfc", regular.charge_lines)
        self.assertIn("pfc_pax", regular.charge_gaps["OMDB"]["missing_input"])
        self.assertEqual(self.route(pfc_pax=20).charge_lines["OMDB/pfc"], 100)
        self.assertNotIn("OMDB/passenger", self.route(carrier_type="cargo").charge_lines)
        for invalid in (-1, 1.5, 800):
            with self.assertRaisesRegex(ValueError, "PFC"):
                self.route(pfc_pax=invalid)


@unittest.skipUnless(shutil.which("node"), "node не установлен")
class RouteFeesUI(unittest.TestCase):
    def test_coverage_text_and_amounts(self):
        html = (Path(serve.WEB) / "serve.html").read_text("utf-8")
        functions = html[html.index("function terminalInfo("):html.index("function routeHeader(")]
        script = """
const assert = require("node:assert/strict");
const APTS = [{icao:"LTFM",key:"IST"},{icao:"OMDB",key:"DXB"}];
const M = n => n, CUR = {code:"EUR"}, fUpTo1 = String, code = a => a.key, _t = String, esc = String;
const data = {LTFM:{status:"missing_rate",warning:"a"},OMDB:{status:"missing_rate",warning:"b"}};
const route = {inputs:{terminal_charges:data},warnings:["a","b"],charge_lines:{"LTFM/approach":74.4}};
assert.equal(terminalInfo(route).unavailable, true);
assert.ok(terminalInfo(route).lines[0].includes("37.2 EUR"));
assert.ok(routeRiskNote(route).includes("IST, DXB"));
assert.equal(routeRisks(route).missing.length, 0);
data.OMDB = {status:"applied",eur_per_rotation:100};
assert.equal(terminalInfo(route).unavailable,false);
assert.equal(terminalInfo(route).label,"учтён частично");
data.LTFM = {status:"applied",eur_per_rotation:0};
assert.equal(terminalInfo(route).label,"");
assert.equal(routeRiskNote(route),"");
"""
        subprocess.run([shutil.which("node"), "-e", functions + script], check=True)
