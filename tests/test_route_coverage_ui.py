"""Разбивка аэропортовых сборов и условия начисления обычного Маршрута."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest

from flightcostapp import serve
from flightcostapp.charges import parse_context_sets


@unittest.skipUnless(shutil.which("node"), "node не установлен")
class RouteChargeCoverageUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        web = Path(serve.WEB)
        page = (web / "serve.html").read_text("utf-8")
        cls.page = page
        cls.translations = json.loads((web / "i18n.json").read_text("utf-8"))
        ctx = page[page.index("const CTX ="):page.index("// Карта данных открывается")]
        risks = page[page.index("function terminalInfo("):page.index("function routeHeader(")]
        coverage = page[page.index("const ROUTE_CHARGE_ARTICLES ="):page.index("function tabRoute(")]
        cls.js = ctx + risks + coverage

    def run_js(self, checks, lang="ru"):
        script = """
const assert = require("node:assert/strict");
const translations = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const _t = text => translations[text] || text;
const M = n => n * 2, CUR = {code:"USD"}, fUpTo1 = String, code = a => a.key;
const esc = s => String(s ?? "").replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"})[c]);
const APTS = [
  {key:"SEA", icao:"KSEA", iso:"US"}, {key:"SFO", icao:"KSFO", iso:"US"},
  {key:"LAX", icao:"KLAX", iso:"US"}, {key:"IAH", icao:"KIAH", iso:"US"},
  {key:"HOU", icao:"KHOU", iso:"US"}, {key:"DXB", icao:"OMDB", iso:"AE"},
];
const CODE_RU = {approach:"Approach"};
const CHOSEN = {o:"SEA", d:"SFO", ac:"B738", op:"*"};
const controls = new Map(), nodes = new Map();
const $ = selector => {
  if (!nodes.has(selector)) nodes.set(selector, {
    value:"", innerHTML:"",
    querySelectorAll: selector => selector === "button" ? [] : [...controls.values()],
  });
  return nodes.get(selector);
};
let LAST = null;
const addClears = () => {}, draw = () => {};
const routeInput = (_, value) => value, seatsParam = () => "", toEur = Number;
const leaseObservationId = () => "";
"""
        script += self.js + checks
        result = subprocess.run(
            [shutil.which("node"), "-e", script],
            input=json.dumps(self.translations.get(lang, {})),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout


    def test_fee_statuses_amounts_and_assumptions_in_each_language(self):
        self.assertIn('<option value="">Среднее за год</option>', self.page)
        for lang in ("ru", "en", "de"):
            with self.subTest(lang=lang):
                self.run_js(
                    r"""
const route = {charge_gaps:{
  KSEA:{
    coverage:{
      landing:{status:"tariff", eur:50, reason:"published"},
      parking:{status:"zero", eur:0, reason:"published"},
      passenger:{status:"excluded", eur:null, reason:"ticket"},
      security:{status:"estimate", eur:10, reason:"regional"},
      prm:{status:"missing", eur:null, reason:"missing_input", inputs:["fee_status"]},
    },
    assumptions:{fee_status:"non_signatory", terminal_apron:false, terminal:"<A>"},
    landing_options:[
      {conditions:{fee_status:"non_signatory", terminal_apron:true}, eur:75},
      {conditions:{fee_status:"signatory", terminal_apron:false}, eur:45},
    ],
  },
  KSFO:{
    coverage:{
      landing:{status:"partial", eur:100, reason:"seasonal"},
      parking:{status:"zero", eur:0, reason:"published"},
      passenger:{status:"excluded", eur:null, reason:"ticket"},
      security:{status:"tariff", eur:30, reason:"published"},
      prm:{status:"zero", eur:0, reason:"published"},
    },
    seasonal:{min_eur:120, mean_eur:130, max_eur:140, periods:[{estimates:{landing:100}}]},
  },
}};
const html = routeChargeCoverage(route);
assert.match(html, /id="route-charge-coverage"/);
assert.match(html, /scope="col">SEA/);
assert.match(html, /scope="col">SFO/);
assert.match(html, /scope="col" class="r">USD /);
assert.equal((html.match(/scope="row"/g) || []).length, 10);
assert.match(html, /class="v">100<\/td>/);
assert.match(html, /class="v">0<\/td>/);
assert.match(html, /class="v">—<\/td>/);
assert.match(html, /class="v">20<\/td>/);
assert.match(html, /class="v">200<\/td>/);
assert.match(html, /<b>260 USD<\/b>/);
assert.match(html, /240–280 USD/);
assert.match(html, /90–150 USD/);
assert.match(html, /&lt;A&gt;/);
assert.doesNotMatch(html, /fee_status|non_signatory|terminal_apron|<A>/);
for (const label of [
  "Среднее за год по всем сборам", "учтено частично", "оплачивается с билетом",
  "Варианты посадочного сбора", "договор с аэропортом", "использование перрона у терминала",
  "для части месяцев применены оценки", "Плановые допущения",
  "по региональным ставкам", "не хватает данных о рейсе", "без договора",
  "Начисление", "Аэропортовые сборы по статьям",
]) {
  if (Object.keys(translations).length) assert.ok(translations[label], label);
  assert.ok(html.includes(_t(label)), label);
}
const plus = routeChargeCoverage({charge_gaps:{KSFO:{coverage:{landing:{status:"tariff",eur:50}}}},
  charge_lines:{"KSFO/landing":50,"KSFO/approach":15,"KSFO/other":3,"KSEA/approach":200}});
assert.match(plus, /Approach/);
assert.match(plus, /<b>136<\/b>/);
const risk = routeRiskNote(route);
assert.match(risk, /id="route-risk"/);
assert.ok(risk.includes(_t("Пропущено статей сборов — {1}").replace("{1}", "1")));
assert.ok(risk.includes(_t("Учтено частично — {1}").replace("{1}", "1")));
assert.ok(risk.includes(_t("Есть оценочные ставки")));
assert.equal(routeChargeCoverage({charge_gaps:{KSFO:{lost_codes:["landing"]}}}), "");
assert.equal(routeRiskNote({charge_gaps:{KSFO:{coverage:{parking:{status:"zero"}}}}}), "");
const seasonalTariff = {charge_gaps:{KSFO:{coverage:{landing:{status:"tariff", reason:"seasonal", eur:50}},
  seasonal:{min_eur:0, mean_eur:50, max_eur:65, periods:[{estimates:{}}]}}}};
assert.equal(routeRiskNote(seasonalTariff), "");
assert.ok(routeChargeCoverage(seasonalTariff).includes(_t("ставки различаются по месяцам")));
""",
                    lang,
                )

    def test_per_airport_controls_round_trip_as_typed_route_conditions(self):
        serialized = self.run_js(
            r"""
for (const code of ["SEA", "SFO"]) {
  ctxAt = code;
  drawCtx();
  assert.match($("#ctxfields").innerHTML, /data-ctx="fee_status"/);
  assert.match($("#ctxfields").innerHTML, /value="" +>не задано/);
}
CHOSEN.o = "IAH";
ctxAt = "IAH";
LAST = {charge_gaps:{KIAH:{missing_input:["fee_status"]}, KHOU:{assumptions:{fee_status:"non_signatory"}}}};
drawCtx();
assert.match($("#ctxfields").innerHTML, /data-ctx="fee_status"/);
assert.doesNotMatch($("#ctxfields").innerHTML, /value="non_signatory" selected/);

CHOSEN.o = "HOU";
ctxAt = "HOU";
drawCtx();
assert.match($("#ctxfields").innerHTML, /data-ctx="fee_status"/);
assert.doesNotMatch($("#ctxfields").innerHTML, /value="non_signatory" selected/);

CHOSEN.o = "DXB";
ctxAt = "DXB";
drawCtx();
assert.doesNotMatch($("#ctxfields").innerHTML, /data-ctx="fee_status"/);

CHOSEN.o = "LAX";
ctxAt = "LAX";
drawCtx();
assert.match($("#ctxfields").innerHTML, /data-ctx="landing_permit"/);
assert.match($("#ctxfields").innerHTML, /data-ctx="terminal_apron"/);
assert.doesNotMatch($("#ctxfields").innerHTML, /value="permitted" selected|value="false" selected/);
assert.equal(params().has("set"), false);

function select(key, value) {
  const element = {dataset:{ctx:key}, value, addEventListener(event, callback) {
    assert.equal(event, "input");
    this.input = callback;
  }};
  controls.set(key, element);
  drawCtx();
  element.input();
}
select("landing_permit", "permitted");
select("terminal_apron", "false");
assert.equal(ctxVal.LAX.terminal_apron, "false");
ctxAt = "SFO";
select("fee_status", "non_signatory");
select("fee_status", "");
assert.equal(Object.hasOwn(ctxVal.SFO, "fee_status"), false);
select("fee_status", "signatory");
assert.match($("#ctxfields").innerHTML, /value="non_signatory"/);
assert.equal(params().get("month"), "");
process.stdout.write(params().get('set'));
"""
        )
        expected = {
            "LAX": {"landing_permit": "permitted", "terminal_apron": False},
            "SFO": {"fee_status": "signatory"},
        }
        self.assertEqual(parse_context_sets(serialized.split("~")), expected)
