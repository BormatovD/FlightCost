import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from flightcostapp.fleetreport import TypePlan, build
from flightcostapp.fleetreport_xlsx import build_xlsx
from flightcostapp.network import DIST_RATE


FIXTURE = Path(__file__).parent / "fixtures" / "fleetreport_network.json"


@unittest.skipUnless(shutil.which("soffice"), "LibreOffice is needed to recalculate formulas")
class PickedNetworkExcel(unittest.TestCase):
    def test_schedules_and_sensitivities_recalculate(self):
        source = json.loads(FIXTURE.read_text())
        demand = {"share": 0.15, "pax": 100}
        results = {icao: source[icao] for icao in ("A320", "A20N")}
        for result in results.values():
            net = result["network"]
            net["pick_demand"] = demand
            for pair in result["pairs"]:
                for leg in pair["legs"]:
                    leg["stress_fare_eur"] = 0.8 * leg["fare_eur"]
                    leg["comp_week"] = 12

        # Some aircraft have payload-dependent block time (e.g. B738).
        # Exercise the second type as well as the first, in both scenarios.
        for pair in results["A20N"]["pairs"]:
            for leg in pair["legs"]:
                for article, slope in (("maintenance", -.114), ("crew", -.177)):
                    leg["parts"][article][0] -= slope * leg["seats"]
                    leg["parts"][article][1] += slope
                    leg["per_pax_eur"] += slope
                    leg["fixed_eur"] -= slope * leg["seats"]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for mode in ("own", "fixed"):
                with self.subTest(mode=mode):
                    fixture = copy.deepcopy(results)
                    for i, result in enumerate(fixture.values()):
                        start = i if mode == "own" else 0
                        result["network"]["pairs"] = result["network"]["pairs"][start:start + 1]
                        result["pairs"] = result["pairs"][start:start + 1]
                    report = build(fixture, context={"inputs": {"comparison": mode, "pick_demand": demand}})
                    expected = {t["name"]: t["plan"] for t in report["types"]}
                    source_path = path / f"{mode}.xlsx"
                    source_path.write_bytes(build_xlsx(report, fixture))
                    self._recalculate(path, source_path)
                    book = load_workbook(path / "out" / source_path.name, data_only=True)
                    summary = book["Сводка"]
                    self.assertIn({"own": "Своя сеть для каждого типа", "fixed": "Единое расписание"}[mode],
                                  summary["A2"].value)
                    self.assertEqual(book["Тип A320"]["A5"].value, "FRA-BCN")
                    self.assertEqual(book["Тип A20N"]["A5"].value, "FRA-LIS" if mode == "own" else "FRA-BCN")
                    for col in (2, 3):
                        plan = expected[summary.cell(4, col).value]
                        annual = {
                            5: plan["result"],
                            6: plan["stress_result"],
                            7: plan["pax_down_result"],
                            8: plan["result"] - .1 * plan["cost"]["fuel"],
                        }
                        for row, monthly in annual.items():
                            self.assertAlmostEqual(summary.cell(row, col).value, 12 * monthly, delta=5)

            edited = load_workbook(path / "own.xlsx")
            type_sheet = edited["Тип A320"]
            fare_col = next(c.column for c in type_sheet[4] if c.value == "Стресс-тариф, EUR")
            fare = type_sheet.cell(5, fare_col)
            fare.value += 10
            source_path = path / "edited.xlsx"
            edited.save(source_path)
            self._recalculate(path, source_path)
            original = load_workbook(path / "out" / "own.xlsx", data_only=True)
            recalculated = load_workbook(path / "out" / source_path.name, data_only=True)
            leg = original["Тип A320"]
            summary = original["Сводка"]
            col = next(c.column for c in summary[4] if c.value == "A320")
            type_plan = TypePlan("A320", results["A320"])
            increase = 12 * 10 * type_plan.conv * leg["N5"].value * leg["O5"].value * (1 - DIST_RATE)
            self.assertAlmostEqual(recalculated["Сводка"].cell(6, col).value,
                                   summary.cell(6, col).value + increase, delta=.01)

            fare.value = None
            source_path = path / "missing.xlsx"
            edited.save(source_path)
            self._recalculate(path, source_path)
            missing = load_workbook(path / "out" / source_path.name, data_only=True)["Сводка"]
            self.assertIn(missing.cell(6, col).value, (None, ""))
            self.assertEqual(missing.cell(7, col).value, summary.cell(7, col).value)

    def _recalculate(self, path, source_path):
        subprocess.run(["soffice", f"-env:UserInstallation={(path / 'profile').as_uri()}", "--headless",
                        "--convert-to", "xlsx", "--outdir", str(path / "out"), str(source_path)],
                       check=True, capture_output=True, timeout=60)
