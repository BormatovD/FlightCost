"""Recalculate the fleet workbook with demand limits from network comparison."""

import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from flightcostapp.fleetreport import build
from flightcostapp.fleetreport_xlsx import build_xlsx
from flightcostapp.network import WEEKS_PER_MONTH


class FleetComparison(unittest.TestCase):
    def test_limit_applies_to_both_legs_and_price_sweep_but_not_share_mode(self):
        fixtures = pathlib.Path(__file__).resolve().parent / "fixtures"
        data = json.loads((fixtures / "fleetreport_network.json").read_text())["A320"]
        results = {"A320": data}
        before = build(results, assume={"mode":"share"})["types"][0]["plan"]
        data["network"]["pick_demand"] = {"share": .15, "pax": 25}
        report = build(results, assume={"mode":"fleet", "lf_target": .9})
        plan = report["types"][0]["plan"]
        for pair in plan["pairs"]:
            pax = [leg["pax"] for leg in pair["legs"]]
            self.assertEqual(pax[0], pax[1])
            self.assertLessEqual(pax[0], 25)
            self.assertLessEqual(pair["need_share"], .15 + 1e-8)
        for row in report["price_sweep"]:
            self.assertAlmostEqual(row["types"]["A320"]["pax"], plan["pax"])
        self.assertEqual(before, build(results, assume={"mode":"share"})["types"][0]["plan"])


@unittest.skipUnless(shutil.which("soffice"), "нет LibreOffice — формулы не пересчитать")
class DemandLimitedExcel(unittest.TestCase):
    def test_round_trip_passengers_and_result_match_the_report(self):
        import openpyxl

        fixtures = pathlib.Path(__file__).resolve().parent / "fixtures"
        fixture = json.loads((fixtures / "fleetreport_network.json").read_text())["A320"]
        result = {"A320": fixture}
        fixture["network"]["pick_demand"] = {"share": 0.15, "pax": 80}
        pairs = fixture["pairs"]
        # The saved fixture rounds time and cost coefficients separately.
        # Restore the two identities used by live exports before cent checks.
        net = fixture["network"]
        for pair in pairs:
            for leg in pair["legs"]:
                leg["parts"]["maintenance"][0] = net["maint_fh"] * leg["block_h"] + net["maint_fc"]
                leg["parts"]["fuel"] = [leg[k] * leg["fuel_price"]
                                        for k in ("fuel_kg0", "fuel_kg_per_pax")]
        pairs[0]["market_pax_month"] = 10_000
        pairs[0]["legs"][0]["comp_week"] = 54
        pairs[0]["legs"][1]["comp_week"] = None
        pairs[0]["legs"][1]["parts"]["crew"][0] *= 1.5
        pairs[2]["legs"][1]["max_pax"] = 37
        pairs[3]["market_pax_month"] = 10_000
        pairs[4]["market_pax_month"] = None
        fixture["network"]["pairs"][4]["freq_week"] = 0
        report = build(result, assume={"mode": "fleet", "lf_target": 0.8})
        plan = report["types"][0]["plan"]

        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp)
            source = folder / "fleet.xlsx"
            source.write_bytes(build_xlsx(report, result))
            subprocess.run(
                ["soffice", f"-env:UserInstallation={(folder / 'profile').as_uri()}",
                 "--headless", "--convert-to", "xlsx", "--outdir", str(folder / "out"), str(source)],
                check=True, capture_output=True, timeout=180,
            )
            wb = openpyxl.load_workbook(folder / "out" / source.name, data_only=True)
            self.addCleanup(wb.close)

            self.assertEqual(wb["Допущения"]["K23"].value, 0.15)
            self.assertEqual(wb["Допущения"]["L23"].value, 80)
            sheet = wb["Тип A320"]
            self.assertEqual(sheet["AS5"].value, 54)
            self.assertEqual(sheet["AS11"].value, 0)
            expected = (10_000 * 0.1 / (12 * WEEKS_PER_MONTH), 80, 37,
                        10_000 * 0.15 / (12 * WEEKS_PER_MONTH), 0)
            for row, pax in zip(range(5, 15, 2), expected):
                self.assertAlmostEqual(sheet[f"O{row}"].value, pax)
                self.assertAlmostEqual(sheet[f"O{row + 1}"].value, pax)

            summary = {values[0]: values[1] for values in wb["Сводка"].values if len(values) >= 2}
            self.assertAlmostEqual(summary["Наш объём, пасс./мес"], plan["pax"], places=5)
            self.assertAlmostEqual(summary["Результат за месяц"], plan["result"], delta=5.0)
            self.assertEqual(summary["Бортов всего"], plan["fleet"])
            self.assertAlmostEqual(summary["Результат за год, EUR"], plan["result"]*12, delta=.01)
