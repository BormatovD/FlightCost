"""Build an Excel workbook from the tables displayed in FlightCost Arena."""

from datetime import date
from io import BytesIO
from math import ceil, isfinite
import re
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SECTIONS = {"airlines", "manufacturers", "lessors", "mro", "aircraft"}
MAX_SHEETS = 12
MAX_COLUMNS = 72
MAX_ROWS = 15_000
MAX_CELLS = 120_000
MAX_HEADER_LENGTH = 200
MAX_CELL_LENGTH = 32_767
INVALID_XML = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]")
INVALID_SHEET = re.compile(r"[\x00-\x1F\[\]:*?/\\]")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
HEADER_FILL = PatternFill("solid", fgColor="1E1E1E")
HEADER_FONT = Font(bold=True, color="FFFFFF")
SOURCE_FONT = Font(color="157FB0", underline="single")
WRAP = Alignment(vertical="top", wrap_text=True)


class InvalidExport(ValueError):
    """The request cannot be represented as an Arena workbook."""


def _column_indexes(sheet, key, width):
    indexes = sheet.get(key, [])
    if not isinstance(indexes, list) or len(indexes) > width or any(
        type(index) is not int or not 0 <= index < width for index in indexes
    ):
        raise InvalidExport(f"Invalid {key}")
    return set(indexes)


def _valid_text(value, max_length):
    return isinstance(value, str) and len(value) <= max_length and not INVALID_XML.search(value)


def _date(value):
    if value is None or value == "":
        return None
    if isinstance(value, str) and ISO_DATE.fullmatch(value):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            pass
        else:
            if parsed.year >= 1900:
                return parsed
    raise InvalidExport("Dates must be YYYY-MM-DD or blank")


def _is_web_link(value):
    if "\\" in value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return False
    try:
        url = urlsplit(value)
        return bool(url.scheme in {"http", "https"} and url.hostname and url.username is None
                    and (url.port is None or 0 < url.port <= 65535))
    except ValueError:
        return False


def _write_value(cell, value, is_url):
    if isinstance(value, str):
        if not _valid_text(value, MAX_CELL_LENGTH):
            raise InvalidExport("Invalid cell text")
        cell.value = value
        # openpyxl otherwise interprets leading "=" and Excel error strings.
        cell.data_type = "s"
        if is_url and _is_web_link(value):
            cell.hyperlink = value
            cell.font = SOURCE_FONT
        cell.alignment = WRAP
        return max(map(len, value.splitlines()), default=0)
    if isinstance(value, date):
        cell.value = value
        cell.number_format = "yyyy-mm-dd"
        return 10
    if isinstance(value, bool):
        cell.value = value
        return 5
    if type(value) in {int, float}:
        if abs(value) > 9.99999999999999e307 or not isfinite(value):
            raise InvalidExport("Number outside the Excel range")
        cell.value = value
        magnitude = abs(value)
        if magnitude >= 1e15 or 0 < magnitude < 1e-6:
            cell.number_format = "0.0000E+00"
            return 15
        if value == int(value):
            cell.number_format = "#,##0"
            return len(f"{int(value):,}")
        if magnitude >= 1000:
            cell.number_format = "#,##0.0"
            return len(f"{value:,.1f}")
        cell.number_format = "#,##0.0#####"
        return len(f"{value:,.6f}".rstrip("0"))
    raise InvalidExport("Cells must contain text, numbers, booleans or blanks")


def build_xlsx(payload: object) -> tuple[str, bytes]:
    """Return a fixed attachment name and the workbook bytes."""
    section = payload.get("section") if isinstance(payload, dict) else None
    if not isinstance(section, str) or section not in SECTIONS:
        raise InvalidExport("Unknown Arena section")
    tables = payload.get("sheets")
    if not isinstance(tables, list) or not 1 <= len(tables) <= MAX_SHEETS:
        raise InvalidExport("Invalid number of sheets")

    book = Workbook()
    book.remove(book.active)
    names = {"history"}  # Worksheet name reserved by Excel.
    cell_count = 0
    for table in tables:
        if not isinstance(table, dict):
            raise InvalidExport("Invalid sheet")
        name, headers, rows = (table.get(key) for key in ("name", "headers", "rows"))
        if (not _valid_text(name, 31) or not name.strip() or INVALID_SHEET.search(name) or
                name.startswith("'") or name.endswith("'") or name.casefold() in names):
            raise InvalidExport("Invalid or duplicate sheet name")
        if not isinstance(headers, list) or not 1 <= len(headers) <= MAX_COLUMNS or any(
            not _valid_text(header, MAX_HEADER_LENGTH) or not header.strip() for header in headers
        ):
            raise InvalidExport("Invalid headers")
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise InvalidExport("Invalid number of rows")

        width = len(headers)
        cell_count += width * (1 + len(rows))
        if cell_count > MAX_CELLS:
            raise InvalidExport("Workbook has too many cells")
        dates = _column_indexes(table, "date_columns", width)
        urls = _column_indexes(table, "url_columns", width)
        if dates & urls:
            raise InvalidExport("A column cannot contain both dates and links")

        names.add(name.casefold())
        sheet = book.create_sheet(name)
        sheet.sheet_view.showGridLines = False
        widths = []
        for column, header in enumerate(headers, 1):
            cell = sheet.cell(1, column, header)
            cell.data_type = "s"
            cell.fill, cell.font, cell.alignment = HEADER_FILL, HEADER_FONT, WRAP
            widths.append(max(map(len, header.splitlines()), default=0) + 2)

        for row_number, values in enumerate(rows, 2):
            if not isinstance(values, list) or len(values) != width:
                raise InvalidExport("Rows must match the headers")
            for index, value in enumerate(values):
                if index in dates:
                    value = _date(value)
                if value is None:
                    continue
                length = _write_value(sheet.cell(row_number, index + 1), value, index in urls)
                widths[index] = max(widths[index], length)

        header_lines = 1
        for column, (length, header) in enumerate(zip(widths, headers), 1):
            column_width = min(60, max(13, length + 4))
            sheet.column_dimensions[get_column_letter(column)].width = column_width
            lines = sum(max(1, ceil(len(line) / (column_width - 5))) for line in header.split("\n"))
            header_lines = max(header_lines, lines)
        sheet.row_dimensions[1].height = min(180, 15 * header_lines + 6)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(width)}{len(rows) + 1}"

    content = BytesIO()
    book.save(content)
    return f"flightcost-arena-{section}.xlsx", content.getvalue()
