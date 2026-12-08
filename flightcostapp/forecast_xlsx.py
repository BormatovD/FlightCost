"""Excel export of the published passenger demand series."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from io import BytesIO

from .forecast_language import catalogue

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
COPY = {
    "ru": {
        "download": "Скачать базовый прогноз в Excel", "issued": "Выпуск от",
        "scope": "Мир и субрегионы ({regions})", "unit": "Пассажирские сегменты в год",
        "sheet": "Прогноз", "title": "Прогноз пассажиропотока", "scenario": "Базовый сценарий",
        "source": "Методика прогноза", "region": "География", "code": "ID региона", "estimate": "оценка",
    },
    "en": {
        "download": "Download the baseline forecast (Excel)", "issued": "Edition of",
        "scope": "World and {regions} subregions", "unit": "Passenger segments per year",
        "sheet": "Forecast", "title": "Air passenger demand forecast", "scenario": "Baseline scenario",
        "source": "Forecast methodology", "region": "Geography", "code": "Region ID", "estimate": "estimate",
    },
    "de": {
        "download": "Basisprognose als Excel-Datei herunterladen", "issued": "Ausgabe vom",
        "scope": "Welt und {regions} Teilregionen", "unit": "Passagiersegmente pro Jahr",
        "sheet": "Prognose", "title": "Prognose des Fluggastaufkommens", "scenario": "Basisszenario",
        "source": "Prognosemethodik", "region": "Gebiet", "code": "Regions-ID", "estimate": "Schätzung",
    },
}


@dataclass(frozen=True)
class DemandSeries:
    issued: str
    estimate_year: int
    years: tuple[int, ...]
    rows: tuple[tuple[str, str, tuple[float, ...]], ...]

    @property
    def subregions(self) -> int:
        return len(self.rows) - 1


def demand_series(issued: str, series: dict) -> DemandSeries:
    regions = series["regions"]
    world = regions["world"]
    issue_year = series.get("issue_year", date.fromisoformat(issued).year)
    if type(issue_year) is not int:
        raise ValueError("Forecast has no valid estimate year")
    # The selector lists a few horizons. The workbook includes every annual value.
    years = tuple(sorted(int(year) for year in world["forecast"] if int(year) >= issue_year))
    if not years:
        raise ValueError("Forecast has no annual demand values")
    rows = []
    codes = ["world"] + [code for code in regions if code != "world"]
    for code in codes:
        region = regions[code]
        name = region["ru"]
        values = tuple(region["forecast"][str(year)] for year in years)
        if not isinstance(name, str) or not name or any(
                type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("Forecast has an incomplete regional demand series")
        rows.append((code, name, values))
    return DemandSeries(issued, issue_year, years, tuple(rows))


@lru_cache(maxsize=6)
def build_xlsx(demand: DemandSeries, lang: str, source_url: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.workbook.properties import CalcProperties

    t = COPY[lang]
    names = {} if lang == "ru" else catalogue(lang)[0]
    issued = date.fromisoformat(demand.issued)
    book = Workbook()
    book.calculation = CalcProperties(calcMode="autoNoTable", iterate=True, iterateCount=100, iterateDelta=0.001)
    sheet = book.active
    sheet.title = t["sheet"]
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "D9"
    sheet.column_dimensions["A"].width = 2.83
    sheet.column_dimensions["B"].width = 33
    sheet.column_dimensions["C"].width = max(14, max(len(code) for code, _, _ in demand.rows) + 2)
    end = 3 + len(demand.years)
    for column in range(4, end + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 17

    sheet["B2"] = t["title"]
    sheet["B3"] = t["scenario"]
    sheet["B5"] = t["issued"]
    sheet["C5"] = issued
    sheet["C5"].number_format = "yyyy-mm-dd"
    sheet["B6"] = t["unit"]
    sheet["D6"] = t["scope"].format(regions=demand.subregions)
    sheet["B7"] = t["source"]
    sheet["B7"].hyperlink = source_url
    sheet.append([None, t["region"], t["code"], *demand.years])
    for code, name, values in demand.rows:
        sheet.append([None, names.get(name, name), code, *values])
        for column in (2, 3):
            sheet.cell(sheet.max_row, column).data_type = "s"

    font = "Helvetica Neue"
    for row in sheet.iter_rows(min_row=2, min_col=2, max_col=end):
        for cell in row:
            cell.font = Font(name=font, size=10, color="232B32")
            cell.alignment = Alignment(vertical="center")
    sheet["B2"].font = Font(name=font, size=14, bold=True, color="233B50")
    sheet["C5"].alignment = Alignment(horizontal="left", vertical="center")
    rule = Border(bottom=Side(style="thin", color="AEC6D6"))
    for cell in sheet[2][1:end]:
        cell.border = rule
    sheet.row_dimensions[2].height = 22
    sheet["B7"].font = Font(name=font, size=10, color="157FB0", underline="single")
    for cell in sheet[8][1:end]:
        cell.font = Font(name=font, size=10, bold=True, color="233B50")
        cell.fill = PatternFill("solid", fgColor="F2F2F2")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    if demand.years[0] == demand.estimate_year:
        sheet["D8"].number_format = f'0 "{t["estimate"]}"'
    for row in sheet.iter_rows(min_row=9, min_col=4, max_col=end):
        for cell in row:
            cell.number_format = "#,##0"
            cell.alignment = Alignment(horizontal="right", vertical="center")
    for cell in sheet[9][1:end]:
        cell.font = Font(name=font, size=10, bold=True, color="233B50")
    for row in range(8, sheet.max_row + 1):
        sheet.row_dimensions[row].height = 14

    sheet.print_title_rows = "1:8"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    out = BytesIO()
    book.save(out)
    return out.getvalue()
