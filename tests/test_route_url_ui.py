"""Публичный расчёт открывается по тому же адресу в чистом сеансе."""

from pathlib import Path
import shutil
import subprocess
import unittest

from flightcostapp import serve


@unittest.skipUnless(shutil.which("node"), "node не установлен")
class RouteUrlFrontend(unittest.TestCase):
    def test_confirmed_route_url_round_trip(self):
        html = (Path(serve.WEB) / "serve.html").read_text("utf-8")

        def function(name):
            start = html.index(f"function {name}(")
            return html[start:html.index("\n}", start) + 2]

        state = html[html.index("const routeExampleFareEur ="):html.index("function routeLinkNumber(")]
        functions = "\n".join(function(name) for name in (
            "routeLinkNumber", "readPublicRouteInputs", "syncRouteUrl", "params",
            "routeInput", "setRouteInput", "seatsParam", "readTicketLink",
        ))
        script = r'''
const assert = require("node:assert/strict");
const NET = {on: false};
const PATH_LANG = "ru", LANG = "ru", DEV_PROBE = true;
const CUR = {code: "USD", rate: 1.17};
const APTS = [{icao: "EDDF", key: "FRA"}, {icao: "LTFM", key: "IST"}];
const ACS = [{icao: "B738", seats_max: 189, seats_typical: 180}];
const CHOSEN = {o: "FRA", d: "IST", ac: "B738", op: "own"};
const CHOSEN_ICAO = id => APTS.find(a => a.key === CHOSEN[id])?.icao;
const ctxVal = {};
const ctxAirports = () => [CHOSEN.o, CHOSEN.d];
const isAirportCode = code => /^[A-Z0-9]{3,4}$/.test(code);
const exactRouteInputs = new Map();
const markClear = () => {};
const toEur = value => value === "" ? "" : +value / CUR.rate;
const M = value => value * CUR.rate;
const leaseObservationId = () => "";
let arenaScenario = null, linkedTicket = null, workspace = null;
const wsKey = () => workspace;
let location = new URL("https://flightcost.app/ru/calc?probe=dev&_private=ignored");
const history = {replaceState(state, title, url) { location = new URL(url); }};
const nodes = {};
const $ = selector => nodes[selector] ||= {
  value: "", defaultValue: selector === "#fare" ? "95" : "",
  style: {}, events: {}, addEventListener(name, fn) { this.events[name] = fn; },
};
$("#layout").options = ["*", "max", "own", "LH"].map(value => ({value}));
'''
        script += state + functions + r'''
$("#lf").value = "82";
$("#seatsv").value = "174";
$("#fare").value = "175.51";
$("#fare").events.input();
$("#lease").value = "0";
$("#hours").value = "290.5";
$("#mfh").value = "450";
$("#mfc").value = "345";
$("#month").value = "7";
$("#alt").value = "200";
$("#acage").value = "0";
const before = params().toString();
const shared = syncRouteUrl();
assert.equal(shared, location.href);
const q = new URL(shared).searchParams;
assert.equal(q.get("probe"), "dev");
assert.equal(q.get("cur"), "USD");
assert.equal(q.get("o"), "EDDF");
assert.equal(q.get("d"), "LTFM");
assert.equal(q.get("ac"), "B738");
assert.equal(q.get("month"), "7");
assert.equal(q.get("load"), "82");
assert.equal(q.has("_private"), false);
assert.equal(q.has("fare_src"), false);

for (const el of Object.values(nodes)) el.value = "";
CHOSEN.op = "*";
exactRouteInputs.clear();
$("#month").value = q.get("month");
$("#acage").value = q.get("age");
$("#lf").value = q.get("load");
readPublicRouteInputs(q);
assert.equal($("#layout").value, "own");
assert.equal(String($("#seatsv").value), "174");
assert.equal($("#fare").value, 175.51);
assert.equal(params().toString(), before);
assert.equal(syncRouteUrl(), shared);

NET.on = true;
CHOSEN.ac = "A320";
assert.equal(syncRouteUrl(), null);
assert.equal(location.href, shared);
NET.on = false;
CHOSEN.ac = "B738";
assert.equal(syncRouteUrl(), shared);
workspace = "private-workspace";
$("#hours").value = "999";
assert.equal(syncRouteUrl(), null);
assert.equal(location.href, shared);
workspace = null;
CHOSEN.ac = "USER:PRIVATE";
assert.equal(syncRouteUrl(), null);
assert.equal(location.href, shared);
CHOSEN.ac = "B738";
for (const fragment of ["arena=saved", "route=saved"]) {
  location.hash = fragment;
  if (fragment.startsWith("arena=")) arenaScenario = new URLSearchParams();
  assert.equal(syncRouteUrl(), null);
  assert.equal(location.hash, "#" + fragment);
}
arenaScenario = null;
location.hash = "";

readPublicRouteInputs(new URLSearchParams("layout=max&fare=95&fare_src=example"));
assert.equal(seatsParam(), 189);
assert.equal(fareIsExample, true);
assert.equal(new URL(syncRouteUrl()).searchParams.get("fare_src"), "example");
readPublicRouteInputs(new URLSearchParams("layout=LH&fare="));
assert.equal(params().get("operator"), "LH");
assert.equal(params().get("fare"), "");
assert.equal(fareIsExample, false);
readTicketLink(new URLSearchParams("o=EDDF&d=LTFM&ticket_final=LTFM&" +
  "ticket_fee_event=arrival&ticket_fee_pax=40&ticket_initial_issue=2026-03-01&as_of=2026-09-10"));
assert.equal(new URL(syncRouteUrl()).searchParams.get("ticket_fee_pax"), "40");
$("#month").value = "8";
assert.equal(new URL(syncRouteUrl()).searchParams.has("ticket_fee_pax"), false);
ctxVal.FRA = {park_h: "1"};
assert.equal(syncRouteUrl(), null);
assert.equal(location.searchParams.has("set"), false);
'''
        result = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
