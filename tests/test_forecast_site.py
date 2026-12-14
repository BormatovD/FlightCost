"""Integration boundaries between an offline release, the site and private editorial files."""
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import unittest
from io import BytesIO
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

from openpyxl import load_workbook

from flightcostapp import forecast_provenance, forecast_release, forecast_site, seo, serve
from flightcostapp.probe import probe_url


class ForecastSite(unittest.TestCase):
    def test_search_uses_only_the_verified_public_default_forecast(self):
        class Metadata(HTMLParser):
            def __init__(self, page):
                super().__init__()
                self.tags = []
                self.feed(page.decode())

            def handle_starttag(self, tag, attrs):
                self.tags.append((tag, dict(attrs)))

        def request(root, path, *, public=True, validator="", method="GET"):
            handler = object.__new__(serve._Handler)
            handler.path = probe_url(path)
            handler.command = method
            handler.headers = {"Host": "localhost", "If-None-Match": validator}
            handler.server = SimpleNamespace(ctx=SimpleNamespace(public=public, seo_types=lambda: []),
                                             server_address=("127.0.0.1", 1234))
            handler.client_address = ("127.0.0.1", 1235)
            handler.wfile = BytesIO()
            handler.send_response = lambda code: setattr(handler, "status", code)
            headers = {}
            handler.send_header = lambda name, value: headers.update({name: value})
            handler.end_headers = lambda: None
            token = forecast_site.local_review.set(False)
            try:
                with patch.object(serve, "FORECAST_OUTPUTS", root), patch.object(forecast_site, "OUTPUTS", root), \
                     patch.dict(os.environ, {"FCA_FORECAST_OUTPUTS": str(root)}):
                    self.assertTrue(handler._seo(urlsplit(handler.path)))
            finally:
                forecast_site.local_review.reset(token)
            return handler.status, headers, handler.wfile.getvalue()

        def write_edition(root, forecast_2030=4_250_000_000, issued="2027-06-15", route_core=None):
            base = (b'<html lang="ru"><head><title>Old title</title><style></style>'
                    b'<meta name="description" content="Stale description">'
                    b'<meta name="robots" content="noindex,nofollow">'
                    b'<link rel="canonical" href="https://stale.invalid/"></head>'
                    b'<body><header class="brief-head"><h1>Old heading</h1>'
                    b'<p class="lead">Report lead.</p></header>'
                    b'<section id="regional-map"></section><script id="core"></script>')
            world = {"2027": 4_000_000_000, "2030": forecast_2030, "2040": 6_125_000_000}
            regions = {"world": {"ru": "Мир", "forecast": world}}
            for code, name, share in (("N1", "Восточная Европа", 0.1),
                                      ("N2", "Западная Европа", 0.3), ("N3", "Южная Азия", 0.6)):
                regions[code] = {"ru": name, "forecast": {year: total * share for year, total in world.items()}}
            years = [2030, 2040]
            core = {"jointForecast": {"issued_on": issued, "horizons": {
                        str(year): {"uncovered": world[str(year)] * 0.5} for year in years}},
                    "series": {"version": issued, "unit": "пассажирских сегментов", "years": [2030, 2040],
                               "issue_year": 2027, "regions": regions}}
            gz = gzip.compress(json.dumps(core).encode())
            core_hash = hashlib.sha256(gz).hexdigest()
            chunk = f"forecast-web/{core_hash}.json.gz"
            index = (base + f'<script>const forecastAssets = {{"core":"/outputs/{chunk}"}};'.encode()
                     + forecast_site._REPORT_API + b"</script>")
            reports = {forecast_site.INDEX: base, forecast_site.NETWORK: base}
            panel = {"schema": 2, "core_sha256": route_core or core_hash, "issued_on": issued,
                     "cutoff": "2027-06-01", "years": years, "rank_year": 2030, "limit": 15,
                     "fare_currency": "USD", "regions": {}}
            for region, share in (("N1", 0.2), ("N2", 0.35), ("N3", 0.45)):
                def values(fraction):
                    return [world[str(year)] * share * fraction for year in years]

                panel["regions"][region] = {
                    "top": [{"a": "Airport A", "b": "City B", "source": "Source", "segments": values(0.1),
                             "codes": [["AAA", "iata"], ["BBB", "city"]],
                             "fare": {"usd": 97.35, "method": "global_scenario", "source": "IATA",
                                      "period": "2025-01/2025-12", "url": "https://example.test/tariff", "scope": "city"}}],
                    "other": {group: {"pairs": 1, "segments": values(fraction)} for group, fraction in (
                        ("domestic", 0.15), ("within_region", 0.05), ("between_regions", 0.2))},
                    "uncovered": values(0.5),
                }
            data = gzip.compress(json.dumps(panel).encode())
            route_asset = f"forecast-web/{hashlib.sha256(data).hexdigest()}.json.gz"
            pages = {forecast_site.WEB_INDEX: index, forecast_site.WEB_NETWORK: base, chunk: gz, route_asset: data}
            def sums(values):
                return {name: hashlib.sha256(data).hexdigest() for name, data in values.items()}

            manifest = json.dumps({"base": sums(reports), "assets": sums(pages), "route_export": route_asset}).encode()
            files = {**reports, **pages, forecast_site.WEB_MANIFEST: manifest}
            digest_file = "".join(f"{digest}  {name}\n" for name, digest in sums(files).items()).encode()
            edition = hashlib.sha256(digest_file).hexdigest()
            for name, data in {**files, "SHA256SUMS": digest_file}.items():
                asset = root / edition / name
                asset.parent.mkdir(parents=True, exist_ok=True)
                asset.write_bytes(data)
            return edition, chunk, gz, route_asset

        with TemporaryDirectory() as directory:
            releases = Path(directory).resolve()
            edition, chunk, gz, route_asset = write_edition(releases)
            root = releases / edition
            with patch.object(forecast_release, "RELEASES", releases), patch.object(forecast_release, "EDITION", edition):
                self.assertEqual(request(root, "/forecast")[0], 302)
                for lang, heading, date_text, segment_text, values, download, scope, region in (
                    ("ru", "Прогноз пассажиропотока", "15.06.2027", "пассажирских сегментов", ("4,250", "6,125"),
                     "Скачать базовый прогноз в Excel", "Мир и субрегионы (3)", "Восточная Европа"),
                    ("en", "Air passenger demand", "2027-06-15", "passenger segments", ("4.250", "6.125"),
                     "Download the baseline forecast (Excel)", "World and 3 subregions", "Eastern Europe"),
                    ("de", "Prognose des Fluggastaufkommens", "15.06.2027", "Passagiersegmente", ("4,250", "6,125"),
                     "Basisprognose als Excel-Datei herunterladen", "Welt und 3 Teilregionen", "Osteuropa"),
                ):
                    url = f"/{lang}/forecast"
                    with self.subTest(lang=lang):
                        code, headers, page = request(root, url + "?utm_source=example")
                        self.assertEqual(code, 200)
                        tags = Metadata(page).tags
                        self.assertEqual(sum(tag == "title" for tag, _ in tags), 1)
                        self.assertEqual(sum(tag == "h1" for tag, _ in tags), 1)
                        self.assertEqual(sum(attrs.get("name") == "description" for _, attrs in tags), 1)
                        self.assertFalse(any(attrs.get("name") == "robots" for _, attrs in tags))
                        self.assertEqual([attrs["href"] for _, attrs in tags if attrs.get("rel") == "canonical"],
                                         [seo.site() + url])
                        alts = [(attrs["hreflang"], attrs["href"]) for tag, attrs in tags
                                if tag == "link" and attrs.get("rel") == "alternate"]
                        self.assertEqual(alts, seo.alternates("/forecast"))
                        prefix = page.split(b'<script id="core"', 1)[0].decode()
                        self.assertIn(heading, prefix)
                        description = next(attrs["content"] for _, attrs in tags if attrs.get("name") == "description")
                        for part in (date_text, segment_text, f"2030 — {values[0]}", f"2040 — {values[1]}"):
                            self.assertIn(part, description)
                        baseline = re.search(r'id="forecast-baseline">(.*?)</p>', prefix)
                        self.assertIsNotNone(baseline)
                        self.assertIn(segment_text, baseline[1])
                        self.assertIn(f"2030 — <strong>{values[0]}</strong>", baseline[1])
                        self.assertIn(f"2040 — <strong>{values[1]}</strong>", baseline[1])
                        self.assertLess(prefix.index('id="regional-map"'), baseline.start())
                        report_header = prefix.split('<header class="brief-head">', 1)[1].split('</header>', 1)[0]
                        href = probe_url(f"/{lang}/forecast/data.xlsx")
                        self.assertIn(f'href="{href}" download>{download}</a>', report_header)
                        self.assertNotIn('forecast-synopsis', prefix)
                        self.assertNotIn('forecast-baseline', report_header)
                        self.assertLess(report_header.index('class="lead"'), report_header.index('id="forecast-data-download"'))
                        self.assertLess(report_header.index('id="forecast-map-link"'), report_header.index(href))
                        self.assertIn(f'<time datetime="2027-06-15">{date_text}</time>', report_header)
                        xlsx_block = report_header.split('id="forecast-data-download"', 1)[1]
                        self.assertIn(scope, xlsx_block)
                        self.assertIn({"ru": "Оценка тарифа", "en": "Fare estimates", "de": "Tarifschätzungen"}[lang], xlsx_block)
                        self.assertIn({"ru": "Пассажирские сегменты в год", "en": "Passenger segments per year",
                                       "de": "Passagiersegmente pro Jahr"}[lang], xlsx_block)
                        file_status, file_headers, payload = request(root, href)
                        self.assertEqual(file_status, 200)
                        self.assertTrue(file_headers["Content-Type"].endswith("spreadsheetml.sheet"))
                        self.assertIn(f"2027-06-15-{lang}.xlsx", file_headers["Content-Disposition"])
                        self.assertEqual(file_headers["X-Robots-Tag"], "noindex")
                        book = load_workbook(BytesIO(payload))
                        sheet = book.active
                        self.assertEqual(sheet["C5"].value.date().isoformat(), "2027-06-15")
                        self.assertEqual([cell.value for cell in sheet[8][3:]], [2027, 2030, 2040])
                        self.assertEqual([cell.value for cell in sheet[9][2:]],
                                         ["world", 4_000_000_000, 4_250_000_000, 6_125_000_000])
                        self.assertEqual([cell.value for cell in sheet[10][1:5]],
                                         [region, "N1", 400_000_000, 425_000_000])
                        self.assertTrue(sheet["B7"].hyperlink.target.endswith(f"/{lang}/forecast#scenario-methods"))
                        route_name = {"ru": "Маршруты", "en": "Routes", "de": "Strecken"}[lang]
                        self.assertEqual(sheet["D7"].hyperlink.location, f"'{route_name}'!B2")
                        routes = book[route_name]
                        self.assertEqual([cell.value for cell in routes[10][6:8]], [2030, 2040])
                        city = {"ru": "город", "en": "city", "de": "Stadt"}[lang]
                        self.assertEqual([cell.value for cell in routes[11][1:7]],
                                         [region, 1, "Airport A – City B", "AAA", f"BBB ({city})", 85_000_000])
                        self.assertEqual(routes["I11"].value, 97.35)
                        self.assertIn("IATA", routes["J11"].value)
                        self.assertEqual(routes["J11"].hyperlink.target, "https://example.test/tariff")
                        self.assertEqual(routes["K11"].value, "2025-01/2025-12")
                        self.assertEqual(routes["L11"].value, "Source")
                        self.assertEqual([routes.cell(row, 7).value for row in range(12, 17)],
                                         [127_500_000, 42_500_000, 170_000_000, 425_000_000, 850_000_000])
                        self.assertEqual(routes["M16"].value, 4)
                        self.assertIsNone(routes["I12"].value)
                        etag = headers["ETag"]
                        self.assertEqual(request(root, url, validator=etag)[0], 304)
                        self.assertEqual(request(root, url, method="HEAD")[2], b"")
                        for kwargs, path in (({"public": False}, url), ({}, url + "?year=2030")):
                            status, other_headers, other = request(root, path, validator=etag, **kwargs)
                            self.assertEqual(status, 200)
                            self.assertNotEqual(other_headers["ETag"], etag)
                            self.assertIn(b'content="noindex,nofollow"', other)
                            self.assertNotIn(b'id="forecast-baseline"', other)
                        raw = request(root, f"/outputs/{forecast_site.INDEX}")[2]
                        self.assertIn(b'content="noindex,nofollow"', raw)
                        self.assertNotIn(b'forecast-data-download', raw)
                current_etag = request(root, "/en/forecast")[1]["ETag"]
                next_edition, _, _, _ = write_edition(releases, forecast_2030=4_500_000_000, issued="2027-07-12")
                with patch.object(forecast_release, "EDITION", next_edition):
                    code, headers, page = request(releases / next_edition, "/en/forecast", validator=current_etag)
                    self.assertEqual(code, 200)
                    self.assertNotEqual(headers["ETag"], current_etag)
                    self.assertIn("2030 — 4.500".encode(), page)
                    self.assertIn(b'<time datetime="2027-07-12">', page)
                    code, headers, payload = request(releases / next_edition, "/en/forecast/data.xlsx")
                    self.assertEqual(code, 200)
                    self.assertIn("2027-07-12-en.xlsx", headers["Content-Disposition"])
                    book = load_workbook(BytesIO(payload))
                    self.assertEqual(book.active["E9"].value, 4_500_000_000)
                    self.assertEqual(book["Routes"]["G11"].value, 90_000_000)
                stale_edition, _, _, _ = write_edition(releases, route_core="0" * 64)
                with patch.object(forecast_release, "EDITION", stale_edition):
                    stale = request(releases / stale_edition, "/en/forecast")[2]
                    self.assertIn(b"forecast-baseline", stale)
                    self.assertNotIn(b"forecast-data-download", stale)
                    self.assertEqual(request(releases / stale_edition, "/en/forecast/data.xlsx")[0], 404)
                sitemap = ElementTree.fromstring(request(root, "/sitemap.xml")[2])
                locs = [loc.text for loc in sitemap.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
                urls = [seo.site() + f"/{lang}/forecast" for lang in seo.LANGS]
                self.assertEqual([loc for loc in locs if "/forecast" in loc], urls)
                with patch.object(forecast_site, "OUTPUTS", root), patch.dict(os.environ, {"FCA_FORECAST_OUTPUTS": str(root)}):
                    self.assertEqual([loc for loc in seo.urls([], public=True) if "/forecast" in loc], urls)
                    self.assertFalse(any("/forecast" in loc for loc in seo.urls([])))
                self.assertNotIn(b"/en/forecast", request(root, "/sitemap.xml", public=False)[2])
                with patch.object(forecast_release, "RELEASES", releases / "other"):
                    self.assertIn(b'content="noindex,nofollow"', request(root, "/en/forecast")[2])
                    self.assertNotIn(b"/en/forecast", request(root, "/sitemap.xml")[2])
                data = (root / route_asset).read_bytes()
                (root / route_asset).write_bytes(data + b"tampered")
                unverified = request(root, "/en/forecast")[2]
                self.assertIn(b"forecast-baseline", unverified)
                self.assertNotIn(b"forecast-data-download", unverified)
                self.assertEqual(request(root, "/en/forecast/data.xlsx")[0], 404)
                (root / route_asset).write_bytes(data)
                (root / chunk).write_bytes(gz + b"tampered")
                unverified = request(root, "/en/forecast")[2]
                self.assertIn(b'content="noindex,nofollow"', unverified)
                self.assertNotIn(b'forecast-data-download', unverified)
                self.assertEqual(request(root, "/en/forecast/data.xlsx")[0], 404)
                self.assertNotIn(b"/en/forecast", request(root, "/sitemap.xml")[2])
                (root / chunk).write_bytes(gz)
                self.assertIn(b"forecast-baseline", request(root, "/en/forecast")[2])
                (root / forecast_site.WEB_INDEX).write_bytes(b"Invalid web report")
                status, _, fallback = request(root, "/en/forecast")
                self.assertEqual(status, 200)
                self.assertIn(b"<h1>Old heading</h1>", fallback)
                self.assertIn(b'content="noindex,nofollow"', fallback)
                self.assertNotIn(b"/en/forecast", request(root, "/sitemap.xml")[2])
                (root / "SHA256SUMS").write_bytes(b"stale")
                self.assertIn(b'content="noindex,nofollow"', request(root, "/en/forecast")[2])
                self.assertNotIn(b"/en/forecast", request(root, "/sitemap.xml")[2])

    def test_release_visibility(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (forecast_site.INDEX, forecast_site.NETWORK):
                asset = root / path
                asset.parent.mkdir()
                asset.touch()
            with patch.object(forecast_site, "OUTPUTS", root), patch.dict(os.environ):
                os.environ.pop("FCA_FORECAST_OUTPUTS", None)
                token = forecast_site.local_review.set(False)
                try:
                    self.assertFalse(forecast_site.forecast_available())
                    forecast_site.local_review.set(True)
                    self.assertTrue(forecast_site.forecast_available())
                    forecast_site.local_review.set(False)
                    os.environ["FCA_FORECAST_OUTPUTS"] = directory
                    self.assertTrue(forecast_site.forecast_available())
                    (root / forecast_site.NETWORK).unlink()
                    self.assertFalse(forecast_site.forecast_available())
                finally:
                    forecast_site.local_review.reset(token)

    def test_report_mount_preserves_fragment_links_and_embedded_data(self):
        model = b'<script id="core" type="application/json">{"text":"<body>"}</script>'
        ru_title = "Где вырастут перевозки и сколько самолётов потребуется"
        ru_fallback = "Скачать расчёт пассажиропотока в Excel"
        body = (f'<html lang="ru"><head><title>{ru_title} · FlightCost</title><style></style></head>'
                f'<body><main><h1>{ru_title}</h1><a href="#operations">Map</a>'
                f'<noscript><a href="Пассажиропоток.xlsx">{ru_fallback}</a></noscript>'
                '<section data-assets-root="../../"></section></main>').encode() + model
        local = {
            "ru": (ru_title, ru_fallback, ""),
            "en": ("Where will passenger traffic grow, and how many aircraft will it take?",
                   "Download the passenger traffic calculation in Excel", "seats"),
            "de": ("Wo wächst der Luftverkehr und wie viele Flugzeuge werden gebraucht?",
                   "Berechnung zum Passagierverkehr als Excel-Datei herunterladen", "Sitze"),
        }
        for lang, (title, fallback, seat_label) in local.items():
            with self.subTest(lang=lang), patch.object(forecast_site, "forecast_available", return_value=True):
                result = forecast_site.site_page(body, lang).decode()
                self.assertIn(f'<html lang="{lang}" data-site-lang="{lang}"', result)
                self.assertIn(f'href="/{lang}/forecast"', result)
                self.assertIn(f'<title>{title} · FlightCost</title>', result)
                self.assertIn(f'<h1>{title}</h1>', result)
                self.assertIn(f'<noscript><a href="/outputs/forecast-final/Пассажиропоток.xlsx">'
                              f'{fallback}</a></noscript>', result)
                self.assertIn('href="#operations"', result)
                self.assertIn('data-assets-root="/"', result)
                self.assertNotIn("<base ", result)
                self.assertTrue(result.endswith(model.decode()))
                if lang != "ru":
                    payload = re.search(r'<script id="forecast-messages" type="application/json">(.+?)</script>',
                                        result, re.S)
                    self.assertIsNotNone(payload)
                    label = json.loads(payload[1])["text"]["−10 т и +20 мест · МВМ 116 т"]
                    self.assertIn(seat_label, label)
                    self.assertIn("116", label)
                    self.assertNotRegex(label, "[А-Яа-яЁё]")

    def test_regular_entry_defaults_to_current_modernization_in_both_published_reports(self):
        archive = Path(__file__).resolve().parents[1] / "deploy/forecast/edition.tar.gz"
        with tarfile.open(archive, "r:gz") as bundle:
            for report in (forecast_site.WEB_INDEX, forecast_site.INDEX):
                with self.subTest(report=report):
                    page = bundle.extractfile(report).read()
                    self.assertIn(b"UnifiedForecast.mount(", page)
                    # The offline edition also carries an earlier renderer. Test the mounted one.
                    module = page.split(b"window.UnifiedForecast =", 1)[1].split(b"return {mount};", 1)[0]
                    selector = re.search(rb"let\s+study\s*=([^;]+);", module)
                    self.assertIsNotNone(selector)
                    self.assertRegex(selector[1], rb"Object\.hasOwn\(studies,\s*params\.get\('mr_study'\)\)"
                                                   rb"\s*\?\s*params\.get\('mr_study'\)\s*:\s*'ten_116'")

    def test_map_uses_the_reports_verified_core(self):
        archive = Path(__file__).resolve().parents[1] / "deploy/forecast/edition.tar.gz"
        with TemporaryDirectory() as directory, tarfile.open(archive, "r:gz") as bundle:
            root = Path(directory).resolve()
            web = bundle.extractfile(forecast_site.WEB_INDEX).read()
            chunk = re.search(rb'const forecastAssets\s*=\s*\{\s*"core"\s*:\s*"/outputs/([^"]+)"', web)[1].decode()
            offline = bundle.extractfile(forecast_site.INDEX).read()
            overlay = json.loads(bundle.extractfile(forecast_site.WEB_MANIFEST).read())
            if chunk in bundle.getnames():
                compressed = bundle.extractfile(chunk).read()
            else:
                # Older deltas inherit the core from the immutable server base.
                contents = re.search(rb'<script id="core"[^>]*>(.*?)</script>', offline, re.S)[1]
                compressed = gzip.compress(contents, mtime=0)
                digest = hashlib.sha256(compressed).hexdigest()
                replacement = f"forecast-web/{digest}.json.gz"
                web = web.replace(chunk.encode(), replacement.encode(), 1)
                chunk = replacement
                overlay["assets"][chunk] = digest
                overlay["assets"][forecast_site.WEB_INDEX] = hashlib.sha256(web).hexdigest()
            for name, contents in {
                forecast_site.INDEX: offline,
                forecast_site.WEB_INDEX: web,
                forecast_site.WEB_MANIFEST: json.dumps(overlay).encode(),
                chunk: compressed,
                "SHA256SUMS": bundle.extractfile("SHA256SUMS").read(),
            }.items():
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(contents)
            report_core = json.loads(gzip.decompress(compressed))

            network = root / forecast_site.NETWORK
            network.parent.mkdir()
            network.touch()
            with patch.object(forecast_site, "OUTPUTS", root), patch.dict(os.environ, FCA_FORECAST_OUTPUTS=directory):
                for lang, heading, zoom in (
                    ("ru", "Как это рассчитано", "Увеличить"),
                    ("en", "How this is calculated", "Zoom in"),
                    ("de", "So wurde das berechnet", "Vergrößern"),
                ):
                    with self.subTest(map_lang=lang):
                        page = forecast_site.forecast_map_page(lang, probe=True)
                        self.assertIn(b'<meta name="robots" content="noindex,nofollow">', page)
                        self.assertIn(f'<html lang="{lang}">'.encode(), page)
                        self.assertIn(f"<h1>{heading}</h1>".encode(), page)
                        self.assertIn(f'aria-label="{zoom}" title="{zoom}"'.encode(), page)
                        self.assertNotIn(b'<main class="fm-page" lang="ru">', page)
                        self.assertIn(f'href="/{lang}/forecast?probe=dev#scenario-methods"'.encode(), page)
                        for target in ("ru", "en", "de"):
                            self.assertIn(f'href="/{target}/forecast/map" hreflang="{target}"'.encode(), page)
                        data = json.loads(re.search(rb'window.ForecastMapPageData = (.*?);</script>', page)[1])
                        self.assertEqual(data["core"]["series"], report_core["series"])
                        self.assertEqual(data["core"]["jointForecast"], report_core.get("jointForecast"))
                        self.assertEqual(data["forecastUrl"], f"/{lang}/forecast")
                        self.assertIn(b'window.BriefScenario = {create};', page)
                        self.assertIn(b'src="/forecast-map-locale.js?probe=dev"', page)
                        self.assertIn(b'src="/forecast-map-model.js?probe=dev"', page)
                        self._check_map_graph_locale(page, lang)
                for name, source in ((forecast_site.WEB_INDEX, web), (forecast_site.INDEX, offline)):
                    with self.subTest(report=name):
                        report = forecast_site.site_page(source, "de")
                        self.assertIn(b'id="forecast-map-link" href="/de/forecast/map"', report)
                        if b'id="forecast-verification"' in source:
                            self.assertEqual(report.count(b'id="forecast-accuracy"'), 1)
                            self.assertIn(b'<details id="forecast-accuracy" lang="de" translate="no">', report)
                            self.assertIn(b'<details class="fa-quarterly"><summary>', report)
                            self.assertIn(b'href="#forecast-accuracy"', report)
                            self.assertIn(b'mountForecastComparison(world, api);', report)
                            self.assertLess(report.index(b'id="forecast-accuracy"'), report.index(b'<section id="flow-fleet"'))
                for lang in ("ru", "en", "de"):
                    self.assertIn(f'href="/{lang}/forecast/map"', seo.site_header(lang, "data"))
                if report_core.get("jointForecast"):
                    report_core["jointForecast"]["horizons"]["2029"]["route_adjustment"] += 1
                    with self.assertRaises(ValueError):
                        forecast_provenance.joint_provenance(report_core)

                (root / forecast_site.WEB_MANIFEST).unlink()
                # A missing or stale manifest selects the same standalone report the site serves.
                fallback = forecast_site.forecast_map_page("ru")
                data = json.loads(re.search(rb'window.ForecastMapPageData = (.*?);</script>', fallback)[1])
                self.assertEqual(data["core"]["series"], report_core["series"])

    def _check_map_graph_locale(self, page, lang):
        node = shutil.which("node")
        if not node:
            return
        assets = forecast_site.MAP_TEMPLATE.parent
        scripts = re.findall(rb"<script[^>]*>(.*?)</script>", page, re.S)
        scenario = next(script for script in scripts if b"window.BriefScenario = {create};" in script)
        payload = next(script for script in scripts if script.startswith(b"window.ForecastMapPageData = "))
        js = [
            f"global.window = {{location: new URL('http://localhost/{lang}/forecast/map?probe=dev')}};".encode(),
            scenario, payload,
            *(assets.joinpath(f"forecast-map-{name}.js").read_bytes()
              for name in ("locale", "numbers", "evidence", "model")),
            r"""
const assert = require('node:assert/strict');
const {core, lang} = window.ForecastMapPageData;
const year = core.series.years[0];
const region = 'Eastern Europe';
const state = {year, region, lang, demand: 'optimistic', scenarios: {
  [year]: {[region]: {investment: 100000, events: {pandemic: {active: true, coverage: 50}}}}
}};
const graph = window.ForecastMapModel.build(core, state);
const forecast = window.BriefScenario.create(core).forecast('world', year, state);
const world = graph.nodes.world;
const regional = graph.nodes['region:' + region];
const numbers = window.ForecastMapNumbers.create(lang);
assert.equal(world.label, {ru: 'Мировой прогноз', en: 'World forecast', de: 'Weltprognose'}[lang]);
assert.equal(regional.label, {ru: 'Восточная Европа', en: 'Eastern Europe', de: 'Osteuropa'}[lang]);
assert.equal(world.math.result.number, numbers.format(forecast / 1e6));
if (core.jointForecast?.horizons[year]) {
  const total = world.rows.find(([label]) => label === {ru: 'Итог', en: 'Total', de: 'Gesamt'}[lang]);
  assert.deepEqual(total[2], numbers.quantity(forecast, 'segments', {scale: 'none'}));
}
const route = regional.links.find(({routeRanking}) => routeRanking);
assert.equal(new URL(route.url, window.location).pathname, '/' + lang + '/forecast');
if (lang !== 'ru') {
  for (const graphNode of Object.values(graph.nodes)) {
    const visible = [
      graphNode.label, graphNode.description, graphNode.methodNote, graphNode.formula,
      graphNode.math?.expression, graphNode.math?.substitution, graphNode.math?.note,
      ...(graphNode.math?.trendGuide?.legend || []).flatMap(item => [item.meaning, item.status]),
      ...(graphNode.inputs || []).map(item => item.label),
      ...(graphNode.links || []).map(item => item.label),
      ...(graphNode.sources || []).flatMap(item => [item.title, item.detail]),
      ...(graphNode.rows || []).flatMap(([label, value]) => [label, value]),
    ].filter(Boolean).join(' ').replaceAll('Сценарий потока и парка.zip', '');
    assert.doesNotMatch(visible, /\p{Script=Cyrillic}/u, graphNode.id);
  }
}
""".encode(),
        ]
        result = subprocess.run([node, "-"], input=b"\n".join(js), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_web_overlay_requires_matching_manifest_and_revalidates(self):
        def request(root, path, *, lang=None, query="", validator=""):
            handler = object.__new__(serve._Handler)
            handler.path = "/forecast?probe=dev" + query
            handler.command = "GET"
            handler.headers = {"If-None-Match": validator}
            handler.wfile = BytesIO()
            handler.send_response = lambda code: setattr(handler, "status", code)
            headers = {}
            handler.send_header = lambda name, value: headers.update({name: value})
            handler.end_headers = lambda: None
            with patch.object(serve, "FORECAST_OUTPUTS", root):
                handler._forecast_asset(path, site_lang=lang)
            return handler.status, headers, handler.wfile.getvalue()

        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            original = (b'<html lang="ru"><head><style></style></head><body><h1>Offline</h1>'
                        b'<script id="core"></script></body></html>')
            web = original.replace(b"Offline", b"Web")
            report_paths = (forecast_site.INDEX, forecast_site.NETWORK)
            web_paths = (forecast_site.WEB_INDEX, forecast_site.WEB_NETWORK)
            base = {name: hashlib.sha256(original).hexdigest() for name in report_paths}
            base_manifest = "".join(f"{digest}  {name}\n" for name, digest in base.items())
            for names, body in ((report_paths, original), (web_paths, web)):
                for name in names:
                    asset = root / name
                    asset.parent.mkdir(exist_ok=True)
                    asset.write_bytes(body)

            digest = hashlib.sha256(b"payload").hexdigest()
            chunk = f"forecast-web/{digest}.json.gz"
            (root / chunk).write_bytes(b"payload")
            assets = {name: hashlib.sha256(web).hexdigest() for name in web_paths}
            assets[chunk] = digest
            (root / forecast_site.WEB_MANIFEST).write_text(json.dumps({"base": base, "assets": assets}))
            (root / "SHA256SUMS").write_text(base_manifest)

            validators = set()
            served = set()
            for lang in ("ru", "en", "de"):
                with self.subTest(lang=lang):
                    code, headers, page = request(root, forecast_site.INDEX, lang=lang)
                    self.assertEqual(code, 200)
                    self.assertIn(b"<h1>Web</h1>", page)
                    self.assertEqual(headers["Cache-Control"], "public, no-cache")
                    etag = headers["ETag"]
                    for previous in validators:
                        status, current, other_page = request(root, forecast_site.INDEX, lang=lang,
                                                              validator=previous)
                        self.assertEqual((status, current["ETag"], other_page), (200, etag, page))
                    status, cached, empty = request(root, forecast_site.INDEX, lang=lang, validator=etag)
                    self.assertEqual((status, cached["ETag"], empty), (304, etag, b""))
                    validators.add(etag)
                    served.add(page)
            self.assertEqual(len(validators), 3)
            self.assertEqual(len(served), 3)
            self.assertIn(b"<h1>Offline</h1>", request(root, forecast_site.INDEX)[2])
            self.assertIn(b"<h1>Web</h1>", request(root, forecast_site.NETWORK)[2])
            self.assertIn(b"<h1>Offline</h1>", request(root, forecast_site.NETWORK, query="&download=1")[2])

            code, headers, content = request(root, chunk)
            self.assertEqual((code, content), (200, b"payload"))
            self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
            self.assertEqual(request(root, chunk, validator=headers["ETag"])[0], 304)
            rogue = "forecast-web/" + hashlib.sha256(b"unlisted").hexdigest() + ".json.gz"
            (root / rogue).write_bytes(b"unlisted")
            self.assertEqual(request(root, rogue)[0], 404)

            stale = root / "SHA256SUMS.new"
            stale.write_text(base_manifest.replace(base[forecast_site.INDEX], "0" * 64, 1))
            stale.replace(root / "SHA256SUMS")
            code, headers, body = request(root, forecast_site.INDEX, lang="de")
            self.assertEqual(code, 200)
            self.assertIn(b"<h1>Offline</h1>", body)
            self.assertNotIn("ETag", headers)
            self.assertEqual(request(root, chunk)[0], 404)


if __name__ == "__main__":
    unittest.main()
