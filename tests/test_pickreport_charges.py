"""Network export keeps the two charge families distinct and once-only."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from openpyxl import load_workbook

from flightcostapp.pickreport import report
from tests.test_pickreport import snapshot


def charged_plan():
    payload = snapshot()
    first, second = payload["rows"][0]["lines"][0]["legs"]
    # Different ordering on the return flight must not change the references.
    first["parts"] = {"fuel": [1200, 7], "airport_charges": [100, 1], "terminal": [0, 0]}
    second["parts"] = {"terminal": [45, .2], "airport_charges": [500, 3]}
    return payload


class PickReportChargesTest(unittest.TestCase):
    def test_components_by_leg_and_selected_plan(self):
        payload = charged_plan()
        payload["rows"].insert(0, snapshot()["rows"][0])
        original = deepcopy(payload)
        book = load_workbook(BytesIO(report(payload, 1)))
        self.assertEqual(payload, original)
        sheet = book["Сборы"]
        self.assertEqual(sheet.freeze_panes, "C7")
        self.assertEqual([sheet[c].value for c in ("B7", "C7", "D7", "E7")],
                         [f"='Расчёт'!{col}7" for col in "BCHI"])
        self.assertEqual(sheet["F7"].value, "='Плечи'!F13+'Плечи'!F16+D7*('Плечи'!G13+'Плечи'!G16)")
        self.assertEqual(sheet["G7"].value, "='Плечи'!F14+'Плечи'!F15+D7*('Плечи'!G14+'Плечи'!G15)")
        self.assertEqual(sheet["H7"].value, "=E7*F7")
        self.assertEqual(sheet["I7"].value, "=E7*G7")
        self.assertIn("сезонность", sheet["B10"].value)
        self.assertIn("региональные оценки", sheet["B10"].value)
        self.assertNotIn("Сборы", load_workbook(BytesIO(report(payload, 0))).sheetnames)
        self.assertEqual(book["Расчёт"]["P7"].value, "=L7-SUM(M7:O7)")

    def test_missing_leg_and_zero_are_distinct(self):
        payload = charged_plan()
        first, second = payload["rows"][0]["lines"][0]["legs"]
        del first["parts"]["airport_charges"]
        second["parts"]["terminal"] = [0, 0]
        sheet = load_workbook(BytesIO(report(payload, 0, "en")))["Charges"]
        self.assertEqual(sheet["F7"].value, "n/a")
        self.assertEqual(sheet["H7"].value, '=IF(E7=0,0,"n/a")')
        self.assertEqual(sheet["G7"].data_type, "f")
        self.assertIn("COUNT(H7:I7)", sheet["J7"].value)
        self.assertIn("COUNT(H7:H7)", sheet["H8"].value)
        self.assertIn("COUNT(J7:J7)", sheet["J8"].value)

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice is needed to recalculate formulas")
    def test_annual_amounts_follow_frequency_and_load(self):
        payload = charged_plan()
        plan = payload["rows"][0]
        second = deepcopy(plan["lines"][0])
        second.update(key="FRA-MAD", k="MAD")
        del second["legs"][1]["parts"]["terminal"]
        plan["lines"].append(second)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            content = report(payload, 0, "en")
            (path / "before.xlsx").write_bytes(content)
            edited = load_workbook(BytesIO(content))
            edited["Assumptions"]["C25"] = 5
            edited["Assumptions"]["C26"] = 0
            edited["Assumptions"]["C10"] = 90
            edited.save(path / "after.xlsx")
            subprocess.run(["soffice", f"-env:UserInstallation={(path / 'profile').as_uri()}", "--headless",
                            "--convert-to", "xlsx", "--outdir", str(path / "out"),
                            str(path / "before.xlsx"), str(path / "after.xlsx")],
                           check=True, capture_output=True, timeout=60)
            before = load_workbook(path / "out" / "before.xlsx", data_only=True)["Charges"]
            after = load_workbook(path / "out" / "after.xlsx", data_only=True)["Charges"]
            for sheet, freq, pax in [(before, 3, 135), (after, 5, 90)]:
                turns = freq * 365.25 / 7
                self.assertAlmostEqual(sheet["H7"].value, turns * (600 + pax * 4))
                self.assertAlmostEqual(sheet["I7"].value, turns * (45 + pax * .2))
                self.assertAlmostEqual(sheet["J7"].value, turns * (645 + pax * 4.2))
            self.assertEqual(before["I8"].value, "n/a")
            self.assertEqual(before["J9"].value, "n/a")
            self.assertEqual(after["I8"].value, 0)
            self.assertAlmostEqual(after["J9"].value, after["J7"].value)
