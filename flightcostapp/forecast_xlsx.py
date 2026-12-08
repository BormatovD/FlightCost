"""Excel export of the published passenger demand series."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from io import BytesIO

from .forecast_language import catalogue

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ROUTE_GROUPS = ("domestic", "within_region", "between_regions")
# The MLIT panel keys use Japanese airport names. Selected codes are also
# documented in the project's national-observed.csv route evidence.
MLIT_LABELS = {
    "中部": "NGO", "大阪": "Osaka", "宮崎": "KMI", "広島": "HIJ", "成田": "NRT", "新千歳": "CTS", "松山": "MYJ",
    "熊本": "KMJ", "福岡": "FUK", "羽田": "HND", "那覇": "OKA", "長崎": "NGS", "鹿児島": "KOJ",
}
COPY = {
    "ru": {
        "download": "Скачать базовый прогноз в Excel", "issued": "Выпуск от",
        "scope": "Мир и субрегионы ({regions})", "unit": "Пассажирские сегменты в год",
        "sheet": "Прогноз", "title": "Прогноз пассажиропотока", "scenario": "Базовый сценарий",
        "source": "Методика прогноза", "region": "География", "code": "ID региона", "estimate": "оценка",
        "route_scope": "Маршруты по субрегионам",
        "carrier_basis": "Субрегионы по месту регистрации перевозчика",
        "route_sheet": "Маршруты", "route_title": "Прогноз по маршрутам и субрегионам вылета",
        "route_cutoff": "Срез маршрутных данных", "rank": "Место", "market": "Маршрут или группа",
        "panel_source": "Источник", "pairs": "Пар с данными",
        "route_rank": "До {limit} пар на субрегион по прогнозу на {year} год. Объёмы указаны в пассажирских сегментах за год.",
        "route_basis": "Каждый сегмент отнесён к месту вылета. Внутри субрегиона в строке пары учтены оба направления.",
        "route_coverage": "Сумма включает покрытые пары и модельный поток без разбивки по маршрутам. На первом листе география по регистрации перевозчика.",
        "other": ("Прочие внутри страны или территории", "Прочие международные внутри субрегиона",
                  "Прочие между субрегионами"),
        "uncovered": "Поток без разбивки по маршрутам", "total_departures": "Всего сегментов из субрегиона",
    },
    "en": {
        "download": "Download the baseline forecast (Excel)", "issued": "Edition of",
        "scope": "World and {regions} subregions", "unit": "Passenger segments per year",
        "sheet": "Forecast", "title": "Air passenger demand forecast", "scenario": "Baseline scenario",
        "source": "Forecast methodology", "region": "Geography", "code": "Region ID", "estimate": "estimate",
        "route_scope": "Routes by subregion", "carrier_basis": "Subregions by airline registration",
        "route_sheet": "Routes", "route_title": "Route demand by departure subregion",
        "route_cutoff": "Route data cutoff", "rank": "Rank", "market": "Route or group",
        "panel_source": "Source", "pairs": "Covered pairs",
        "route_rank": "Up to {limit} pairs per subregion, ranked by the {year} forecast. Volumes are annual passenger segments.",
        "route_basis": "Each segment is counted where it departs. A pair within one subregion includes both directions.",
        "route_coverage": "Totals include covered pairs and modelled traffic without a route breakdown. The first sheet uses airline registration.",
        "other": ("Other domestic pairs", "Other international pairs within the subregion", "Other pairs between subregions"),
        "uncovered": "Traffic without a route breakdown", "total_departures": "Total segments departing the subregion",
    },
    "de": {
        "download": "Basisprognose als Excel-Datei herunterladen", "issued": "Ausgabe vom",
        "scope": "Welt und {regions} Teilregionen", "unit": "Passagiersegmente pro Jahr",
        "sheet": "Prognose", "title": "Prognose des Fluggastaufkommens", "scenario": "Basisszenario",
        "source": "Prognosemethodik", "region": "Gebiet", "code": "Regions-ID", "estimate": "Schätzung",
        "route_scope": "Strecken nach Teilregion", "carrier_basis": "Teilregionen nach Sitzstaat der Fluggesellschaft",
        "route_sheet": "Strecken", "route_title": "Streckennachfrage nach Abflugregion",
        "route_cutoff": "Datenstand der Strecken", "rank": "Rang", "market": "Strecke oder Gruppe",
        "panel_source": "Quelle", "pairs": "Erfasste Paare",
        "route_rank": "Bis zu {limit} Paare je Teilregion, sortiert nach der Prognose für {year}. Die Werte sind jährliche Passagiersegmente.",
        "route_basis": "Jedes Segment zählt am Abflugort. Bei einem Paar innerhalb einer Teilregion sind beide Richtungen enthalten.",
        "route_coverage": "Die Summe enthält erfasste Paare und modellierten Verkehr ohne Streckenaufschlüsselung. Das erste Blatt nutzt den Sitzstaat.",
        "other": ("Übrige Inlandsstrecken", "Übrige internationale Strecken innerhalb der Teilregion",
                  "Übrige Strecken zwischen Teilregionen"),
        "uncovered": "Verkehr ohne Streckenaufschlüsselung", "total_departures": "Segmente ab der Teilregion insgesamt",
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


def route_panel(payload: bytes, core_digest: str, issued: str, periods: tuple,
                remainder: tuple[float, ...], regions: frozenset[str]) -> dict:
    """Check that the route panel partitions the matching edition's departure totals."""
    panel = json.loads(payload)
    years = [year for year, _ in periods]
    by_region = panel["regions"]
    if (panel["schema"] != 1 or panel["core_sha256"] != core_digest or panel["issued_on"] != issued
            or panel["years"] != years or panel["rank_year"] not in years or panel["limit"] != 15
            or date.fromisoformat(panel["cutoff"]) > date.fromisoformat(issued) or set(by_region) != regions):
        raise ValueError("Route panel does not match the forecast edition")

    def values(row):
        if len(row) != len(years) or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in row):
            raise ValueError("Invalid route panel segment values")
        return row

    covered, uncovered = [], []
    rank_index = years.index(panel["rank_year"])
    for data in by_region.values():
        top, other = data["top"], data["other"]
        if len(top) > panel["limit"] or set(other) != set(ROUTE_GROUPS):
            raise ValueError("Invalid route panel groups")
        ranks = []
        for market in top:
            if not all(isinstance(market[key], str) and market[key] for key in ("a", "b", "source")):
                raise ValueError("Missing route name or source")
            series = values(market["segments"])
            ranks.append(series[rank_index])
            covered.append(series)
        if ranks != sorted(ranks, reverse=True) or any(rank <= 0 for rank in ranks):
            raise ValueError("Routes are not ranked by departure volume")
        for group in other.values():
            if type(group["pairs"]) is not int or group["pairs"] < 0:
                raise ValueError("Invalid covered pair count")
            series = values(group["segments"])
            if group["pairs"] == 0 and any(series):
                raise ValueError("Traffic on an empty route group")
            covered.append(series)
        uncovered.append(values(data["uncovered"]))

    for i, ((_, world), outside) in enumerate(zip(periods, remainder, strict=True)):
        if (not math.isclose(math.fsum(row[i] for row in covered), world - outside, abs_tol=0.01, rel_tol=1e-11)
                or not math.isclose(math.fsum(row[i] for row in uncovered), outside, abs_tol=0.01, rel_tol=1e-11)):
            raise ValueError("Route panel totals disagree with the published forecast")
    return panel


@lru_cache(maxsize=6)
def build_xlsx(demand: DemandSeries, route_payload: bytes, lang: str, source_url: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.workbook.properties import CalcProperties
    from openpyxl.worksheet.hyperlink import Hyperlink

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
    sheet["B4"] = t["carrier_basis"]
    sheet["B5"] = t["issued"]
    sheet["C5"] = issued
    sheet["C5"].number_format = "yyyy-mm-dd"
    sheet["B6"] = t["unit"]
    sheet["D6"] = t["scope"].format(regions=demand.subregions)
    sheet["B7"] = t["source"]
    sheet["B7"].hyperlink = source_url
    sheet["D7"] = t["route_scope"]
    sheet["D7"].hyperlink = Hyperlink(ref="D7", location=f"'{t['route_sheet']}'!B2")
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
    sheet["B7"].font = sheet["D7"].font = Font(name=font, size=10, color="157FB0", underline="single")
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
    _routes_sheet(book.create_sheet(t["route_sheet"]), t, demand, json.loads(route_payload), names, source_url)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _routes_sheet(sheet, t, demand, panel, names, source_url):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    years = panel["years"]
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "D11"
    for column, width in zip("ABCDEF", (2.83, 30, 8, 52, 12, 16), strict=True):
        sheet.column_dimensions[column].width = width
    end = 6 + len(years)
    for column in range(7, end + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 16

    sheet["B2"] = t["route_title"]
    sheet["B3"] = t["route_sheet"]
    sheet["B4"] = f'{t["issued"]} {demand.issued} · {t["route_cutoff"]} {panel["cutoff"]}'
    sheet["B5"] = t["route_rank"].format(limit=panel["limit"], year=panel["rank_year"])
    sheet["B6"] = t["route_basis"]
    sheet["B7"] = t["route_coverage"]
    sheet["B8"] = t["source"]
    sheet["B8"].hyperlink = source_url
    for column, value in enumerate((t["region"], t["rank"], t["market"], t["panel_source"], t["pairs"], *years), 2):
        sheet.cell(10, column, value)

    total_rows = []
    for region_id, region_name, _ in demand.rows[1:]:
        region = names.get(region_name, region_name)
        data = panel["regions"][region_id]
        top = data["top"]
        for rank, row in enumerate(top, 1):
            names_by_code = MLIT_LABELS if row["source"] == "MLIT" else {}
            route = " – ".join(names_by_code.get(row[key], row[key]) for key in ("a", "b"))
            sheet.append([None, region, rank, route, row["source"], 1, *row["segments"]])
            for column in (4, 5):
                sheet.cell(sheet.max_row, column).data_type = "s"
        rest = [data["other"][group] for group in ROUTE_GROUPS]
        for label, group in zip(t["other"], rest, strict=True):
            sheet.append([None, region, None, label, None, group["pairs"], *group["segments"]])
        sheet.append([None, region, None, t["uncovered"], None, None, *data["uncovered"]])
        breakdown = [row["segments"] for row in (*top, *rest)] + [data["uncovered"]]
        totals = [math.fsum(values) for values in zip(*breakdown, strict=True)]
        sheet.append([None, region, None, t["total_departures"], None, len(top) + sum(row["pairs"] for row in rest), *totals])
        total_rows.append(sheet.max_row)

    font = "Helvetica Neue"
    common = Font(name=font, size=10, color="232B32")
    bold = Font(name=font, size=10, bold=True, color="233B50")
    fill = PatternFill("solid", fgColor="F2F2F2")
    rule = Border(bottom=Side(style="thin", color="AEC6D6"))
    for row in sheet.iter_rows(min_row=2, min_col=2, max_col=end):
        for cell in row:
            cell.font = common
            cell.alignment = Alignment(vertical="center")
    for cell in sheet[2][1:end]:
        cell.border = rule
    sheet["B2"].font = Font(name=font, size=14, bold=True, color="233B50")
    sheet.row_dimensions[2].height = 22
    sheet["B8"].font = Font(name=font, size=10, color="157FB0", underline="single")
    for cell in sheet[10][1:end]:
        cell.font = bold
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in sheet.iter_rows(min_row=11, min_col=6, max_col=end):
        for cell in row:
            cell.number_format = "#,##0"
            cell.alignment = Alignment(horizontal="right", vertical="center")
    for row in total_rows:
        for cell in sheet[row][1:end]:
            cell.font = bold
            cell.fill = fill
    for cell in sheet["D"][10:]:
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.auto_filter.ref = f"B10:{get_column_letter(end)}{sheet.max_row}"
    sheet.print_title_rows = "1:10"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
