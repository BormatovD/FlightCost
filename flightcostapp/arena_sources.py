"""Prepare bounded, citable PDF and Excel excerpts for the Arena worker."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import io
from itertools import chain, islice
import json
from math import isfinite
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

from .arena_collection_contract import _public_link
from .tariff_sources import MAX_BYTES, _fetch, canonical_url, official_host


PREPARATION_SECONDS = 110
DOCUMENT_SECONDS = 42
MAX_DOCUMENTS = 12
MAX_PER_ORGANIZATION = 3
MAX_EXCERPT = 34_000
MAX_SECTION = 4_800
MAX_PAGES = 420
_ROOT = Path(__file__).resolve().parents[1]
_DOCUMENT_ROUTE = re.compile(r"\.(?:pdf|xlsx|ashx)$|/(?:download|pdf|documents)/", re.I)
_DOCUMENT_QUERY = re.compile(r"(?:^|&)(?:format|type|ext)=(?:pdf|xlsx)(?:&|$)", re.I)
_NUMBER = re.compile(r"(?<!\w)[-−]?\d[\d,.]*(?!\w)")
_CELL_ADDRESS = re.compile(r"\b[A-Z]{1,3}\d+=")
_PRIMARY_TABLE = re.compile(r"profit and loss|rask.cask|\boperating\b.*\babs\b|consolidated (?:statement of (?:operations|income|profit)|income statement)|метрики деятельности|отч[её]т о финансовых результатах", re.I)
_TOPICS = tuple(re.compile(pattern, re.I) for pattern in (
    r"full.year|financial year|for the year ended|reporting period|FY\s*20\d\d|годов|отч[её]тн\w+ период|12 месяцев|дат[аы] (?:обновления|публикации)",
    r"(?:consolidated|combined) (?:income|profit|financial statements?)|statement[s]? (?:of operations|of profit|of income|of comprehensive income)|income statement|profit and loss|финансовых результат|прибыл[иь] (?:и|от|за)|net income|net profit|净利润|营业利润|損益計算書",
    r"operating (?:income|result|revenues?|profits?|margins?)|total revenues?|revenue|ebitda|earnings|выручк|операционн\w+ прибыл|营业收入|売上高",
    r"operating (?:costs?|expenses?)|fuel (?:costs?|expenses?)|depreciation|amorti[sz]ation|maintenance costs?|cask|расход[ыаов]*|амортизац|营业成本|営業費用",
    r"available seat|revenue passenger|passengers? carried|passenger load|\b(?:ASK|ASM|RPK|RPM|RASK)\b|пассажирооборот|занятость кресел|пассажиров перевезено|客座率|旅客数",
    r"deliveries|aircraft (?:delivered|on order|in service)|backlog|production rate|firm orders?|поставк|портфель заказ|交付|受注",
    r"lease (?:assets|revenue)|leasing revenue|owned (?:and managed )?(?:fleet|aircraft)|managed (?:fleet|aircraft)|fleet (?:size|age|owned)|флот|возраст.{0,15}флот",
    r"mro|maintenance(?:, repair)? and overhaul|shop visits|base maintenance|line maintenance|капремонт|техобслуживан",
))


def _candidates(assignment):
    """Round-robin across companies before taking a second or third source."""
    groups = []
    for organization in assignment["organizations"]:
        slug = organization["slug"]
        hints = [(row["url"], row["kind"], row.get("pages", [])) for row in organization.get("source_hints", ())]
        known = [(row["source_url"], "known", []) for row in assignment["known"].get(slug, ())]
        links = [(url, kind, pages) for url, kind, pages in hints + known if _public_link(url)]
        hosts = sorted({official_host(url) for url, _, _ in links})
        direct, possible = {}, {}
        for url, kind, pages in links:
            key = canonical_url(url)
            parts = urlsplit(key)
            document = {"url": url, "pages": pages}
            if kind in {"pdf", "xlsx"} or _DOCUMENT_ROUTE.search(parts.path) or _DOCUMENT_QUERY.search(parts.query):
                direct.setdefault(key, document)
            elif kind in {"document", "known"} and not parts.path.lower().endswith((".htm", ".html")):
                # Some publisher document IDs have no filename extension.
                possible.setdefault(key, document)
        groups.append((slug, hosts, list({**direct, **possible}.items())[:MAX_PER_ORGANIZATION]))

    chosen = {}
    for position in range(MAX_PER_ORGANIZATION):
        for slug, hosts, docs in groups:
            if position >= len(docs):
                continue
            key, document = docs[position]
            if key in chosen:
                chosen[key]["organizations"].append(slug)
            elif len(chosen) < MAX_DOCUMENTS:
                chosen[key] = {**document, "organizations": [slug], "hosts": hosts}
    return list(chosen.values())


def _line_scores(line):
    numeric = sum(1 for _ in _NUMBER.finditer(_CELL_ADDRESS.sub("", line)))
    return tuple((1 + min(numeric, 6)) if topic.search(line) else 0 for topic in _TOPICS)


def _section_excerpt(lines, scores, limit):
    if sum(len(line) + 1 for line in lines) <= limit:
        return "\n".join(lines)
    selected = set()
    chars = 0

    def take(indices):
        nonlocal chars
        for index in indices:
            length = len(lines[index]) + len("[Пропущенные строки]\n") + 1
            if index not in selected and chars + length <= limit:
                chars += length
                selected.add(index)

    # Keep headings and smaller windows around numeric evidence. The first
    # rows and latest dated column headers stay attached to their own section.
    take(range(min(9, len(lines))))
    for anchor in sorted(range(len(lines)), key=lambda index: (sum(scores[index]), -index), reverse=True):
        if chars >= limit - 150 or not any(scores[anchor]):
            break
        take(range(max(0, anchor - 3), min(len(lines), anchor + 5)))
    output = []
    previous = -1
    for index in sorted(selected):
        if index != previous + 1:
            output.append("[Пропущенные строки]")
        output.append(lines[index])
        previous = index
    return "\n".join(output)


def _extract_sections(sections, pinned):
    scored = []
    for label, lines in sections:
        while lines and not lines[-1].strip():
            lines.pop()
        if not any(line.strip() for line in lines):
            continue
        scores = [_line_scores(line) for line in lines]
        topics = tuple(sum(column) for column in zip(*scores))
        scored.append((label, lines, scores, topics))

    if not scored:
        return ""
    first = scored[0][0]
    order = [row for row in scored if row[0] == first or row[0] in pinned]
    primary = [row for row in scored if row[0] != first and
               (_PRIMARY_TABLE.search(row[0]) or any(_PRIMARY_TABLE.search(line) for line in row[1][:10]))]
    order.extend(sorted(primary, key=lambda row: sum(row[3]), reverse=True)[:3])
    for topic in range(len(_TOPICS)):
        rank = sorted(scored, key=lambda row: row[3][topic], reverse=True)
        order.extend(row for row in rank[:2] if row[3][topic] > 0)
    order.extend(sorted(scored, key=lambda row: sum(row[3]), reverse=True))

    result = {}
    remaining = MAX_EXCERPT
    for label, lines, scores, _ in order:
        if label in result:
            continue
        if remaining < 1_000:
            break
        header = f"=== {label} ===\n"
        excerpt = _section_excerpt(lines, scores, min(remaining - len(header) - 6, MAX_SECTION))
        if not excerpt:
            continue
        result[label] = header + excerpt
        remaining -= len(result[label]) + 2
    return "\n\n".join(result[label] for label, *_ in scored if label in result)


def _positioned_pdf_text(page):
    """Use text positions for PDFs whose tables live inside form objects."""
    cells = set()
    width = float(page.mediabox.width)
    height = float(page.mediabox.height)

    def collect(text, cm, tm, _font, _size):
        # Compose the text and content matrices to get page coordinates.
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        value = " ".join(text.split())
        if (value and isfinite(x) and isfinite(y) and 0 <= x <= width and 0 < y <= height):
            # Some Form XObjects report the same text twice at the same
            # position. Discard these duplicates and callbacks at the origin.
            cells.add((round(y, 2), round(x, 2), value))

    plain = page.extract_text(visitor_text=collect) or ""
    if not cells or sum(len(value) for _, _, value in cells) < len(" ".join(plain.split())) * 0.65:
        return plain

    rows = []
    for y, x, value in sorted(cells, key=lambda cell: (-cell[0], cell[1], cell[2])):
        if not rows or rows[-1][0] - y > 3:
            rows.append((y, []))
        rows[-1][1].append((x, value))
    output = []
    for _, row in rows:
        line = ""
        for x, value in sorted(row):
            line += " " * max(2, round(x / width * 152) - len(line)) + value
        output.append(line)
    return "\n".join(output)


def _pdf_sections(blob, pages=()):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(blob))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF requires a password")
    count = min(len(reader.pages), MAX_PAGES)
    if pages and all(1 <= page <= count for page in pages):
        numbers = sorted({1, *pages})
    else:
        numbers = range(1, count + 1)
    for number in numbers:
        page = reader.pages[number - 1]
        body = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or ""
        if not body.strip():
            body = _positioned_pdf_text(page)
        yield f"PDF стр. {number}", body.splitlines()


def _workbook_sections(blob):
    from openpyxl import load_workbook

    with ZipFile(io.BytesIO(blob)) as archive:
        files = archive.infolist()
        if "xl/workbook.xml" not in archive.namelist():
            raise ValueError("not an XLSX workbook")
        if len(files) > 2500 or sum(item.file_size for item in files) > 160 * 1024 * 1024:
            raise ValueError("expanded XLSX exceeds document limits")
    workbook = load_workbook(io.BytesIO(blob), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in workbook.worksheets[:60]:
            rows = sheet.iter_rows(max_row=min(sheet.max_row or 3000, 3000),
                                   max_col=min(sheet.max_column or 128, 128))
            header = list(islice(rows, 20))
            columns = _dated_columns(header)
            lines = []
            for index, row in enumerate(chain(header, rows), 1):
                # Values are saved worksheet results. Missing formula caches
                # remain empty. Cell addresses keep unambiguous date columns.
                parts = [f"{cell.coordinate}={cell.value.isoformat() if isinstance(cell.value, date) else ' '.join(str(cell.value).split())}"
                         for column, cell in enumerate(row)
                         if (columns is None or column in columns) and cell.value is not None and cell.data_type != "e"]
                if parts:
                    lines.append(f"строка {index}\t" + "\t".join(parts))
            yield f"лист {sheet.title}", lines
    finally:
        workbook.close()


def _dated_columns(header):
    """Keep the recent calendar columns in a wide historical workbook."""
    candidates = []
    for row in header:
        years = {}
        for column, cell in enumerate(row):
            value = cell.value
            if isinstance(value, date):
                years[column] = value.year
            elif re.fullmatch(r"(?:19|20)\d{2}", str(value)):
                years[column] = int(value)
        candidates.append(years)
    strongest = max(candidates, key=lambda row: len(set(row.values())), default={})
    years = sorted(set(strongest.values()))
    # Leave ordinary narrow sheets untouched. Wide investor data books can
    # contain decades of weekly or quarterly columns beside the annual series.
    if len(years) < 5 or max(map(len, header), default=0) < 24:
        return None
    return set(range(4)) | {column for column, year in strongest.items() if year in years[-4:]}


def _document(options):
    url = options["url"]
    final_url, blob = _fetch(url, set(options["hosts"]))
    if not _public_link(final_url) or not blob or len(blob) > MAX_BYTES:
        raise ValueError("invalid or oversized document")
    if blob.startswith(b"%PDF-"):
        kind = "pdf"
        page = re.search(r"(?:^|&)page=(\d{1,4})(?:&|$)", urlsplit(url).fragment)
        pinned = {f"PDF стр. {int(page[1])}"} if page else set()
        pages = options.get("pages", [])
        pinned.update(f"PDF стр. {number}" for number in pages)
        text = _extract_sections(_pdf_sections(blob, pages), pinned)
    elif blob.startswith(b"PK\x03\x04"):
        kind = "xlsx"
        text = _extract_sections(_workbook_sections(blob), set())
    else:
        return {"status": "unsupported"}
    return {"status": "ready" if text else "no_text", "text": text, "format": kind,
            "final_url": final_url, "sha256": hashlib.sha256(blob).hexdigest()}


def _run_document(options, deadline):
    timeout = min(DOCUMENT_SECONDS, deadline - time.monotonic())
    if timeout <= 0:
        return {"status": "timeout"}
    # The fetch and both document parsers always run outside the process that
    # has the model key. The deadline covers DNS, transport and extraction.
    # openpyxl imports NumPy when available. Bound the BLAS pools so thread
    # stacks cannot exhaust the document worker's virtual address space.
    env = {"PATH": os.defpath, "LANG": "C.UTF-8", "TZ": "UTC",
           "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
    try:
        with subprocess.Popen([sys.executable, "-B", "-m", "flightcostapp.arena_sources"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=_ROOT, env=env, text=True, start_new_session=True) as process:
            try:
                output, _ = process.communicate(json.dumps(options), timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                return {"status": "timeout"}
            if process.returncode == 0:
                return json.loads(output)
    except (OSError, ValueError):
        pass
    return {"status": "unavailable"}


def prepare_sources(assignment, directory):
    """Write excerpts and a per-source manifest. Nothing is sent to a model."""
    candidates = _candidates(assignment)
    deadline = time.monotonic() + PREPARATION_SECONDS
    with ThreadPoolExecutor(max_workers=3) as pool:
        work = [pool.submit(_run_document, options, deadline) for options in candidates]
        prepared = []
        for index, (options, future) in enumerate(zip(candidates, work), 1):
            result = future.result()
            text = result.pop("text", "")
            if result.get("status") == "ready":
                name = f"source-{index}.txt"
                (directory / name).write_text(text, encoding="utf-8")
                result["file"] = name
            prepared.append({"url": options["url"], "organizations": options["organizations"], **result})
    (directory / "prepared.json").write_text(json.dumps(prepared, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return prepared


def _main():
    import resource

    for limit, value in ((resource.RLIMIT_AS, 384 * 1024 * 1024), (resource.RLIMIT_CPU, 36)):
        try:
            resource.setrlimit(limit, (value, value))
        except (OSError, ValueError):
            pass
    try:
        result = _document(json.load(sys.stdin))
    except Exception:
        # Source errors remain a machine-readable gap. Do not copy exception
        # details from untrusted files or transport into the model workspace.
        result = {"status": "unavailable"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    _main()
