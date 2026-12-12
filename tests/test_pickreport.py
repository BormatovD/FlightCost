import copy
from io import BytesIO
import unittest

from openpyxl import load_workbook

from flightcostapp.pickreport import report


def snapshot():
    first = {"origin": "EDDF", "destination": "LEBL", "fare_eur": 120,
             "fare_kind": "market", "fare_src": "=HYPERLINK(\"file:///tmp/test\")",
             "comp_week": 9, "block_h": 2.75, "fixed_eur": 2500, "per_pax_eur": 22,
             "max_pax": 140, "seats": 150, "parts": {"fuel": [1200, 7]}}
    second = {**first, "origin": "LEBL", "destination": "EDDF", "fare_eur": 135,
              "block_h": 2.5, "max_pax": 151, "seats": 160, "comp_week": 7,
              "fixed_eur": 3500, "per_pax_eur": 28, "fare_src": "https://example.test/observed-fares"}
    config = {"base": "FRA", "ac": "A319", "max": 2, "hours": 2200, "reserve": 10,
              "share": 15, "pax": None, "lf": 90, "min": 3, "maxFreq": 14,
              "estimated": True, "model": False, "mult": 1.15}
    weeks = 365.25 / 7
    f, pax, conv, lease = 3, 135, 1.25, 75_000
    h = f * (first["block_h"] + second["block_h"]) * weeks
    marginal = (first["fare_eur"] + second["fare_eur"]) * .93 * conv * config["mult"] - 50
    risk = f * weeks * pax * marginal * .1
    v = f * weeks * (pax * marginal - 6000)
    line = {"key": "FRA-BCN", "k": "BCN", "f": f, "marketPax": 340_000,
            "marketSrc": "Airport-pair traffic", "comp": 8, "conv": conv, "pax": pax,
            "h": h, "v": v, "risk": risk, "estimated": True, "legs": [first, second]}
    plan = {"ac": "A319", "n": 1, "seats": 150, "lease": lease, "leaseSrc": "Lease source",
            "h": h, "f": f, "v": v - 12 * lease, "risk": risk, "kind": "base",
            "F": {"FRA-BCN": f}, "why": None, "lines": [line]}
    rejected = {**plan, "ac": "B738", "h": 0, "f": 0, "v": 0, "risk": 0,
                "lease": None, "lines": [], "why": "No lease rate"}
    return {"config": config, "as_of": "2026-12-11", "version": "2026.12", "created": "2026-12-11T12:00:00Z",
            "rows": [plan, rejected], "approximate": True,
            "progress": {"done": 24, "total": 24, "cached": 3, "elapsed": 1.5, "types": 2, "markets": 12},
            "excluded": [{"key": "FRA-HEL", "ac": "A319", "why": "No fare for the return leg"}]}


class PickReportTest(unittest.TestCase):
    def test_build_uses_live_formulas_with_snapshot_comparison(self):
        payload = snapshot()
        original = copy.deepcopy(payload)
        wb = load_workbook(BytesIO(report(payload, 0, "en")))
        self.assertEqual(payload, original)
        ws = wb["Summary"]
        self.assertTrue(wb.calculation.fullCalcOnLoad)
        self.assertEqual(ws.print_area, "'Summary'!$B$2:$E$32")
        self.assertEqual(ws["C22"].value, "=C20-C21")
        self.assertAlmostEqual(ws["D22"].value, payload["rows"][0]["v"])
        self.assertEqual(ws["E22"].value, "=C22-D22")
        self.assertEqual(ws["C23"].value, "=C22-'Annual model'!Q8")
        self.assertEqual(ws["C13"].value, "=C12-C11")
        self.assertIn("BCN × 3", ws["B6"].value)
        self.assertIn("2026-12-11", ws["B31"].value)
        model = wb["Annual model"]
        self.assertEqual(model["C7"].value, "='Assumptions'!C25")
        self.assertIn("MIN('Flight legs'!G7:G8", model["G7"].value)
        self.assertIn('IF(\'Assumptions\'!$C$10=""', model["F7"].value)
        self.assertEqual(model["P7"].value, "=L7-SUM(M7:O7)")
        self.assertEqual(model["Q7"].value, "=(L7-M7-O7)*'Assumptions'!$C$14")
        self.assertEqual(model["P8"].value, "=SUM(P7:P7)")
        self.assertIsNone(wb["Assumptions"]["C10"].value)
        self.assertEqual(wb["Assumptions"]["C10"].fill.fgColor.rgb, "00FFF4D8")
        self.assertEqual(wb["Alternatives"]["K8"].value, "No lease rate")
        self.assertEqual(wb["Exclusions"]["D11"].value, "No fare for the return leg")

    def test_snapshotted_sources_are_text_and_routes_retain_both_legs(self):
        wb = load_workbook(BytesIO(report(snapshot(), 0)))
        self.assertEqual(wb.sheetnames, ["Итог", "Допущения", "Расчёт", "Плечи", "Варианты", "Исключения"])
        legs = wb["Плечи"]
        self.assertEqual([legs[c].value for c in ("C7", "D7", "C8", "D8")],
                         ["EDDF", "LEBL", "LEBL", "EDDF"])
        self.assertEqual(legs["M7"].data_type, "s")
        self.assertTrue(legs["M7"].value.startswith("=HYPERLINK("))
        self.assertIsNone(legs["M7"].hyperlink)
        self.assertEqual(legs["M8"].hyperlink.target, "https://example.test/observed-fares")
        self.assertEqual(legs["F12"].value, 1200)
        self.assertEqual(legs["G13"].value, 7)
        self.assertEqual(legs["N7"].value, "=SUM(F12:F12)")
        self.assertEqual(legs["O8"].value, "=SUM(G13:G13)")
        self.assertEqual(legs["P7"].value, "=K7-N7")
        self.assertEqual(legs["Q8"].value, "=L8-O8")

    def test_detour_distances_and_ordered_points_per_leg(self):
        payload = snapshot()
        payload["rows"][0]["lines"][0].update(via=[[45., 6.], [43., 5.]], detourKm=81.25)
        legs = load_workbook(BytesIO(report(payload, 0)))["Плечи"]
        self.assertEqual([legs[c].value for c in ("R7", "R8")], [81.25, 81.25])
        self.assertEqual(legs["S7"].value, "45.000000, 6.000000 → 43.000000, 5.000000")
        self.assertEqual(legs["S8"].value, "43.000000, 5.000000 → 45.000000, 6.000000")

    def test_incomplete_geometry_warning_is_visible_on_summary(self):
        payload = dict(snapshot(), reasons={"boundaries": 1})
        book = load_workbook(BytesIO(report(payload, 0)))
        self.assertIn("границы", book["Итог"]["B4"].value)
        payload["rows"] = []
        payload["config"]["conv"] = None
        book = load_workbook(BytesIO(report(payload, 0)))
        self.assertIn("границы", book["Итог"]["B6"].value)

    def test_discloses_mixed_fare_sources_and_filter(self):
        payload = snapshot()
        payload["rows"][0]["lines"][0]["legs"][1]["fare_kind"] = "formula"
        book = load_workbook(BytesIO(report(payload, 0)))
        self.assertIn("модельная в другую — 1", book["Итог"]["B27"].value)
        self.assertEqual(book["Допущения"]["C23"].value, "Нет")
        self.assertEqual(book["Плечи"]["I8"].value, "По формуле")

    def test_conservative_fares_use_same_traffic_and_costs_and_show_plan_objective(self):
        payload = snapshot()
        plan = payload["rows"][0]
        line = plan["lines"][0]
        line.update(fares=[120, 135], fareKinds=["paid", "paired"],
                    fareSrc=["Paid fare EUR 150 before conversion", "Observed in reverse direction"],
                    stressFares=[108, 101.25])
        fare_effect = ((sum(line["stressFares"]) - sum(line["fares"])) * line["conv"]
                       * payload["config"]["mult"] * .93 * line["pax"] * line["f"] * 365.25 / 7)
        line["stressV"] = line["v"] + fare_effect
        plan["stressV"] = plan["v"] + fare_effect
        payload["leaseSources"] = {plan["ac"]: dict(fx={"rate": 1.1}, currency="USD", midpoint=82500)}
        payload["rows"].append({**plan, "kind": "robust"})
        book = load_workbook(BytesIO(report(payload, 2, "en")))

        legs = book["Flight legs"]
        self.assertEqual([legs[c].value for c in ("T7", "T8")], [108, 101.25])
        self.assertEqual(legs["T7"].fill.fgColor.rgb, "00FFF4D8")
        self.assertEqual([legs[c].value for c in ("I7", "I8")], ["Observed paid fare", "From reverse direction"])
        self.assertEqual(legs["M7"].value, "Paid fare EUR 150 before conversion · DB1C / 1.25")
        assumptions = book["Assumptions"]
        self.assertIn("frequencies and passenger counts fixed", assumptions["B29"].value)
        self.assertIn("P25/median", assumptions["B30"].value)
        self.assertIn("20 departures", assumptions["B31"].value)
        self.assertIn("Monthly midpoint", assumptions["B33"].value)

        model = book["Annual model"]
        self.assertEqual(model["S7"].value, "=I7*H7*SUM('Flight legs'!T7:T8)*'Assumptions'!D25*'Assumptions'!$C$13")
        self.assertEqual(model["T7"].value, "=S7*'Assumptions'!$C$15")
        self.assertEqual(model["U7"].value, "=S7-T7-SUM(N7:O7)")
        self.assertEqual(model["V7"].value, "=U7-P7")
        self.assertAlmostEqual(model["W7"].value, line["stressV"])
        self.assertEqual(model["X7"].value, "=U7-W7")
        self.assertEqual(model["U8"].value, "=SUM(U7:U7)")

        summary = book["Summary"]
        self.assertIn("Optimized at conservative fares", summary["B6"].value)
        self.assertEqual(summary["C23"].value, "=C22-'Annual model'!Q8")
        self.assertEqual(summary["C24"].value, "='Annual model'!U8-C21")
        self.assertAlmostEqual(summary["D24"].value, plan["stressV"])
        self.assertEqual(summary["E24"].value, "=C24-D24")
        self.assertEqual(summary["C25"].value, "=C24-C22")
        self.assertAlmostEqual(summary["D25"].value, fare_effect)

        alternatives = book["Alternatives"]
        self.assertEqual(alternatives["L7"].value, "Optimized at baseline fares")
        self.assertEqual(alternatives["L9"].value, "Optimized at conservative fares")
        self.assertEqual(alternatives["N9"].value, "=M9-I9")
        self.assertIsNone(alternatives["M8"].value)

    def test_rejects_missing_or_infeasible_selection(self):
        for index in (-1, 1, 2, False):
            with self.subTest(index=index), self.assertRaises(ValueError):
                report(snapshot(), index)


if __name__ == "__main__":
    unittest.main()
