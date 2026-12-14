"""Регрессии обычного маршрута — одинаковые аэропорты, чек и комиссия."""

from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import Mock

from flightcostapp import serve


class RouteVerdict(unittest.TestCase):
    def test_same_airport_after_resolving_codes(self):
        context = Mock(spec=serve.Context)
        context._kwargs.return_value = {}
        context.resolve.side_effect = lambda value: {"EDDF": "FRA", "FRA": "FRA"}[value]
        result = serve.Context.route(context, {"origin": "FRA", "destination": "EDDF"})
        self.assertEqual(result["code"], "same_airport")
        self.assertNotIn("answer", result)

    @unittest.skipUnless(shutil.which("node"), "node не установлен")
    def test_fare_and_sales_commission(self):
        html = (Path(serve.WEB) / "serve.html").read_text("utf-8")
        functions = html[html.index("function routeVerdict("):html.index("function routeRisks(")]
        script = r'''
const assert = require("node:assert/strict");
const cu = x => x, _t = x => x, fUpTo1 = x => Number(x.toFixed(1)).toString();
let exchange = 1;
const M = n => n * exchange;
const run = (fare, rate = .07, feasible = true, pax = 155) => routeVerdict({
  answer: {breakeven_fare_eur: 159.2, feasible},
  route: {pax}, inputs: {fare_eur: fare, distribution_rate: rate}
});
assert.equal(run(null).balance, null);
assert.equal(run(null).label, "чек не задан");
assert.equal(run(0).priced, true);
assert.ok(run(0).balance < 0);
assert.ok(run(159).label.includes("не хватает 0.2"));
assert.ok(run(159.19).label.includes("не хватает менее 0.1"));
assert.equal(run(159.2).balance, 0);
assert.equal(run(159.2).label, "На уровне безубыточности");
assert.ok(run(159.21).label.includes("запас менее 0.1"));
assert.equal(run(160, .07, false).balance, null);
assert.equal(run(160, .07, true, 0).balance, null);
for (const rate of [0, .07, .15]) {
  const net = (150 * 155 - 159.2 * 155) * (1 - rate);
  for (exchange of [1, 1.08, 94.2]) {
    assert.ok(Math.abs(run(150, rate).balance - net * exchange) < 1e-8);
  }
}
'''
        result = subprocess.run([shutil.which("node"), "-e", functions + script],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
