"""Arena evidence preparation without live requests or model calls."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from flightcostapp import arena_sources as sources


def pdf_fixture():
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for number in range(1, 21):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        text = f"BT /F1 10 Tf 30 740 Td (Background appendix {number}) Tj ET\n"
        if number == 12:
            text = (
                "BT /F1 10 Tf 30 740 Td (Consolidated statement of operations) Tj ET\n"
                "BT /F1 10 Tf 240 720 Td (2025) Tj ET\n"
                "BT /F1 10 Tf 330 720 Td (2024) Tj ET\n"
                "BT /F1 10 Tf 30 700 Td (Operating revenues) Tj ET\n"
                "BT /F1 10 Tf 240 700 Td (22,372) Tj ET\n"
                "BT /F1 10 Tf 330 700 Td (22,255) Tj ET\n"
            )
        stream.set_data(text.encode("ascii"))
        page[NameObject("/Contents")] = stream
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class SourcePreparationTests(unittest.TestCase):
    def test_round_robin_documents_and_extensionless_download(self):
        air = {"slug": "aero", "source_hints": [
            {"url": "https://www.aeroflot.ru/fy24.pdf?detail=9#page=71", "kind": "primary_lead"},
            {"url": "https://aeroflot.ru/workbook?format=xlsx", "kind": "primary_lead"},
            {"url": "https://aeroflot.ru/fy23.pdf", "kind": "document"},
        ]}
        year = "https://bo.nalog.gov.ru/download/bfo/pdf/5986825?detailId=52264173&period=2024"
        russian = {"slug": "s7", "source_hints": [{"url": year, "kind": "primary_lead"}]}
        canada = {"slug": "ca", "source_hints": [{"url": "https://publisher.aircanada.com/attachment/19", "kind": "document"}]}
        assignment = {"organizations": [air, russian, canada], "known": {
            "aero": [{"source_url": "https://www.aeroflot.ru/fy24.pdf?detail=9#page=92"}],
        }}
        manifest = sources._candidates(assignment)
        self.assertEqual([row["organizations"][0] for row in manifest], ["aero", "s7", "ca", "aero", "aero"])
        self.assertEqual(manifest[1]["url"], year)
        self.assertEqual(manifest[0]["hosts"], ["aeroflot.ru"])

    def test_named_pdf_and_xlsx_hints_precede_known_documents(self):
        pdf = "https://documents.airline.org/attachment/19"
        workbook = "https://documents.airline.org/attachment/27"
        accepted = "https://www.airline.org/results-2025.pdf"
        target = {"slug": "carrier", "source_hints": [
            {"url": pdf, "kind": "pdf"},
            {"url": workbook, "kind": "xlsx"},
        ]}
        known = {"carrier": [{"source_url": accepted}, {"source_url": "https://www.airline.org/results-2024.pdf"}]}
        candidates = sources._candidates({"organizations": [target], "known": known})
        self.assertEqual([item["url"] for item in candidates], [pdf, workbook, accepted])

    def test_pdf_signature_retains_middle_report_page_and_columns(self):
        body = pdf_fixture()
        url = "https://airport.example.com/attachment/dom255"
        with patch.object(sources, "_fetch", return_value=(url, body)):
            evidence = sources._document({"url": url, "hosts": ["airport.example.com"]})
        self.assertEqual(evidence["status"], "ready")
        self.assertEqual(evidence["format"], "pdf")
        self.assertEqual(evidence["sha256"], hashlib.sha256(body).hexdigest())
        table = evidence["text"].split("=== PDF стр. 12 ===", 1)[1].split("===", 1)[0]
        self.assertRegex(table, r"2025\s+2024")
        self.assertRegex(table, r"Operating revenues\s+22,372\s+22,255")

    def test_selected_pdf_pages_keep_original_numbers_and_cover(self):
        body = pdf_fixture()
        url = "https://publisher.aircanada.com/annual-report.pdf"
        target = {"slug": "canada", "source_hints": [{"url": url, "kind": "document", "pages": [12]}]}
        options, = sources._candidates({"organizations": [target], "known": {}})
        with patch.object(sources, "_fetch", return_value=(url, body)):
            evidence = sources._document(options)
        self.assertIn("=== PDF стр. 1 ===", evidence["text"])
        self.assertIn("=== PDF стр. 12 ===", evidence["text"])
        self.assertNotIn("=== PDF стр. 2 ===", evidence["text"])
        self.assertIn("22,372", evidence["text"])

    def test_worker_clamps_blas_and_drops_model_credentials(self):
        with (patch.dict(os.environ, {"OPENBLAS_NUM_THREADS": "64", "OPENAI_API_KEY": "test-key"}),
              patch.object(sources.subprocess, "Popen") as start):
            process = start.return_value.__enter__.return_value
            process.communicate.return_value = ('{"status":"ready"}', "")
            process.returncode = 0
            self.assertEqual(sources._run_document({}, time.monotonic() + 10), {"status": "ready"})
        env = start.call_args.kwargs["env"]
        self.assertEqual(env["OPENBLAS_NUM_THREADS"], "1")
        self.assertEqual(env["OMP_NUM_THREADS"], "1")
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_layout_empty_pdf_preserves_form_object_rows_and_empty_columns(self):
        class FormPage:
            class mediabox:
                width, height = 600, 800

            def extract_text(self, visitor_text):
                cells = ((30, 600, "Показатель"), (350, 600, "2024"), (470, 600, "2025"),
                         (30, 570, "Выручка"), (350, 570, "332"), (470, 570, "431"),
                         (30, 540, "Операционные расходы"), (470, 540, "321"))
                unit = (1, 0, 0, 1, 0, 0)
                for x, y, value in cells:
                    visitor_text(value, unit, (*unit[:4], x, y), {}, 10)
                    visitor_text(value, unit, unit, {}, 10)  # Duplicate Form XObject callback at origin.
                return "\n".join(value for _, _, value in cells)

        extracted = sources._positioned_pdf_text(FormPage())
        header, revenue, expense = extracted.splitlines()
        self.assertRegex(revenue, r"Выручка\s+332\s+431$")
        self.assertEqual(header.index("2025"), revenue.index("431"))
        self.assertEqual(header.index("2025"), expense.index("321"))

    def test_xlsx_with_generic_attachment_preserves_cached_values_coordinates_and_dates(self):
        workbook = Workbook()
        workbook.active.title = "Contents"
        workbook.active["B2"] = "Дата обновления"
        workbook.active["Q2"] = "2026-08-31"
        profit = workbook.create_sheet("Profit and Loss, OCI")
        profit["Q7"], profit["R7"], profit["S7"] = 2023, 2024, 2025
        profit["C10"] = "Выручка"
        profit["Q10"], profit["R10"], profit["S10"] = 612194, 856785, 902261
        profit["T10"] = "=SUM(Q10:S10)"
        output = io.BytesIO()
        workbook.save(output)
        url = "https://ir.aeroflot.ru/publication?id=6&format=xlsx"
        with patch.object(sources, "_fetch", return_value=(url, output.getvalue())):
            parsed = sources._document({"url": url, "hosts": ["ir.aeroflot.ru"]})
        self.assertEqual(parsed["format"], "xlsx")
        self.assertIn("Q2=2026-08-31", parsed["text"])
        self.assertIn("=== лист Profit and Loss, OCI ===", parsed["text"])
        self.assertIn("Q7=2023\tR7=2024\tS7=2025", parsed["text"])
        self.assertIn("Q10=612194\tR10=856785\tS10=902261", parsed["text"])
        self.assertNotIn("SUM(", parsed["text"])

    def test_manifest_writes_only_ready_text_and_never_raw_documents(self):
        candidates = [{"url": f"https://site.example.com/{i}.pdf", "hosts": ["site.example.com"], "organizations": ["co"]}
                      for i in range(3)]
        with TemporaryDirectory() as work, patch.object(sources, "_candidates", return_value=candidates):
            def read_document(options, _deadline):
                index = int(re.search(r"/(\d)\.pdf$", options["url"])[1])
                return [{"status": "ready", "text": "Page 15\nRevenue 100", "format": "pdf"},
                        {"status": "timeout"}, {"status": "unsupported"}][index]

            directory = Path(work)
            with patch.object(sources, "_run_document", side_effect=read_document):
                output = sources.prepare_sources({}, directory)
            self.assertEqual(output, json.loads((directory / "prepared.json").read_text()))
            self.assertEqual(sorted(p.name for p in directory.iterdir()), ["prepared.json", "source-1.txt"])
            self.assertEqual([row["status"] for row in output], ["ready", "timeout", "unsupported"])
            self.assertNotIn("text", output[0])


if __name__ == "__main__":
    unittest.main()
