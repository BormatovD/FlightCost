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


CASES = (
    ("observed", 0, (0, 0), "Direct observations"),
    ("historical", 30, (25, 35), "Historical frequencies"),
    ("partial", 15, (15, None), "Partial coverage"),
    ("missing", 0, (None, None), "No data"),
)


def competition_snapshot():
    payload = snapshot()
    payload["config"].update(evidence="observed", share=80)
    plan = payload["rows"][0]
    original = plan["lines"][0]
    plan["lines"] = []
    for kind, count, directions, _ in CASES:
        line = deepcopy(original)
        line.update(key=f"FRA-{kind}", k=kind, marketPax=30_000, stressFares=[108, 121.5],
                    comp=count, compKind=kind, compSrc=None if kind == "missing" else f"{kind} · 2025")
        for leg, value in zip(line["legs"], directions):
            leg["comp_week"] = value
        plan["lines"].append(line)
    return payload


class PickReportEvidenceTest(unittest.TestCase):
    def test_mode_label_in_selected_and_empty_reports(self):
        labels = (("all", "Все доступные данные"), ("observed", "Наблюдаемый рынок"),
                  ("strict", "Строгий отбор"))
        for mode, label in labels:
            with self.subTest(mode=mode):
                payload = snapshot()
                payload["config"].update(evidence=mode, conv=None)
                book = load_workbook(BytesIO(report(payload, 0)))
                self.assertEqual(book["Итог"]["C14"].value, label)
                self.assertEqual(book["Допущения"]["C4"].value, label)
                payload["rows"] = []
                empty = load_workbook(BytesIO(report(payload, 0)))
                self.assertEqual(empty["Итог"]["C27"].value, label)

    def test_statuses_sources_and_directional_values(self):
        book = load_workbook(BytesIO(report(competition_snapshot(), 0, "en")))
        inputs, legs = book["Assumptions"], book["Flight legs"]
        for index, (kind, count, directions, status) in enumerate(CASES):
            with self.subTest(kind=kind):
                row = 25 + index
                self.assertEqual(inputs[f"F{row}"].value, None if kind == "missing" else count)
                self.assertEqual(inputs[f"I{row}"].value, status)
                self.assertEqual(inputs[f"J{row}"].value, None if kind == "missing" else f"{kind} · 2025")
                self.assertEqual(tuple(legs[f"J{r}"].value for r in (7 + 2 * index, 8 + 2 * index)),
                                 directions)
        self.assertIn("ISNUMBER('Assumptions'!F28)", book["Annual model"]["E10"].value)
        self.assertEqual(book["Summary"]["C22"].value, "=C20-C21")
        self.assertEqual(book["Summary"]["C23"].value, "=C22-'Annual model'!Q11")
        self.assertEqual(book["Summary"]["C24"].value, "='Annual model'!U11-C21")

    def test_legacy_missing_competition_is_blank(self):
        payload = snapshot()
        line = payload["rows"][0]["lines"][0]
        line["comp"] = 0
        for leg in line["legs"]:
            leg["comp_week"] = None
        book = load_workbook(BytesIO(report(payload, 0, "en")))
        self.assertEqual(book["Summary"]["C14"].value, "Mode not recorded")
        self.assertIsNone(book["Assumptions"]["F25"].value)
        self.assertEqual(book["Assumptions"]["I25"].value, "No data")

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice is needed to recalculate formulas")
    def test_recalculated_summary_and_editable_frequency(self):
        payload = competition_snapshot()
        content = report(payload, 0, "en")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            source = path / "original.xlsx"
            source.write_bytes(content)
            self._assert_recalculated(path, source, (0.8, 3 / 33, 3 / 18, 0.8))

            edited = load_workbook(BytesIO(content))
            edited["Assumptions"]["F28"] = 60
            source = path / "edited.xlsx"
            edited.save(source)
            self._assert_recalculated(path, source, (0.8, 3 / 33, 3 / 18, 3 / 63))

    def _assert_recalculated(self, path, source, shares):
        subprocess.run(["soffice", f"-env:UserInstallation={(path / 'profile').as_uri()}", "--headless",
                        "--convert-to", "xlsx", "--outdir", str(path / "out"), str(source)],
                       check=True, capture_output=True, timeout=60)
        wb = load_workbook(path / "out" / source.name, data_only=True)
        model, summary = wb["Annual model"], wb["Summary"]
        for row, share in enumerate(shares, 7):
            self.assertAlmostEqual(model[f"E{row}"].value, share)
        carried = 30_000 * sum(shares)
        flights_in_each_direction = 3 * 365.25 / 7
        base_margin = sum((120, 135)) * 1.25 * 1.15 * 0.93 - 50
        stress_margin = sum((108, 121.5)) * 1.25 * 1.15 * 0.93 - 50
        fixed_and_lease = 6000 * flights_in_each_direction * len(shares) + 12 * 75_000
        for row, result in ((22, carried / 2 * base_margin - fixed_and_lease),
                            (23, carried / 2 * base_margin * .9 - fixed_and_lease),
                            (24, carried / 2 * stress_margin - fixed_and_lease)):
            self.assertAlmostEqual(summary[f"C{row}"].value, result, places=5)


if __name__ == "__main__":
    unittest.main()
