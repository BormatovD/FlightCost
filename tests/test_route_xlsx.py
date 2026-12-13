"""Contract tests for the same flight snapshot in the calculator and Excel."""
from io import BytesIO
import unittest

from openpyxl import load_workbook

from flightcostapp.route_xlsx import build_xlsx
from flightcostapp.serve import _route_revision


def example():
    return dict(
        route=dict(origin="IST", destination="DXB", aircraft="A320", seats=170, pax=139),
        answer=dict(feasible=True, cost_total=1000),
        inputs=dict(origin_icao="LTFM", dest_icao="OMDB", as_of="2026-12-13",
                    load_factor=.82, distribution_rate=.07, month=None, fare_eur=0,
                    charge_ctx={"OMDB": {"terminal": "=1+2"}},
                    terminal_charges={"LTFM": {"eur_per_rotation": None}, "OMDB": {"eur_per_rotation": 0}}),
        cost=[dict(item=k, label=k, eur=v, prov="derived") for k, v in
              [("fuel", 830), ("airport_charges", 100), ("distribution", 70), ("terminal", 0)]],
        charge_lines={"LTFM/landing": 100, "LTFM/approach": 25},
        charge_estimates={"LTFM": {"landing": 15}},
        charge_gaps={
            "LTFM": dict(coverage={"landing": dict(status="partial", eur=115, reason="seasonal"),
                                   "parking": dict(status="zero", eur=0)}, partial_codes=["landing"],
                         seasonal=dict(periods=[dict(months=[1, 2], days=59.25, eur=110),
                                                dict(months=list(range(3, 13)), days=306, eur=146)])),
            "OMDB": dict(coverage={"passenger": dict(status="estimate", eur=60, reason="no_tariff"),
                                   "security": dict(status="missing", eur=None)}, partial_codes=[])},
        trace=[dict(n=1, label="=3*4", formula="a+b", subst="1+2", value=3, unit="EUR", src="test")],
        warnings=[])


class RouteExport(unittest.TestCase):
    def test_components_and_controls(self):
        book = load_workbook(BytesIO(build_xlsx(example())))
        self.assertEqual(book.sheetnames, ["Рейс", "Сборы", "Условия", "Разбор"])
        fees = book["Сборы"]
        self.assertEqual([fees[k].value for k in ("E7", "F7", "E8", "E9", "F10", "E11", "E15", "E16")],
                         [100, 15, 0, 25, 60, None, None, 0])
        self.assertEqual(fees["E12"].value, "=SUM(E7:E11)")
        self.assertEqual(fees["F12"].value, "=SUM(F7:F11)")
        sheet = book.active
        self.assertEqual(sheet["C9"].value, 0)
        self.assertEqual(sheet["C16"].value, "=SUM('Сборы'!E12:F12)/2")
        self.assertEqual(sheet["C17"].value, "=SUM('Сборы'!E15:E16)/2")
        self.assertEqual(sheet["C18"].value, "=SUM(C15:C17)")
        self.assertEqual(sheet["C10"].value, "=C18/C6/(1-C8)")
        self.assertIn('IF(C9=""', sheet["C11"].value)
        self.assertEqual(book["Условия"]["D6"].data_type, "s")
        self.assertEqual(book["Разбор"]["C6"].data_type, "s")
        self.assertTrue(any("SUMPRODUCT" in str(c.value) for c in book["Условия"]["E"]))

    def test_missing_fare_terminal_and_infeasible(self):
        r = example()
        r["inputs"]["fare_eur"] = None
        r["inputs"]["terminal_charges"]["OMDB"]["eur_per_rotation"] = None
        r["answer"]["feasible"] = False
        sheet = load_workbook(BytesIO(build_xlsx(r, "en"))).active
        self.assertEqual(sheet.title, "Flight")
        for key in ("C9", "C10", "C11", "C17"):
            self.assertIsNone(sheet[key].value)

    def test_revision_tracks_costs_and_conditions(self):
        r = example()
        revision = _route_revision(r)
        r["traffic"] = {"unrelated": True}
        self.assertEqual(revision, _route_revision(r))
        r["inputs"]["fare_eur"] = None
        self.assertNotEqual(revision, _route_revision(r))
        r["inputs"]["fare_eur"] = 0
        r["charge_gaps"]["OMDB"]["coverage"]["security"]["status"] = "excluded"
        self.assertNotEqual(revision, _route_revision(r))
