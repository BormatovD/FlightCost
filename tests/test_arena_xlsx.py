"""Arena workbook downloads through the HTTP handler."""

from contextlib import closing
from datetime import datetime
from gzip import compress
import http.client
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from openpyxl import load_workbook

from flightcostapp.arena_xlsx import CONTENT_TYPE
from flightcostapp.probe import probe_url
from flightcostapp.serve import ARENA_XLSX_MAX_DECODED_BYTES, Context, _Handler
from flightcostapp.store import Store


def export_payload():
    return {
        "section": "aircraft",
        "sheets": [{
            "name": "Показатели",
            "headers": ["Тип", "Стоимость, EUR", "Дата", "Источник", "Заметка", "Проверено"],
            "rows": [
                ["A320", 7123.456, "2024-02-29", "https://example.test/report", "=1+2", True],
                ["B738", 0, None, "file:///tmp/report", "#REF!", False],
                ["E190", None, "", "https://[bad", "https://example.test/notes", None],
            ],
            "date_columns": [2],
            "url_columns": [3],
        }, {
            "name": "Quellen",
            "headers": ["Quelle"],
            "rows": [],
        }],
    }


class ArenaXlsxHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "flightcost.db", shared=True)
        cls.addClassCleanup(store.db.close)
        cls.context = Context(store, {"sources": {}}, public=True)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.ctx = cls.context
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def post(self, payload, *, ip="192.0.2.1", **headers):
        request = {"Content-Type": "application/json", "X-Forwarded-For": ip, **headers}
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        with closing(http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as conn:
            conn.request("POST", probe_url("/api/arena.xlsx"), body=body, headers=request)
            response = conn.getresponse()
            return response.status, response.headers, response.read()

    def test_attachment_preserves_workbook_data_and_links(self):
        status, headers, body = self.post(export_payload())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], CONTENT_TYPE)
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="flightcost-arena-aircraft.xlsx"')
        self.assertEqual(headers["Cache-Control"], "no-store")
        workbook = load_workbook(BytesIO(body))
        self.assertEqual(workbook.sheetnames, ["Показатели", "Quellen"])
        sheet = workbook["Показатели"]
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(sheet.auto_filter.ref, "A1:F4")
        self.assertEqual(sheet["B2"].value, 7123.456)
        self.assertEqual(sheet["B3"].value, 0)
        self.assertIsNone(sheet["B4"].value)
        self.assertEqual(sheet["C2"].value, datetime(2024, 2, 29))
        self.assertEqual(sheet["C2"].number_format, "yyyy-mm-dd")
        self.assertIsNone(sheet["C4"].value)
        self.assertEqual(sheet["D2"].hyperlink.target, "https://example.test/report")
        self.assertIsNone(sheet["D3"].hyperlink)
        self.assertIsNone(sheet["D4"].hyperlink)
        self.assertEqual((sheet["E2"].value, sheet["E2"].data_type), ("=1+2", "s"))
        self.assertEqual((sheet["E3"].value, sheet["E3"].data_type), ("#REF!", "s"))
        self.assertIsNone(sheet["E4"].hyperlink)
        self.assertIs(sheet["F2"].value, True)
        self.assertIs(sheet["F3"].value, False)

    def test_rejects_malformed_requests(self):
        cases = [
            {"section": ["aircraft"], "sheets": []},
            {**export_payload(), "sheets": [{"name": "Invalid[]", "headers": ["Date"], "rows": []}]},
            {**export_payload(), "sheets": [{"name": "Metrics", "headers": ["Date"], "rows": [[1, 2]]}]},
            {**export_payload(), "sheets": [{"name": "Metrics", "headers": ["Date"], "rows": [["2023-02-29"]],
                                           "date_columns": [0]}]},
            b'{"sheets":',
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                status, _, body = self.post(payload, ip="192.0.2.2")
                self.assertEqual(status, 400, body)
                self.assertNotIn("trace", json.loads(body))
        self.assertEqual(self.post(b"", ip="192.0.2.3", **{"Content-Length": "1000001"})[0], 413)
        self.assertEqual(self.post(b"", ip="192.0.2.3", **{"Content-Length": "-1"})[0], 400)
        self.assertEqual(self.post(b"{}", ip="192.0.2.3", **{"Content-Type": "text/plain"})[0], 415)

    def test_public_export_is_rate_limited(self):
        for _ in range(self.context.HEAVY_PER_MIN):
            self.assertEqual(self.post(export_payload(), ip="192.0.2.4")[0], 200)
        self.assertEqual(self.post(export_payload(), ip="192.0.2.4")[0], 429)

    def test_compressed_exports_are_bounded_and_validated(self):
        body = json.dumps(export_payload()).encode()
        compressed = compress(body)
        gzip_header = {"Content-Encoding": "gzip"}
        valid_large = compress(b" " * (ARENA_XLSX_MAX_DECODED_BYTES - len(body)) + body)
        status, _, workbook = self.post(valid_large, ip="192.0.2.5", **gzip_header)
        self.assertEqual(status, 200)
        self.assertEqual(load_workbook(BytesIO(workbook), read_only=True).sheetnames, ["Показатели", "Quellen"])

        invalid = [compressed[:-1], compressed + b"trailing", compressed + compress(body), b"bad gzip"]
        for request in invalid:
            with self.subTest(request_size=len(request)):
                self.assertEqual(self.post(request, ip="192.0.2.5", **gzip_header)[0], 400)
        too_large = compress(b" " * (ARENA_XLSX_MAX_DECODED_BYTES - len(body) + 1) + body)
        self.assertEqual(self.post(too_large, ip="192.0.2.5", **gzip_header)[0], 413)
        self.assertEqual(self.post(body, ip="192.0.2.6", **{"Content-Encoding": "br"})[0], 415)
