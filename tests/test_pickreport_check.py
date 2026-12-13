import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from flightcostapp.pickreport import report
from tests.test_pickreport import snapshot


def check_snapshot():
    payload = snapshot()
    plan = payload["rows"][0]
    route = plan["lines"][0]
    route.update(conv=1.65, checkConv=1.25, checkV=775_000)
    plan["lines"].append(dict(route, key="FRA-HEL", k="HEL", conv=1.05, checkConv=1.05, checkV=50_000))
    plan.update(checkV=-75_000, f=6)
    payload["conservative"] = dict(ac="E190", n=2, h=2500, f=12, lease=45_000, v=0, lines=[
        dict(key="FRA-BCN", f=8, conv=1.25, v=1_000_000),
        dict(key="FRA-CPH", f=4, conv=1.15, v=80_000),
    ])
    return payload


class PickReportCheckTest(unittest.TestCase):
    def test_selected_plan_and_rerun_have_separate_source_rows_and_totals(self):
        payload = check_snapshot()
        original = deepcopy(payload)
        book = load_workbook(BytesIO(report(payload, 0, "en")))
        sheet = book["Average fare check"]
        self.assertEqual(payload, original)
        self.assertIn("Observed paid fares from DB1C", sheet["B5"].value)
        self.assertEqual([sheet[c].value for c in ("C8", "D8", "C9", "D9")], ["A319", "E190", 1, 2])
        self.assertEqual([sheet[c].value for c in ("D21", "E21", "D22", "E22")], [1.65, 1.25, 1.05, 1.05])
        self.assertEqual([sheet[c].value for c in ("B26", "C26", "E26", "F26")],
                         ["FRA-BCN", 8, 1.25, 1_000_000])
        self.assertEqual([sheet[c].value for c in ("B27", "C27", "E27", "F27")],
                         ["FRA-CPH", 4, 1.15, 80_000])
        self.assertEqual(sheet["C13"].value, "=SUM(F21:F22)")
        self.assertEqual(sheet["D13"].value, "=SUM(F26:F27)")
        self.assertEqual(sheet["C14"].value, "=C9*C12*12")
        self.assertEqual(sheet["D14"].value, "=D9*D12*12")
        self.assertEqual(sheet["C15"].value, "=C13-C14")
        self.assertEqual(sheet["D15"].value, "=D13-D14")
        self.assertEqual(sheet["C16"].value, -75_000)
        self.assertEqual(sheet["D16"].value, 0)
        self.assertEqual(sheet["C17"].value, "=C15-C16")
        self.assertEqual(sheet["D17"].value, "=D15-D16")

    def test_no_rerun_and_older_snapshot(self):
        payload = check_snapshot()
        payload["conservative"] = None
        book = load_workbook(BytesIO(report(payload, 0)))
        sheet = book["Проверка среднего чека"]
        self.assertIn("1,25", sheet["B5"].value)
        self.assertEqual(sheet["D8"].value, "Нет допустимого варианта")
        self.assertIsNone(sheet["D15"].value)
        self.assertNotIn("Проверка среднего чека", load_workbook(BytesIO(report(snapshot(), 0))).sheetnames)

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice is needed to recalculate formulas")
    def test_recalculated_results_reconcile_with_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            source = path / "check.xlsx"
            source.write_bytes(report(check_snapshot(), 0, "en"))
            subprocess.run(["soffice", f"-env:UserInstallation={(path / 'profile').as_uri()}", "--headless",
                            "--convert-to", "xlsx", "--outdir", str(path / "out"), str(source)],
                           check=True, capture_output=True, timeout=60)
            sheet = load_workbook(path / "out" / source.name, data_only=True)["Average fare check"]
            self.assertEqual([sheet[c].value for c in ("C15", "D15", "C17", "D17")], [-75_000, 0, 0, 0])
