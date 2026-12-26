"""Страницы для поисковиков: языковые адреса, страницы типов, служебные файлы.

Поднимается настоящий `serve._Handler` с крошечным справочником (A320 из
openap и МС-21 из каталога с русским именем) и проверяется то, что видит
робот без скриптов: заголовок, canonical, hreflang, разметка, sitemap.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flightcostapp import seo                             # noqa: E402
from flightcostapp import serve as S                      # noqa: E402
from flightcostapp.probe import probe_url                 # noqa: E402
from flightcostapp.store import Fact, Store               # noqa: E402

CYR = re.compile(r"[А-Яа-яЁё]")
SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9", "xhtml": "http://www.w3.org/1999/xhtml"}
WITHDRAWN_DEMAND_RELEASES = tuple(f"demand-series-{number:02d}-2026-11" for number in range(3, 5))


def fact(key, value=None, text=None, src="aircraft_openap", note=None, source_note=None):
    return Fact(domain="aircraft", key=key, valid_from="2026-01-01", value=value, value_text=text,
                unit="", source_id=src, extracted_by="t", note=note, source_note=source_note)


class SeoHttp(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(cls.tmp.name)
        cls.store = Store(d / "flightcost.db", shared=True)
        sn = "ПАО «Яковлев» | ПАО «Яковлев» (ОАК) | https://yakovlev.ru/products/mc-21/"
        cls.store.commit_facts([
            fact("A320/mtow_t", 78.0, note="Airbus A320"), fact("A320/seats_typical", 170.0),
            fact("A320/seats_max", 180.0), fact("A320/engine", text="CFM56-5B4"),
            fact("MS21/mtow_t", 85.0, src="aircraft_catalog", note="Яковлев МС-21-310 (импортозамещённый, ПД-14)",
                 source_note=sn),
            fact("MS21/seats_typical", 175.0, src="aircraft_catalog", source_note=sn),
            fact("MS21/engine", text="2× ПД-14", src="aircraft_catalog", source_note=sn),
            fact("USER:Z4/seats_max", 250.0, src="aircraft_catalog"),
        ])
        cls.ctx = S.Context(cls.store, {"sources": {}}, public=True)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), S._Handler)
        cls.httpd.ctx = cls.ctx
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.store.db.close(); cls.tmp.cleanup()

    def get(self, path, lang=None, *, probe=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", probe_url(path) if probe else path, headers={"Accept-Language": lang} if lang else {})
        r = c.getresponse()
        body = r.read().decode("utf-8", "replace")
        loc = r.getheader("Location")
        c.close()
        return r.status, body, loc

    def head_of(self, body):
        return body.split("</head>", 1)[0]

    def sitemap_entries(self):
        status, body, _ = self.get("/sitemap.xml")
        self.assertEqual(status, 200)
        return ET.fromstring(body).findall("sm:url", SITEMAP_NS)

    def assert_sitemap_has_release(self, entries, slug, *, ready):
        urls = {lang: f"{seo.site()}/{lang}/research/{slug}" for lang in ("ru", "en", "de")}
        matching = [(url, entry) for entry in entries
                    if (url := entry.findtext("sm:loc", namespaces=SITEMAP_NS)) in urls.values()]
        self.assertCountEqual([url for url, _ in matching], list(urls.values()) if ready else [])
        expected = [*urls.items(), ("x-default", urls["en"])]
        for _, entry in matching:
            links = entry.findall("xhtml:link[@rel='alternate']", SITEMAP_NS)
            self.assertCountEqual([(link.get("hreflang"), link.get("href")) for link in links], expected)

    def test_fra_bcn_case_links_indexable_translations_and_reproducible_numbers(self):
        from html import unescape
        from urllib.parse import parse_qs, urlsplit

        slug = "fra-bcn-a320"
        localized = {
            "ru": ("Сколько стоит рейс Франкфурт", "138,94 EUR", "10,4 евроцента", "806\xa0777"),
            "en": ("How much does a Frankfurt–Barcelona flight cost", "138.94 EUR", "10.4 euro cents", "806,777"),
            "de": ("Was kostet ein Flug von Frankfurt", "138,94 EUR", "10,4 Eurocent", "806.777"),
        }
        example = {
            "ru": ("загрузка 82%", "29 ноября 2026", "19 313 EUR", "Повторить расчёт"),
            "en": ("82% load factor", "November 29, 2026", "19,313 EUR", "Repeat the calculation"),
            "de": ("82 % Auslastung", "29. November 2026", "19.313 EUR", "Berechnung wiederholen"),
        }
        inputs = {"o": ["EDDF"], "d": ["LEBL"], "ac": ["A320"], "load": ["82"], "month": ["11"], "cur": ["EUR"]}
        for lang, expected in localized.items():
            with self.subTest(lang=lang):
                url = f"/{lang}/research/{slug}"
                status, calc, _ = self.get(f"/{lang}/calc")
                self.assertEqual(status, 200)
                block = re.search(r'<section class="calc-example"[^>]*>(.*?)</section>', calc, re.S)
                self.assertIsNotNone(block)
                self.assertIn(f'href="{url}"', block[1])
                for text in (*example[lang], "139 EUR"):
                    self.assertIn(text, block[1])
                link = re.search(rf'href="(/{lang}/calc\?[^"]+)"', block[1])
                self.assertIsNotNone(link)
                self.assertEqual(parse_qs(urlsplit(unescape(link[1])).query), inputs | {"probe": ["dev"]})
                status, page, _ = self.get(url)
                self.assertEqual(status, 200)
                head = self.head_of(page)
                self.assertIn(f'<html lang="{lang}">', head)
                self.assertIn(f'<link rel="canonical" href="{seo.site()}{url}">', head)
                self.assertNotIn("noindex", head)
                for text in expected:
                    self.assertIn(text, page)
                match = re.search(rf'href="(/{lang}/calc\?o=[^"]+)"', page)
                self.assertIsNotNone(match)
                query = parse_qs(urlsplit(match[1].replace("&amp;", "&")).query)
                self.assertEqual(query, inputs)
        self.assert_sitemap_has_release(self.sitemap_entries(), slug, ready=True)
        status, body, _ = self.get(f"/research/assets/{slug}/calculation.json")
        self.assertEqual(status, 200)
        data = json.loads(body)
        cost, route = data["cost_total_eur"], data["route"]
        self.assertAlmostEqual(cost, sum(item["eur"] for item in data["cost"]))
        self.assertAlmostEqual(data["breakeven_fare_eur"], cost / route["pax"])
        self.assertAlmostEqual(data["cask_euro_cents"], 100 * cost / (route["seats"] * data["distance_km"]))

    def test_fra_bcn_case_link_in_legacy_calculator_and_with_missing_snapshot(self):
        article = 'href="/en/research/fra-bcn-a320"'
        status, legacy, _ = self.get("/?o=EDDF&d=LEBL&ac=A320")
        self.assertEqual(status, 200)
        self.assertIn(article, legacy)
        self.assertNotIn('<section class="calc-example"', legacy)

        with mock.patch("flightcostapp.route_pages.asset_file", return_value=None):
            status, calc, _ = self.get("/en/calc")
        self.assertEqual(status, 200)
        self.assertIn(f'<p class="lede calc-example"><a {article}', calc)
        self.assertNotIn('<section class="calc-example"', calc)

    def test_fra_bcn_case_draft_is_hidden(self):
        from flightcostapp import research

        slug = "fra-bcn-a320"
        with tempfile.TemporaryDirectory() as directory:
            preview = pathlib.Path(directory) / "index.yaml"
            index = yaml.safe_load(research.INDEX.read_text(encoding="utf-8"))
            entry = next(item for item in index["items"] if item["slug"] == slug)
            entry["draft"] = True
            preview.write_text(yaml.safe_dump(index, allow_unicode=True), encoding="utf-8")
            with mock.patch.object(research, "INDEX", preview):
                for lang in seo.LANGS:
                    with self.subTest(lang=lang):
                        url = f"/{lang}/research/{slug}"
                        self.assertEqual(self.get(url)[0], 404)
                        status, calc, _ = self.get(f"/{lang}/calc")
                        self.assertEqual(status, 200)
                        self.assertNotIn(f'href="{url}"', calc)
                        self.assertNotIn('<section class="calc-example"', calc)
                self.assert_sitemap_has_release(self.sitemap_entries(), slug, ready=False)
                self.assertEqual(self.get(f"/research/assets/{slug}/calculation.json")[0], 404)

    def test_accepting_price_drafts_updates_type_and_route_without_inserting_article_sections(self):
        from flightcostapp import master, prices
        from flightcostapp.parsers.openap_aircraft import parse
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = pathlib.Path(tmp)
            today = date.today().isoformat()
            registry = root / "prices.yaml"
            inbox = root / "inbox"
            inbox.mkdir()
            store = Store(root / "route.db", shared=True)
            stack.callback(store.db.close)
            store.commit_facts([f for f in parse(b"", {"source_id": "aircraft_openap", "today": today})
                                if f.key.startswith("A320/")])
            store.commit_facts([
                Fact(domain="fx", key="USD", value=1.25, valid_from=today, source_id="fx_rates", extracted_by="t"),
                Fact(domain="airport", key="FRA", value_text="50.03,8.54|EDDF|DE|Frankfurt",
                     valid_from=today, source_id="test", extracted_by="t"),
                Fact(domain="airport", key="BCN", value_text="41.30,2.08|LEBL|ES|Barcelona",
                     valid_from=today, source_id="test", extracted_by="t"),
            ])
            ctx = S.Context(store, {"sources": {}})
            stack.enter_context(mock.patch.object(self.httpd, "ctx", ctx))
            stack.enter_context(mock.patch.object(prices, "PATH", registry))
            stack.enter_context(mock.patch.object(master, "DRAFTS_INBOX", inbox))
            ctx.seo_refresh()  # Warm the type card's route economics before either acceptance.
            aircraft = next(t for t in ctx.seo_types() if t["icao"] == "A320")
            route = f"/api/route?ac=A320&origin=EDDF&destination=LEBL&lf=.8&as_of={today}&month={seo.ECON_MONTH}"
            if aircraft.get("seats_max"):
                route += f"&seats={int(aircraft['seats_max'])}"
            card = "/ru/type/A320"
            article = "/ru/research/aircraft-prices-2026-11"
            sources = []
            for i, (low, high, expected) in enumerate([(395000, 424000, 409500), (420000, 440000, 419750)]):
                source = f"https://appraiser-{i}.example/report"
                row = dict(icao="A320", kind="lease", age=12, month=today[:7], currency="USD",
                           value_low=low, value_high=high, source=source, publisher=f"Appraiser {i}",
                           quote=f"Monthly lease rates between USD {low:,} and USD {high:,}.")
                draft = inbox / f"prices-test-{i}.json"
                draft.write_text(json.dumps({"searched": [], "observations": [row]}))
                self.assertNotIn(source, self.get(card)[1])
                before = json.loads(self.get(route)[1])["inputs"]["fleet"].get("lease_observation")
                self.assertEqual(before and before["midpoint"], 409500 if i else None)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(master.main(["--db", str(root / "route.db"), "drafts", "--local", "--accept-prices"]), 0)
                status, body, _ = self.get(route)
                self.assertEqual(status, 200, body[:200])
                result = json.loads(body)
                fleet = result["inputs"]["fleet"]
                ownership = next(c for c in result["cost"] if c["item"] == "ownership")
                rate = fleet["lease_observation"]
                sources.append(source)
                self.assertEqual((rate["midpoint"], rate["source_count"], rate["applied"]), (expected, i + 1, True))
                self.assertEqual({o["source"] for o in rate["sources"]}, set(sources))
                self.assertEqual(fleet["lease_eur_month"], expected / 1.25)
                status, body, _ = self.get(card)
                self.assertEqual(status, 200)
                blocks = re.findall(r'<section class="current-lease">(.+?)</section>', body, re.S)
                self.assertEqual(len(blocks), 1)
                self.assertIn(f"<strong>{seo.num(expected, 'ru', 0)} USD/мес.</strong>", blocks[0])
                self.assertIn(f"Первоисточников: {i + 1}", blocks[0])
                for link in sources:
                    self.assertIn(link, blocks[0])
                self.assertRegex(body, rf"Лизинг, EUR в месяц</td><td[^>]*>{seo.num(expected / 1.25, 'ru', 0)}</td>")
                self.assertIn(f"{ownership['label']}</td><td class=r>{seo.num(ownership['eur'], 'ru', 0)}</td>", body)
                status, body, _ = self.get(article)
                self.assertEqual(status, 200)
                self.assertNotIn('<section class="current-lease">', body)

    def test_type_page_rates_in_snippet(self):
        """Расчётные ставки не попадают в описание для выдачи."""
        st, body, _ = self.get("/en/type/A320")
        self.assertEqual(st, 200)
        h = self.head_of(body)
        self.assertIn("lease rate and operating cost", h)
        self.assertNotRegex(h, r"Lease rate about EUR|maintenance about EUR")

    def test_language_calc(self):
        for lg in seo.LANGS:
            st, body, _ = self.get(f"/{lg}/calc")
            self.assertEqual(st, 200)
            h = self.head_of(body)
            self.assertIn(f'<html lang="{lg}">', body)
            self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lg}/calc">', h)
            for x in seo.LANGS:
                self.assertIn(f'hreflang="{x}" href="{seo.site()}/{x}/calc"', h)
            self.assertIn(f"<title>{seo.esc(seo.T[lg]['calc_title'])}</title>", h)
            # относительные адреса витрины не ломаются под /<язык>/calc
            self.assertIn('href="/ui.css"', body)
            self.assertIn('from "/geo.js"', body)
            self.assertNotIn('href="ui.css"', body)
            ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', h).group(1))
            self.assertEqual((ld["@type"], ld["offers"]["price"]), ("WebApplication", "0"))
            self.assertIn(f'<h1 class="vh">{seo.esc(seo.T[lg]["calc_h1"])}</h1>', body)
        # Проверяем точные заголовки Location для обычных запросов к локальной витрине.
        st, _, loc = self.get("/en", probe=False)
        self.assertEqual((st, loc), (301, "/en/"))
        self.assertEqual(self.get("/calc?ac=A320", "de", probe=False)[2], "/de/calc?ac=A320")

    def test_landing(self):
        for lg in seo.LANGS:
            st, body, _ = self.get(f"/{lg}/")
            self.assertEqual(st, 200)
            self.assertIn(f"<title>{seo.esc(seo.T[lg]['home_title'])}</title>", body)
            self.assertIn(f'<h1>{seo.esc(seo.T[lg]["home_h1"])}</h1>', body)
            self.assertIn(f'href="/{lg}/calc"', body)
            self.assertIn(f'href="/{lg}/types"', body)
            self.assertIn(f'href="/{lg}/calc?mode=net"', body)
            self.assertNotIn("I18N", body, "главная — не витрина")
        # старая ссылка с параметрами на языковой главной — в калькулятор
        self.assertEqual(self.get("/en/?ac=A320&o=EDDF", probe=False)[2], "/en/calc?ac=A320&o=EDDF")

    def test_arena_routes_and_packaged_data(self):
        for lang, title in (("ru", "Арена"), ("en", "Arena"), ("de", "Arena")):
            with self.subTest(lang=lang):
                status, body, _ = self.get(f"/{lang}/arena")
                self.assertEqual(status, 200)
                self.assertIn(f'<html lang="{lang}">', body)
                self.assertIn(f'<h1>{title}</h1>', body)
                self.assertIn(f'<a href="/{lang}/arena"', body)
                self.assertIn('src="/arena.js?probe=dev"', body)
        self.assertEqual(self.get("/arena", "de")[:1], (302,))
        self.assertEqual(self.get("/en/arena/")[2], "/en/arena?probe=dev")
        status, data, _ = self.get("/arena-data.json")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertEqual(payload["schema"], 1)
        self.assertEqual({row["category"] for row in payload["organizations"]},
                         {"airlines", "manufacturers", "lessors", "mro"})

    def test_arena_section_guides_are_discoverable_without_javascript(self):
        examples = {
            "airlines": ("ryanair", "revenue", "Ryanair"),
            "manufacturers": ("airbus", "deliveries", "Airbus"),
            "lessors": ("aercap", "owned_aircraft", "AerCap"),
            "mro": ("lufthansa-technik", "revenue", "Lufthansa Technik"),
        }
        sections = (*examples, "aircraft")
        organizations = json.loads(self.get("/arena-data.json")[1])["organizations"]
        urls = set()
        titles = set()
        for lang in seo.LANGS:
            home = self.get(f"/{lang}/arena", probe=False)[1]
            for section in sections:
                with self.subTest(lang=lang, section=section):
                    tail = f"/arena/{section}"
                    path = f"/{lang}{tail}"
                    canonical = seo.site() + path
                    urls.add(canonical)
                    self.assertIn(f'href="{path}"', home)
                    status, body, _ = self.get(f"{path}?utm_source=test")
                    self.assertEqual(status, 200)
                    head = self.head_of(body)
                    self.assertIn(f'<html lang="{lang}">', head)
                    self.assertIn(f'<link rel="canonical" href="{canonical}">', head)
                    self.assertCountEqual(re.findall(r'hreflang="([^"]+)" href="([^"]+)"', head), seo.alternates(tail))
                    self.assertNotIn("noindex", head)
                    self.assertNotIn('src="/arena.js', body)
                    self.assertIn(f'href="/{lang}/arena?tab={section}&amp;probe=dev"', body)
                    title = re.search(r"<title>([^<]+)</title>", head).group(1)
                    headings = re.findall(r"<h1>([^<]+)</h1>", body)
                    self.assertEqual(len(headings), 1)
                    self.assertIn(headings[0], title)
                    self.assertNotIn(title, titles)
                    titles.add(title)
                    if section == "aircraft":
                        for aircraft in ("A320", "A21N", "T204"):
                            self.assertIn(f'href="/{lang}/type/{aircraft}?probe=dev"', body)
                    else:
                        key, metric, name = examples[section]
                        org = next(org for org in organizations if org["id"] == key)
                        row = max((row for row in org["observations"]
                                   if row["metric"] == metric and row["period"] == "year" and not row.get("family")),
                                  key=lambda row: row["end"])
                        self.assertIn(name, body)
                        self.assertIn(f'<time datetime="{row["end"]}">', body)
                        self.assertIn(f'href="{seo.esc(row["source"]["url"])}"', body)
                        self.assertIn(seo.num(row["value"], lang, 0), body)
                        if row["currency"]:
                            self.assertIn(f'&nbsp;{row["currency"]}', body)

        entries = self.sitemap_entries()
        matching = [entry for entry in entries if "/arena/" in entry.findtext("sm:loc", namespaces=SITEMAP_NS)]
        self.assertCountEqual([entry.findtext("sm:loc", namespaces=SITEMAP_NS) for entry in matching], urls)
        for entry in matching:
            section = entry.findtext("sm:loc", namespaces=SITEMAP_NS).rsplit("/", 1)[-1]
            links = entry.findall("xhtml:link[@rel='alternate']", SITEMAP_NS)
            self.assertCountEqual([(link.get("hreflang"), link.get("href")) for link in links],
                                  seo.alternates(f"/arena/{section}"))
        self.assertCountEqual([url for url in seo.urls([]) if "/arena/" in url], urls)
        self.assertEqual(self.get("/arena/aircraft", "de")[::2], (302, "/de/arena/aircraft?probe=dev"))
        self.assertEqual(self.get("/en/arena/mro/")[::2], (301, "/en/arena/mro?probe=dev"))
        for path in ("/ru/arena/unknown", "/en/arena/mro/overview", "/de/arena/aircraft//"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_arena_airline_cask_comparison_in_initial_html(self):
        reports = (
            "https://investor.ryanair.com/wp-content/uploads/2026/06/20F-Statement-2026.pdf",
            "https://s204.q4cdn.com/169340705/files/doc_news/Final-Results-2026.pdf",
        )
        labels = {
            "ru": ("База расчёта", "CASK с топливом", "CASK без топлива", "Операционные расходы", "По отчёту Wizz Air"),
            "en": ("Calculation basis", "CASK with fuel", "CASK excluding fuel", "Operating expenses", "As reported by Wizz Air"),
            "de": ("Berechnungsbasis", "CASK mit Treibstoff", "CASK ohne Treibstoff", "Betriebliche Aufwendungen", "Laut Wizz Air"),
        }
        for lang, (basis_label, total_label, ex_fuel_label, operating, reported) in labels.items():
            with self.subTest(lang=lang):
                status, body, _ = self.get(f"/{lang}/arena/airlines")
                self.assertEqual(status, 200)
                marker = '<section aria-labelledby="cask-comparison">'
                self.assertIn(marker, body)
                section = ET.fromstring(marker + body.split(marker, 1)[1].split('</section>', 1)[0] + '</section>')
                self.assertEqual([time.get("datetime") for time in section.findall(".//time")],
                                 ["2025-04-01", "2026-03-31"])
                self.assertEqual([cell.text for cell in section.findall(".//thead/tr/th")][1:4],
                                 [basis_label, total_label, ex_fuel_label])
                rendered = []
                for row in section.findall(".//tbody/tr"):
                    basis, total, ex_fuel, report = row.findall("td")
                    rendered.append((row.findtext("th/a"), basis.text, total.text, ex_fuel.text,
                                     report.find("a").get("href")))
                expected = [("Ryanair", operating, "4.70", "2.77", reports[0]),
                            ("Wizz Air", operating, "4.20", "2.87", reports[1]),
                            ("Wizz Air", reported, "4.35", "3.02", reports[1] + "#page=9")]
                if lang != "en":
                    expected = [(name, basis, total.replace(".", ","), ex_fuel.replace(".", ","), report)
                                for name, basis, total, ex_fuel, report in expected]
                self.assertEqual(rendered, expected)
                self.assertIn("194.2" if lang == "en" else "194,2", "".join(section.itertext()))
                self.assertEqual(len(section.findall(".//td[@class='r cask-lower']")), 2)
                self.assertIsNone(section.find(".//tbody/tr[last()]/td[@class='r cask-lower']"))
                self.assertIsNotNone(section.find(f".//a[@href='/{lang}/research/benchmarks-2026-10?probe=dev']"))

    def test_haneda_sapporo_aircraft_comparison_and_repeat_preset(self):
        presets = {"origin": ["HND"], "destination": ["CTS"], "types": ["A21N,B738"],
                   "load_pct": ["82"], "annual_mode": ["passengers"], "annual_pax": ["180000"],
                   "month": ["11"], "age": ["8"]}
        labels = {"ru": "Повторить сравнение", "en": "Repeat comparison", "de": "Vergleich wiederholen"}
        anchor = "hnd-cts-aircraft-comparison"
        for lang, label in labels.items():
            with self.subTest(lang=lang):
                status, body, _ = self.get(f"/{lang}/arena/aircraft")
                self.assertEqual(status, 200)
                marker = f'<section aria-labelledby="{anchor}">'
                section = ET.fromstring(marker + body.split(marker, 1)[1].split("</section>", 1)[0] + "</section>")
                self.assertEqual([link.text for link in section.findall(".//thead//a")],
                                 ["Airbus A321neo", "Boeing 737-800"])
                self.assertEqual(section.find(".//time").get("datetime"), "2026-12-08")
                rows = [[cell.text for cell in row.findall("td")] for row in section.findall(".//tbody/tr")]
                self.assertEqual(rows[3], [seo.num(1000, lang, 0), seo.num(1169, lang, 0)])
                href = section.find(".//a[@class='cta']")
                self.assertEqual(href.text, label)
                link = urlsplit(href.get("href"))
                self.assertEqual(link.path, f"/{lang}/arena")
                self.assertEqual(parse_qs(link.query), {"tab": ["aircraft"], "probe": ["dev"]})
                self.assertEqual(parse_qs(parse_qs(link.fragment)["aircraft"][0]), presets)
                guide = f'/{lang}/arena/aircraft?probe=dev#{anchor}'
                status, route, _ = self.get(f"/{lang}/routes/hnd-cts")
                self.assertEqual(status, 200)
                self.assertIn(f'href="{guide}"', route)
                for icao in ("A21N", "B738", "A320"):
                    aircraft = {"icao": icao, "usable": True}
                    card = seo.type_page(lang, {}, aircraft, [aircraft], probe=True)
                    self.assertEqual(f'href="{guide}"' in card, icao != "A320")

    def test_cask_comparison_link_from_arena_and_benchmarks(self):
        for lang in seo.LANGS:
            with self.subTest(lang=lang):
                link = f"/{lang}/arena/airlines#cask-comparison"
                for path, target in (("/arena", probe_url(link)), ("/research/benchmarks-2026-10", link)):
                    status, body, _ = self.get(f"/{lang}{path}")
                    self.assertEqual(status, 200)
                    self.assertIn(f'href="{target}"', body)

    def test_network_example_is_indexable_and_linked_in_each_language(self):
        urls = {lang: f"{seo.site()}/{lang}/network" for lang in seo.LANGS}
        alternates = [*urls.items(), ("x-default", urls["en"])]
        local_text = {
            "ru": ("Расчёт маршрутной сети авиакомпании", "Ганновер", "Брюссель", "2 574 962"),
            "en": ("Airline route network planner", "Hanover", "Brussels", "2,574,962"),
            "de": ("Streckennetz einer Fluggesellschaft planen", "Hannover", "Brüssel", "2.574.962"),
        }
        llms = self.get("/llms.txt")[1]
        for lang, canonical in urls.items():
            with self.subTest(lang=lang):
                path = f"/{lang}/network"
                status, body, _ = self.get(path)
                self.assertEqual(status, 200)
                head = self.head_of(body)
                self.assertIn(f'<html lang="{lang}">', head)
                self.assertIn(f'<link rel="canonical" href="{canonical}">', head)
                self.assertCountEqual(re.findall(r'hreflang="([^"]+)" href="([^"]+)"', head), alternates)
                self.assertNotIn("noindex", head)
                self.assertIn(f"<h1>{local_text[lang][0]}</h1>", body)
                for token in (*local_text[lang][1:], "FRA", "HAJ", "BRU"):
                    self.assertIn(token, body)
                self.assertIn(f'href="/{lang}/calc?mode=net&amp;probe=dev"', body)
                self.assertIn(f'href="/{lang}/research/network-2026-10"', body)
                self.assertEqual(self.get(f"/{lang}/research/network-2026-10")[0], 200)
                self.assertRegex(body, fr'href="{path}"[^>]*aria-current="page"')
                research = self.get(f"/{lang}/research")[1].partition('</header>')[0]
                self.assertRegex(research, fr'href="{path}"[^>]*>{seo.T[lang]["nav_network"]}</a>')
                self.assertIn(f'href="{path}"', self.get(f"/{lang}/")[1])
                self.assertIn(f'id="networklink" href="{path}"', self.get(f"/{lang}/calc?mode=net")[1])
                status, _, location = self.get(path + "/")
                self.assertEqual((status, location), (301, probe_url(path)))
                self.assertIn(canonical, llms)

        status, _, location = self.get("/network", "de")
        self.assertEqual((status, location), (302, probe_url("/de/network")))
        entries = self.sitemap_entries()
        matches = [entry for entry in entries
                   if entry.findtext("sm:loc", namespaces=SITEMAP_NS) in urls.values()]
        self.assertCountEqual([entry.findtext("sm:loc", namespaces=SITEMAP_NS) for entry in matches], urls.values())
        for entry in matches:
            links = entry.findall("xhtml:link[@rel='alternate']", SITEMAP_NS)
            self.assertCountEqual([(link.get("hreflang"), link.get("href")) for link in links], alternates)
        self.assertCountEqual([url for url in seo.urls([]) if url.endswith("/network")], urls.values())

    def test_frankfurt_fleet_case_links_and_schedule(self):
        from flightcostapp import network_case, pickbase
        for lang in seo.LANGS:
            with self.subTest(lang=lang):
                page = self.get(f"/{lang}/network")[1]
                for mode in ("base", "fleet", "type"):
                    self.assertIn(f"/{lang}/calc?mode=net&amp;pick={mode}&amp;cur=EUR", page)
                for key in network_case.RESULTS:
                    self.assertIn(f"case=fra-3-a320&amp;evidence={key}&amp;probe=dev", page)
                self.assertIn(seo.num(128.8, lang, 1), page)
                self.assertIn(seo.num(27.3, lang, 1), page)
                calc = self.get(f"/{lang}/calc?mode=net&pick=fleet&case=fra-3-a320")[1]
                state = json.loads(re.search(
                    r'id="network-case" data-case="fra-3-a320">(.*?)</script>', calc)[1])
                self.assertEqual((state["fleet"], state["base"], state["ac"]), (3, "FRA", "A320"))
                self.assertEqual((len(state["freqs"]), sum(state["freqs"].values())), (20, 66))
                self.assertEqual(state["util"] * 12, 4000)
                defaults = json.loads(re.search(r"const networkDefaults = (.*?);", calc)[1])
                cfg = pickbase.config("{}")
                self.assertEqual(defaults, {k: cfg[k] for k in ("hours", "reserve")})
                for amount in (126187209, 128762171, 26273978, 27303383, 1029405):
                    self.assertIn(seo.num(amount, lang, 0), page)
                self.assertNotIn("BCN–MAD", page)
                self.assertFalse({"FRA-BOS", "FRA-YUL"}.intersection(state["freqs"]))

    def test_legacy_network_link_keeps_its_original_inputs(self):
        fragment = "#network-example=fra-a320"
        expected = {
            "airports": ["FRA", "BCN", "MAD"], "base": "FRA", "ac": "A320",
            "layout": "own", "seats": 180, "fleet": 2, "util": 200,
            "window_h": 17, "lease_eur": 250_000, "month": 11, "currency": "EUR",
            "lf": 0.8, "fare_conv": 1.25, "fare_mult": 1,
            "freqs": {"FRA-BCN": 7, "FRA-MAD": 7, "BCN-MAD": 0},
            "fares_eur": {"FRA-BCN": 110, "BCN-FRA": 110, "FRA-MAD": 115, "MAD-FRA": 115},
        }
        for lang in seo.LANGS:
            with self.subTest(lang=lang):
                status, network, _ = self.get(f"/{lang}/network")
                self.assertEqual(status, 200)
                self.assertNotIn(fragment, network)
                status, calc, _ = self.get(f"/{lang}/calc?mode=net")
                self.assertEqual(status, 200)
                self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lang}/calc">', calc)
                script = re.search(r'<script type="application/json" id="network-example" '
                                   fr'data-fragment="{fragment}">(.*?)</script>', calc)
                self.assertIsNotNone(script)
                self.assertEqual(json.loads(script[1]), expected)

    def test_route_pilot_pages_are_indexable_and_reproducible(self):
        from html import unescape
        from urllib.parse import parse_qs, urlsplit

        cases = {
            "del-bom": ("VIDP", "VABB", "A20N", "INR"),
            "jfk-ams": ("KJFK", "EHAM", "B789", "USD"),
            "bom-dxb": ("VABB", "OMDB", "B77W", "INR"),
            "hnd-cts": ("RJTT", "RJCC", "A21N", "USD"),
            "jnb-cpt": ("FAOR", "FACT", "B738", "USD"),
        }
        expected_sitemap = {}
        for slug in cases:
            alternates = seo.alternates(f"/routes/{slug}")
            for lang, url in alternates:
                if lang in seo.LANGS:
                    expected_sitemap[url] = alternates

        for lang in seo.LANGS:
            status, calc, _ = self.get(f"/{lang}/calc")
            self.assertEqual(status, 200)
            self.assertIn(f'href="/{lang}/research/fra-bcn-a320"', calc)
            for slug, (origin, destination, aircraft, currency) in cases.items():
                with self.subTest(lang=lang, slug=slug):
                    path = f"/{lang}/routes/{slug}"
                    canonical = f"{seo.site()}{path}"
                    self.assertIn(f'href="{path}"', calc)
                    status, body, _ = self.get(path)
                    self.assertEqual(status, 200)
                    head = self.head_of(body)
                    self.assertIn(f'<html lang="{lang}">', head)
                    self.assertEqual(re.findall(r'rel="canonical" href="([^"]+)"', head), [canonical])
                    self.assertCountEqual(
                        re.findall(r'hreflang="([^"]+)" href="([^"]+)"', head),
                        expected_sitemap[canonical],
                    )
                    self.assertNotIn("noindex", head)
                    self.assertRegex(body, r"<h1\b[^>]*>[^<]+</h1>")
                    main = body.partition("<main>")[2].partition("</main>")[0]
                    currencies = re.findall(r'<button name="cur" value="([A-Z]{3})"', main)
                    self.assertEqual(currencies, list(S.Context.DISPLAY_CURRENCIES))
                    visible = unescape(re.sub(r"<[^>]*>", " ", main))
                    start, end = slug.upper().split("-")
                    self.assertIn(f"{start} → {end}", visible)
                    link = re.search(rf'<a\b[^>]*href="(/{lang}/calc\?[^"]*\bo=[^"]+)"', main)
                    self.assertIsNotNone(link)
                    query = parse_qs(urlsplit(unescape(link[1])).query)
                    self.assertEqual(query, {"o": [origin], "d": [destination], "ac": [aircraft],
                                             "load": ["82"], "month": ["11"], "cur": [currency], "probe": ["dev"]})

        entries = [(entry.findtext("sm:loc", namespaces=SITEMAP_NS), entry)
                   for entry in self.sitemap_entries()]
        routes = [(url, entry) for url, entry in entries if "/routes/" in url]
        self.assertCountEqual([url for url, _ in routes], list(expected_sitemap))
        for url, entry in routes:
            with self.subTest(url=url):
                links = entry.findall("xhtml:link[@rel='alternate']", SITEMAP_NS)
                self.assertCountEqual([(link.get("hreflang"), link.get("href")) for link in links],
                                      expected_sitemap[url])

    def test_route_pilot_rejects_unknown_pairs_and_normalizes_slashes(self):
        for lang in seo.LANGS:
            with self.subTest(lang=lang):
                path = f"/{lang}/routes/del-bom"
                status, _, location = self.get(path + "/?source=test")
                self.assertEqual((status, location), (301, probe_url(path + "?source=test")))
                self.assertEqual(self.get(f"/{lang}/routes/zzz-yyy")[0], 404)

    def test_route_pilot_currency_updates_snapshot_values_and_repeat_link(self):
        path = "/en/routes/del-bom"
        expected = {
            "eur": ("EUR", "18,020", "122", "7,658", None),
            "USD": ("USD", "19,510", "132", "8,291", "ECB rate on December 3, 2026"),
            "RUB": ("RUB", "1,620,517", "10,949", "688,687", "Bank of Russia rate on December 4, 2026"),
            "INR": ("INR", "1,813,936", "12,256", "770,886", "ECB rate on December 3, 2026"),
            "CNY": ("CNY", "129,913", "878", "55,210", "ECB rate on December 3, 2026"),
            "invalid": ("INR", "1,813,936", "12,256", "770,886", "ECB rate on December 3, 2026"),
        }
        for requested, (currency, total, fare, fuel, quote) in expected.items():
            with self.subTest(currency=requested):
                status, body, _ = self.get(f"{path}?cur={requested}")
                self.assertEqual(status, 200)
                self.assertIn(f'<link rel="canonical" href="{seo.site()}{path}">', self.head_of(body))
                self.assertIn(f'value="{currency}" type="submit" aria-pressed="true"', body)
                self.assertIn('<input type="hidden" name="probe" value="dev">', body)
                self.assertIn(f"<b>{total} {currency}</b>", body)
                self.assertIn(f"<b>{fare} {currency}</b>", body)
                self.assertIn(f'<th scope="col">{currency}</th>', body)
                self.assertIn(f'<td class="r">{fuel}</td>', body)
                self.assertIn(f"&amp;cur={currency}&amp;probe=dev", body)
                if currency != "INR":
                    self.assertIn(f'href="/de/routes/del-bom?cur={currency}&amp;probe=dev" hreflang="de"', body)
                if quote:
                    self.assertIn(quote, body)
                else:
                    self.assertNotIn("1 EUR =", body)

    def test_head(self):
        """Роботы превью спрашивают HEAD: тот же код и заголовки, без тела."""
        for path in ("/", "/en/", "/en/type/A320", "/og.png"):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("HEAD", probe_url(path))
            r = c.getresponse()
            self.assertEqual(r.status, 200, path)
            self.assertGreater(int(r.getheader("Content-Length")), 0)
            self.assertEqual(r.read(), b"")
            c.close()
        self.assertEqual(self.get("/en/")[0], 200, "после HEAD соединения и GET в порядке")

    def test_root(self):
        st, body, _ = self.get("/", "de-DE,de")
        self.assertEqual(st, 200)
        # одна каноническая версия на язык: «/» не спорит с «/de/» за место в индексе
        self.assertIn(f'<link rel="canonical" href="{seo.site()}/de/">', self.head_of(body))
        self.assertIn(f'hreflang="x-default" href="{seo.site()}/en/"', self.head_of(body))
        self.assertIn('<html lang="de">', body)
        st, body, _ = self.get("/")
        self.assertIn(f'<link rel="canonical" href="{seo.site()}/en/">', self.head_of(body))
        self.assertNotIn("I18N", body)
        # ссылки промо и закладки с параметрами — сразу калькулятор
        st, body, _ = self.get("/?o=UUEE&d=EDDF&ac=A320")
        self.assertEqual(st, 200)
        self.assertIn("const I18N", body)

    def test_about_redirect_by_language(self):
        self.assertEqual(self.get("/about", "de-DE,de;q=0.9", probe=False)[2], "/de/about")
        self.assertEqual(self.get("/types", "fr-FR", probe=False)[2], "/en/types")
        st, body, _ = self.get("/ru/about")
        self.assertEqual(st, 200)
        faq = [json.loads(m) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', body)]
        self.assertIn("FAQPage", [x["@type"] for x in faq])

    def test_public_contact_email(self):
        email = S._legal_values()["email"]
        link = f'<a href="mailto:{email}">{email}</a>'
        for lang, heading in (("ru", "Связаться со мной"), ("en", "Contact me"), ("de", "Kontakt")):
            with self.subTest(lang=lang):
                st, body, _ = self.get(f"/{lang}/about")
                self.assertEqual(st, 200)
                self.assertIn(f'<section id="contact"><h2>{heading}</h2>', body)
                self.assertIn(link, body)
        for path in ("/impressum", "/datenschutz"):
            with self.subTest(path=path):
                st, body, _ = self.get(path)
                self.assertEqual(st, 200)
                self.assertEqual(body.count(link), 3)

    def test_type_pages(self):
        st, body, _ = self.get("/en/type/A320")
        self.assertEqual(st, 200)
        self.assertIn("<h1>Airbus A320", body)
        self.assertIn('href="/en/calc?o=EDDF&amp;d=LEBL&amp;ac=A320"', body)
        self.assertIn("78.0", body)
        st, body, _ = self.get("/de/type/A320")
        self.assertIn("78,0", body)
        self.assertEqual(self.get("/en/type/a320")[2], "/en/type/A320")
        self.assertEqual(self.get("/en/type/ZZZZ")[0], 404)
        # тип без кода ИКАО (USER:) страницы не получает
        self.assertEqual(self.get("/en/type/Z4")[0], 404)

    def test_no_cyrillic_on_foreign_type_pages(self):
        for lg in ("en", "de"):
            st, body, _ = self.get(f"/{lg}/type/MS21")
            self.assertEqual(st, 200)
            main = body.split("<main>", 1)[1].split("</main>", 1)[0]
            self.assertFalse(CYR.search(main), CYR.findall(main)[:5])
            self.assertIn("Yakovlev MC-21", main)
            self.assertIn("yakovlev.ru", main)
        st, body, _ = self.get("/ru/type/MS21")
        self.assertIn("Яковлев МС-21", body)
        # текстовое значение паспорта переносится, а не выдавливает таблицу вправо
        self.assertIn("<td class='r tx'>2× ПД-14</td>", body)
        self.assertIn('<table class=spec>', body)

    def test_type_page_offers_own_variant(self):
        """Решение 231: со страницы типа — свой вариант (копия с правкой)
        и черновик со свободным ключом, с якорем рейсом у типа каталога."""
        st, body, _ = self.get("/ru/type/MS21")
        if 'id="edopen"' not in body:
            self.skipTest("MS21 в этом хранилище не считается — кнопки нет")
        self.assertIn('id="edcfg"', body)
        st, body, _ = self.get("/api/aircraft/draft?icao=MS21")
        self.assertEqual(st, 200)
        import json
        d = json.loads(body)
        self.assertTrue(d["icao"].startswith("USER:MS21-MY"))
        b = d.get("burn")
        if b is not None:      # без физики и аналога копия честно без расхода
            self.assertTrue(b.get("same_engine") or b.get("anchor_trip_kg") or b.get("anchor_kg_per_h"),
                            "копия без калибровки расхода")

    def check_guide_workbook(self, path, plan):
        from openpyxl import load_workbook
        from flightcostapp import network_guide_xlsx
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", probe_url(path))
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), network_guide_xlsx.CONTENT_TYPE)
            self.assertIn("attachment;", response.getheader("Content-Disposition"))
            self.assertEqual(response.getheader("X-Robots-Tag"), "noindex")
            raw = response.read()
        finally:
            conn.close()
        snapshot = ROOT / "research" / seo.NETWORK_GUIDE / "out" / "case.json"
        numbers = json.loads(snapshot.read_text(encoding="utf-8"))["market" if plan == 1 else "economic"]
        with contextlib.closing(load_workbook(io.BytesIO(raw), read_only=True)) as book:
            self.assertEqual(len(book.sheetnames), 9)
            summary, inputs = book.worksheets[:2]
            self.assertEqual(inputs["C7"].value, 4000)
            self.assertEqual(inputs["C8"].value, .1)
            self.assertEqual(summary["C22"].value, "=C20-C21")
            for address, field in (("D10", "f"), ("D11", "h"), ("D22", "v"), ("D24", "stressV")):
                self.assertAlmostEqual(summary[address].value, numbers[field], places=4)
            self.assertEqual({row[1]: row[2] for row in inputs.iter_rows(min_row=25, max_row=44, values_only=True)},
                             {"FRA-" + k: line["f"] for k, line in numbers["lines"].items()})

    def test_network_guide_publication(self):
        from flightcostapp import research
        slug = seo.NETWORK_GUIDE
        doc = yaml.safe_load(research.INDEX.read_text(encoding="utf-8"))
        entry = next(item for item in doc["items"] if item["slug"] == slug)
        with tempfile.TemporaryDirectory() as tmp:
            index = pathlib.Path(tmp) / "index.yaml"
            for draft in (True, False):
                entry["draft"] = draft
                index.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
                with mock.patch.object(research, "INDEX", index):
                    for body in (seo.sitemap([]), seo.llms([]), research.feed()):
                        self.assertEqual(slug in body, not draft)
                    for lang in seo.LANGS:
                        path = f"/{lang}/research/{slug}"
                        status, html, _ = self.get(path)
                        self.assertEqual(status, 404 if draft else 200)
                        self.assertEqual(path in self.get(f"/{lang}/network")[1], not draft)
                        if draft:
                            self.assertEqual(self.get(path + "/plan-1.xlsx")[0], 404)
                            continue
                        self.assertEqual(self.get(path + "/plan-3.xlsx")[0], 404)
                        for plan in (1, 2):
                            link = f"{path}/plan-{plan}.xlsx"
                            self.assertIn(f'href="{link}"', html)
                            self.check_guide_workbook(link, plan)
                        canonical = seo.site() + path
                        self.assertEqual(html.count('rel="canonical"'), 1)
                        self.assertIn(f'rel="canonical" href="{canonical}"', html)
                        self.assertEqual(html.count('name="description"'), 1)
                        payload = re.search(r'<script type="application/ld\+json">(.*?)</script>', html)
                        article, crumbs = json.loads(payload[1])
                        self.assertEqual(article["inLanguage"], lang)
                        self.assertEqual(article["headline"], entry["title"][lang])
                        self.assertEqual(article["mainEntityOfPage"], canonical)
                        self.assertEqual(crumbs["itemListElement"][-1]["item"], canonical)
                        self.assertEqual(article["image"], seo.site() + entry["og_image"][lang])
                        self.assertEqual(self.get(entry["og_image"][lang])[0], 200)
                        for section in ("schedule", "connections", "slots", "costs", "frankfurt", "calculator"):
                            self.assertIn(f'href="#{section}"', html)
                            self.assertEqual(html.count(f'id="{section}"'), 1)

    def test_research_pages(self):
        """Решение 233: лента исследований, отчёт с шапкой сайта, Atom, sitemap."""
        from flightcostapp.research import items
        its = items()
        self.assertTrue(its, "в research/index.yaml нет опубликованных отчётов")
        slug = its[0]["slug"]
        for lg in ("ru", "en", "de"):
            st, body, _ = self.get(f"/{lg}/research")
            self.assertEqual(st, 200)
            self.assertIn(f'href="/{lg}/research/{slug}"', body)
            st, body, _ = self.get(f"/{lg}/research/{slug}")
            self.assertEqual(st, 200)
            self.assertIn('class="sh"', body, "шапка сайта на странице отчёта")
            self.assertIn(f'rel="canonical" href="', body)
            self.assertEqual(body.count('rel="icon"'), 3)
        self.assertEqual(self.get("/ru/research/nope")[0], 404)
        self.assertEqual(self.get("/ru/research/..%2Fetc")[0], 404)
        st, body, _ = self.get("/research/feed.xml")
        self.assertEqual(st, 200)
        self.assertIn("<feed", body)
        st, body, _ = self.get("/sitemap.xml")
        self.assertIn(f"/ru/research/{slug}", body)
        st, body, _ = self.get("/ru/")
        self.assertIn(f"/ru/research/{slug}", body, "свежее исследование на главной")

    def test_research_translations(self):
        """Статья на языке страницы, если перевод есть (report.<язык>.html), и переключатель валюты."""
        from flightcostapp.research import find
        it = find("toir")
        self.assertEqual(it["langs"], ["ru", "en", "de"])
        for lg, word in (("ru", "ТОиР"), ("en", "Aircraft maintenance"), ("de", "Flugzeugwartung")):
            st, body, _ = self.get(f"/{lg}/research/toir")
            self.assertEqual(st, 200)
            self.assertIn(f'<html lang="{lg}"', body)
            self.assertIn(word, body)
            self.assertIn('class="curbar"', body)
            self.assertIn('class="mny"', body)
        body = self.get("/en/research")[1]
        card = body[body.index('href="/en/research/toir"'):].split("</a>")[0]
        self.assertNotIn("report in Russian", card)

    def test_cost_topics_link_between_research_and_aircraft_cards(self):
        from flightcostapp import research

        topics = ("aircraft-prices-2026-11", "toir")
        names = {"A20N": "Airbus A320neo", "A21N": "Airbus A321neo", "AT76": "ATR 72-600"}
        for lang in seo.LANGS:
            for slug in topics:
                with self.subTest(lang=lang, slug=slug):
                    it = research.find(slug)
                    page = research.report_page(lang, it)
                    self.assertTrue(research.sitemap_ready(it))
                    for tag in ("<title>", 'rel="canonical"', 'name="description"'):
                        self.assertEqual(self.head_of(page).count(tag), 1)
                    for code in names:
                        self.assertRegex(page, fr'href="(?:https://flightcost\.app)?/{lang}/type/{code}"')
            for code, name in names.items():
                with self.subTest(lang=lang, code=code):
                    aircraft = {"icao": code, "name": name, "usable": True}
                    with mock.patch.object(seo, "_form41_report_year", return_value=2025):
                        page = seo.type_page(lang, {}, aircraft, [aircraft])
                    key = "dated_lease_title" if code == "AT76" else "cost_type_title"
                    title = seo.T[lang][key].format(name=name, icao=code)
                    self.assertIn(f"<title>{seo.esc(title)}</title>", self.head_of(page))
                    for slug in topics:
                        self.assertIn(f'href="/{lang}/research/{slug}"', page)
                    if code == "AT76":
                        self.assertIn("2019-12", self.head_of(page))

    def test_cost_benchmarks_are_visible_in_localised_research_html(self):
        lease_periods = {
            "ru": ("I квартал 2026", "декабрь 2019", " "),
            "en": ("Q1 2026", "December 2019", ","),
            "de": ("1. Quartal 2026", "Dezember 2019", "."),
        }
        links = self.get("/llms.txt")[1]
        for lang, (quarter, month, group) in lease_periods.items():
            lease_path = f"/{lang}/research/aircraft-prices-2026-11"
            mro_path = f"/{lang}/research/toir"
            for path, anchor in ((lease_path, "fca-seo-answer"), (mro_path, "form41-benchmarks")):
                with self.subTest(path=path):
                    status, page, _ = self.get(path)
                    self.assertEqual(status, 200)
                    start = page.index(f'<section id="{anchor}"')
                    block = ET.fromstring(page[start:page.index("</section>", start) + len("</section>")])
                    self.assertIn(f"{seo.site()}{path}#{anchor}", links)
                    self.assertNotIn("data-nosnippet", ET.tostring(block, encoding="unicode"))
                    rows = [[" ".join("".join(cell.itertext()).split()) for cell in row]
                            for row in block.findall(".//tbody/tr")]
                    refs = [a.attrib["href"] for a in block.findall(".//a")]
                    if path == lease_path:
                        self.assertEqual([row[1:3] for row in rows], [
                            [f"395{group}000–424{group}000", quarter],
                            [f"456{group}000–488{group}000", quarter],
                            [f"≈ 180{group}000", month],
                        ])
                        self.assertEqual([row[3].split(",")[0] for row in rows], ["IBA / ICLG", "IBA / ICLG", "TrueNoord"])
                        self.assertIn(f"{mro_path}#form41-benchmarks", refs)
                        self.assertTrue(any(url.endswith("Large_Turboprop_Report.pdf#page=10") for url in refs))
                    else:
                        self.assertIn("2025", "".join(block.itertext()))
                        self.assertEqual(rows, [
                            ["Airbus A320neo", "402", "559", "2", f"456{group}412"],
                            ["Airbus A321neo", "825", f"1{group}190", "7", f"1{group}347{group}771"],
                        ])
                        self.assertIn(f"{lease_path}#fca-seo-answer", refs)
                        sources = {a.text for a in block.findall(".//a") if a.attrib["href"].startswith(
                            "https://www.transtats.bts.gov/")}
                        self.assertEqual(sources, {"BTS Form 41 Schedule P-5.2", "Schedule T-2"})

    def test_demand_series_publication(self):
        """The published series has public pages, unique covers and unlisted placeholders."""
        intro = "demand-series-intro-2026-11"
        first = "demand-series-01-2026-11"
        second = "demand-series-02-2026-11"
        sixth = "demand-series-06-2026-11"
        seventh = "demand-series-07-2026-11"
        eighth = "demand-series-08-2026-11"
        ninth = "demand-series-09-2026-11"
        tenth = "demand-series-10-2026-11"
        survey_waves = f"/research/assets/{ninth}/pnad-survey-waves.csv"
        horizon_scores = f"/research/assets/{tenth}/income-horizons-scores.csv"
        published = [f"demand-series-{number:02d}-2026-11" for number in range(10, 0, -1)] + [intro]
        planned = [f"demand-series-{number:02d}-2026-11" for number in range(11, 19)]
        planned.append("demand-series-results-2026-11")
        for path in ("/ru/research", "/research/feed.xml", "/sitemap.xml"):
            status, body, _ = self.get(path)
            self.assertEqual(status, 200)
            for slug in published:
                self.assertIn(f"/ru/research/{slug}", body)
            for slug in planned:
                self.assertNotIn(f"/ru/research/{slug}", body)

        for slug in (intro, first):
            path = f"/ru/research/{slug}"
            status, body, _ = self.get(path)
            self.assertEqual(status, 200)
            self.assertEqual(body.count('class="sh"'), 1)
            self.assertLess(body.index('href="/ui.css"'), body.index(seo.STYLE))
            self.assertEqual(body.count('rel="canonical"'), 1)
            image = f"/research/assets/{slug}/cover.jpg"
            self.assertIn(f'<meta property="og:image" content="{seo.site()}{image}">', body)
            self.assertEqual(body.count('property="og:image"'), 1)
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)) as c:
                c.request("GET", probe_url(image))
                response = c.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "image/jpeg")
                self.assertTrue(response.read().startswith(b"\xff\xd8\xff"))

        for lang, title in (("ru", "№ 2 · От демографии к спросу"), ("en", "No. 2 · From demography to demand"),
                            ("de", "Nr. 2 · Von der Demografie zur Nachfrage")):
            with self.subTest(lang=lang):
                path = f"/{lang}/research/{second}"
                status, body, _ = self.get(path)
                self.assertEqual(status, 200)
                self.assertIn(f'<h1>{title}</h1>', body)
                self.assertIn(f'<link rel="canonical" href="{seo.site()}{path}">', body)
                self.assertEqual(body.count('class="sh"'), 1)
                self.assertNotIn('name="robots" content="noindex', body)
                self.assertIn(f'href="/{lang}/research/{first}"', body)
                status, previous, _ = self.get(f"/{lang}/research/{first}")
                self.assertEqual(status, 200)
                teaser = previous.split('<p class="next-tease">', 1)[1].split('</p>', 1)[0]
                self.assertIn(f'href="{path}"', teaser)

        for lang, prefix in (("ru", "№"), ("en", "No."), ("de", "Nr.")):
            for number in range(1, 11):
                slug = f"demand-series-{number:02d}-2026-11"
                with self.subTest(lang=lang, chapter=number):
                    status, article, _ = self.get(f"/{lang}/research/{slug}")
                    self.assertEqual(status, 200)
                    self.assertRegex(article, fr"<h1\b[^>]*>{re.escape(prefix)} {number} · ")
                    self.assertNotIn('name="robots" content="noindex', article)
                    if number < 10:
                        next_slug = f"demand-series-{number + 1:02d}-2026-11"
                        self.assertIn(f'href="/{lang}/research/{next_slug}"', article)
                    if number >= 6:
                        self.assertNotIn("/series-review/", article)
                        self.assertNotIn("/research/demand-series-tickets-", article)
                    if number == 6:
                        self.assertIn(f'href="/{lang}/research/demand-series-05-2026-11"', article)
                        self.assertIn(f'href="/research/assets/{slug}/holdout-by-scale.csv"', article)
                        self.assertEqual(len(re.findall(r'id="source-\d+"', article)), 26)
                    if number == 7:
                        self.assertIn(f'href="/{lang}/research/{sixth}"', article)
                        self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lang}/research/{seventh}">', article)
                        self.assertIn(f'href="/research/assets/{seventh}/income-and-trips.csv"', article)
                        self.assertIn('<caption>2019</caption>', article)
                        self.assertIn('<caption>2024</caption>', article)
                    if number == 8:
                        self.assertIn(f'href="/{lang}/research/{seventh}"', article)
                        self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lang}/research/{eighth}">', article)
                        self.assertIn(f'href="/research/assets/{eighth}/fare-scenario.csv"', article)
                        self.assertIn('id="latam-scenario-fare" type="range"', article)
                        self.assertEqual(len(re.findall(r'id="source-\d+"', article)), 15)
                    if number == 9:
                        self.assertIn(f'href="/{lang}/research/{eighth}"', article)
                        self.assertIn(f'class="series-forward" href="/{lang}/research/{tenth}"', article)
                        self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lang}/research/{ninth}">', article)
                        self.assertIn(f'href="{survey_waves}"', article)
                        self.assertIn('id="chart-1"', article)
                        self.assertEqual(article.count('class="cards series-data-table"'), 2)
                        self.assertEqual(len(re.findall(r'id="source-\d+"', article)), 28)
                    if number == 10:
                        self.assertIn(f'href="/{lang}/research/{ninth}"', article)
                        self.assertNotIn(f'href="/{lang}/research/{planned[0]}"', article)
                        self.assertIn(f'<link rel="canonical" href="{seo.site()}/{lang}/research/{tenth}">', article)
                        self.assertIn(f'href="{horizon_scores}"', article)
                        for chart in (1, 2):
                            self.assertIn(f'id="chart-{chart}"', article)
                            self.assertIn(f'download="flightcost-10-chart-{chart}.csv"', article)
                        self.assertEqual(article.count('class="cards series-data-table"'), 1)
                        self.assertEqual(len(re.findall(r'id="source-\d+"', article)), 22)

        status, body, _ = self.get(f"/research/assets/{first}/historical-2010-2024.csv")
        self.assertEqual(status, 200)
        self.assertIn("icao_passengers_billion", body)
        status, body, _ = self.get(f"/research/assets/{sixth}/holdout-by-scale.csv")
        self.assertEqual(status, 200)
        self.assertIn("weighted_forecast_wape_pct", body)
        status, body, _ = self.get(f"/research/assets/{seventh}/income-and-trips.csv")
        self.assertEqual(status, 200)
        self.assertIn("trips_per_resident_3_months,annualized_trips_per_resident", body)
        self.assertEqual(len(body.splitlines()), 17)
        status, body, _ = self.get(f"/research/assets/{eighth}/fare-scenario.csv")
        self.assertEqual(status, 200)
        self.assertIn("latam_fare_usd,tam_share,dal_share,aal_share", body)
        self.assertEqual(len(body.splitlines()), 254)
        status, body, _ = self.get(survey_waves)
        self.assertEqual(status, 200)
        rows = body.splitlines()
        self.assertEqual(len(rows), 6)
        self.assertIn("weighted_travellers,weighted_person_trips,travellers_pct", rows[0])
        status, body, _ = self.get(horizon_scores)
        self.assertEqual(status, 200)
        self.assertIn("world,10,All,1904,118.0", body)
        entries = self.sitemap_entries()
        self.assert_sitemap_has_release(entries, seventh, ready=True)
        self.assert_sitemap_has_release(entries, eighth, ready=True)
        self.assert_sitemap_has_release(entries, ninth, ready=True)
        self.assert_sitemap_has_release(entries, tenth, ready=True)
        self.assert_sitemap_has_release(entries, planned[0], ready=False)
        for slug in planned:
            status, body, _ = self.get(f"/ru/research/{slug}")
            self.assertEqual(status, 200)
            self.assertIn('name="robots" content="noindex"', body)
            self.assertIn("Статья запланирована к релизу", body)
            self.assertNotIn("{{title}}", body)
            self.assertIn(f'href="/ru/research/{intro}"', body)

        status, body, _ = self.get(f"/en/research/{planned[0]}")
        self.assertEqual(status, 200)
        self.assertIn('lang="en"', body)
        self.assertIn("Article planned for release", body)
        status, body, _ = self.get(f"/de/research/{planned[0]}")
        self.assertEqual(status, 200)
        self.assertIn('lang="de"', body)
        self.assertIn("Artikel zur Veröffentlichung vorgesehen", body)

    def test_research_catalogue_links_articles_from_newest_to_oldest(self):
        forecast = [f"demand-series-{number:02d}-2026-11" for number in range(10, 0, -1)]
        forecast.append("demand-series-intro-2026-11")
        sample = {"flight-economics": "fra-bcn-a320", "aircraft": "aircraft-prices-2026-11",
                  "routes": "network-2026-10", "validation": "verify-2026-11"}
        for lang in seo.LANGS:
            with self.subTest(lang=lang):
                status, page, _ = self.get(f"/{lang}/research")
                self.assertEqual(status, 200)
                self.assertIn('<nav class="rtopics"', page)
                self.assertIn('href="/research-catalogue.css"', page)
                self.assertIn('src="/research-catalogue.js"', page)
                headlines = page.split('<ol class="research-headlines">', 1)[1].split("</ol>", 1)[0]
                rows = re.findall(fr'<li data-topic="([^"]+)"[^>]*>'
                                  fr'<a class="research-headline" href="/{lang}/research/([^"]+)"[^>]*>'
                                  r'<span>.*?</span><time datetime="([^"]+)"', headlines)
                self.assertEqual(len(rows), headlines.count("<li "))
                dates = [d for _, _, d in rows]
                self.assertEqual(dates, sorted(dates, reverse=True))
                preview = page.split('id="research-preview"', 1)[1].split("</article>", 1)[0]
                self.assertIn(f'href="/{lang}/research/{rows[0][1]}"', preview)
                for key in ("forecast-series", *sample):
                    self.assertIn(f'href="#topic-{key}"', page)
                    self.assertIn(f'id="topic-{key}"', headlines)
                    slugs = [slug for topic, slug, _ in rows if topic == key]
                    if key == "forecast-series":
                        self.assertEqual(slugs, forecast)
                    else:
                        self.assertIn(sample[key], slugs)

    def test_withdrawn_demand_releases_stay_unavailable_with_legacy_overlay(self):
        from flightcostapp import research

        with tempfile.TemporaryDirectory() as tmp:
            overlay = pathlib.Path(tmp)
            index = yaml.safe_load(research.INDEX.read_text(encoding="utf-8"))
            index["items"] = [item for item in index["items"] if item["slug"] not in WITHDRAWN_DEMAND_RELEASES]
            withdrawn_index = overlay / "index.yaml"
            withdrawn_index.write_text(yaml.safe_dump(index, allow_unicode=True), encoding="utf-8")
            # Exercise the withdrawn articles, the canonical public edition and the next placeholder.
            for number in range(2, 9):
                folder = overlay / f"{number:02d}"
                folder.mkdir()
                (folder / "article.json").write_text(json.dumps({
                    "article": number, "date": "2026-11-18", "title": f"Статья №{number}",
                    "lede": "Ретроспектива пассажиропотока",
                }), encoding="utf-8")
                (folder / "report.html").write_text(
                    '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
                    '<meta name="robots" content="noindex"><title>Пассажиропоток</title></head>'
                    f'<body><main>Архивная редакция №{number}</main></body></html>', encoding="utf-8")
                (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff")

            for location in ("", str(overlay)):
                with (mock.patch.object(research, "INDEX", withdrawn_index),
                      mock.patch.dict(os.environ, {"FCA_EDITORIAL_PUBLISHED": location})):
                    entries = self.sitemap_entries()
                    self.assert_sitemap_has_release(entries, "demand-series-01-2026-11", ready=True)
                    for slug in WITHDRAWN_DEMAND_RELEASES:
                        with self.subTest(slug=slug, legacy_overlay=bool(location)):
                            self.assert_sitemap_has_release(entries, slug, ready=False)
                            self.assertEqual(self.get(f"/research/assets/{slug}/cover.jpg")[0], 404)
                        for lang in seo.LANGS:
                            with self.subTest(slug=slug, lang=lang, legacy_overlay=bool(location)):
                                self.assertEqual(self.get(f"/{lang}/research/{slug}")[0], 404)

                    for path in ("/research/feed.xml", *(f"/{lang}/research" for lang in seo.LANGS)):
                        with self.subTest(path=path, legacy_overlay=bool(location)):
                            status, body, _ = self.get(path)
                            self.assertEqual(status, 200)
                            for slug in WITHDRAWN_DEMAND_RELEASES:
                                self.assertNotIn(slug, body)

                    if location:
                        status, body, _ = self.get("/ru/research/demand-series-05-2026-11")
                        self.assertEqual(status, 200)
                        self.assertNotIn("Архивная редакция №5", body)
                        status, body, _ = self.get("/ru/research/demand-series-06-2026-11")
                        self.assertEqual(status, 200)
                        self.assertIn("№ 6 · Как сверять прогноз после шока", body)
                        self.assertNotIn("Архивная редакция №6", body)
                        status, body, _ = self.get("/ru/research/demand-series-07-2026-11")
                        self.assertEqual(status, 200)
                        self.assertIn("№ 7 · Как доход связан с возможностью полететь", body)
                        self.assertNotIn("Архивная редакция №7", body)
                        status, body, _ = self.get("/ru/research/demand-series-08-2026-11")
                        self.assertEqual(status, 200)
                        self.assertIn("№ 8 · Как авиакомпания управляет ценой билета", body)
                        self.assertNotIn("Архивная редакция №8", body)

    def test_sitemap_requires_an_indexable_trilingual_research_release(self):
        from flightcostapp import research

        slugs = ("sample-research-missing-german", "sample-research-wrong-language", "sample-research-noindex")
        passages = {"ru": "Изменения пассажирского спроса", "en": "Changes in passenger demand",
                    "de": "Veränderungen der Passagiernachfrage"}

        def write_report(path, lang, head_tags=""):
            path.write_text(
                f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
                f'<title>{passages[lang]}</title>{head_tags}</head>'
                f'<body><main>{passages[lang]}</main></body></html>', encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            index = root / "index.yaml"
            items = []
            for slug in slugs:
                folder = root / slug
                folder.mkdir()
                report = folder / "report.html"
                items.append({
                    "slug": slug, "date": "2026-11-18", "lang": "ru",
                    "report": str(report.relative_to(root)), "site_chrome": True,
                    "title": passages, "lede": passages,
                })
                write_report(report, "ru")
                # Published reports can embed fonts larger than several HTMLParser chunks.
                font_style = "<style>/*" + "a" * (5 * research.HEAD_CHUNK) + "*/</style>" if slug == slugs[0] else ""
                write_report(folder / "report.en.html", "en", font_style)
            index.write_text(json.dumps({"items": items}), encoding="utf-8")
            german = [(root / item["report"]).with_name("report.de.html") for item in items]
            write_report(german[1], "ru")
            robots = '<meta content="nofollow, NOINDEX" name="robots">'
            write_report(german[2], "de", robots)

            with mock.patch.multiple(research, ROOT=root, INDEX=index):
                entries = self.sitemap_entries()
                for slug, fallback in zip(slugs, ("ru", "ru", "de")):
                    with self.subTest(slug=slug):
                        self.assert_sitemap_has_release(entries, slug, ready=False)
                    for lang, content_lang in (("ru", "ru"), ("en", "en"), ("de", fallback)):
                        with self.subTest(slug=slug, lang=lang):
                            status, body, _ = self.get(f"/{lang}/research/{slug}")
                            self.assertEqual(status, 200)
                            self.assertIn(f"<main>{passages[content_lang]}</main>", body)
                            if slug == slugs[2] and lang == "de":
                                self.assertIn(robots, self.head_of(body))

                for report in german:
                    write_report(report, "de")
                entries = self.sitemap_entries()
                for slug in slugs:
                    with self.subTest(slug=slug, ready=True):
                        self.assert_sitemap_has_release(entries, slug, ready=True)
                    for lang, passage in passages.items():
                        with self.subTest(slug=slug, lang=lang, ready=True):
                            status, body, _ = self.get(f"/{lang}/research/{slug}")
                            self.assertEqual(status, 200)
                            self.assertIn(f'<html lang="{lang}">', body)
                            self.assertNotIn(robots, self.head_of(body))
                            self.assertIn(f"<main>{passage}</main>", body)

    def test_aircraft_prices_research_head_has_unique_metadata_and_keeps_structured_data(self):
        class ArticleMetadata(HTMLParser):
            def __init__(self):
                super().__init__()
                self.canonicals = []
                self.alternates = []
                self.descriptions = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "link":
                    rel = (attrs.get("rel") or "").lower().split()
                    if "canonical" in rel:
                        self.canonicals.append(attrs.get("href"))
                    if "alternate" in rel and "hreflang" in attrs:
                        self.alternates.append((attrs["hreflang"], attrs.get("href")))
                if tag == "meta" and (attrs.get("name") or "").lower() == "description":
                    self.descriptions.append(attrs.get("content"))

        slug = "aircraft-prices-2026-11"
        site = "https://flightcost.app"
        expected_alternates = [(lang, f"{site}/{lang}/research/{slug}") for lang in ("ru", "en", "de")]
        expected_alternates.append(("x-default", f"{site}/en/research/{slug}"))
        with mock.patch.dict(os.environ, {"FCA_SITE_URL": site}):
            for lang in ("ru", "en", "de"):
                with self.subTest(lang=lang):
                    path = f"/{lang}/research/{slug}"
                    status, body, _ = self.get(path)
                    self.assertEqual(status, 200)
                    head = self.head_of(body)
                    metadata = ArticleMetadata()
                    metadata.feed(head)
                    url = f"{site}{path}"
                    self.assertEqual(metadata.canonicals, [url])
                    self.assertCountEqual(metadata.alternates, expected_alternates)
                    schema = [json.loads(raw) for raw in re.findall(
                        r'<script type="application/ld\+json">(.*?)</script>', head, re.S)]
                    articles = [node for node in schema if node.get("@type") == "Article"]
                    self.assertEqual(len(articles), 1)
                    self.assertEqual(articles[0]["inLanguage"], lang)
                    self.assertEqual(articles[0]["mainEntityOfPage"]["@id"], url)
                    self.assertEqual(metadata.descriptions, [articles[0]["description"]])
                    breadcrumbs = [node for node in schema if node.get("@type") == "BreadcrumbList"]
                    self.assertEqual(len(breadcrumbs), 1)
                    self.assertEqual(breadcrumbs[0]["itemListElement"][-1]["item"], url)

    def test_demand_series_has_full_translations_and_local_navigation(self):
        from flightcostapp import research

        class Reader(HTMLParser):
            def __init__(self):
                super().__init__()
                self.hidden = 0
                self.text = []

            def handle_starttag(self, tag, attrs):
                if tag in ("style", "script"):
                    self.hidden += 1
                if not self.hidden:
                    self.text.extend(value for key, value in attrs
                                     if key in ("alt", "title", "aria-label") and value)

            def handle_endtag(self, tag):
                if tag in ("style", "script"):
                    self.hidden -= 1

            def handle_data(self, data):
                if not self.hidden:
                    self.text.append(data)

        slugs = ("demand-series-intro-2026-11", "demand-series-01-2026-11")
        for slug in slugs:
            item = research.find(slug)
            self.assertEqual(set(item["langs"]), {"ru", "en", "de"})
            for lang in seo.LANGS:
                with self.subTest(slug=slug, lang=lang):
                    status, body, _ = self.get(f"/{lang}/research/{slug}")
                    self.assertEqual(status, 200)
                    self.assertIn(f'<html lang="{lang}"', body)
                    self.assertIn(f'<title>{seo.esc(item["title"][lang])}</title>', body)
                    self.assertIn(f'href="{seo.site()}/{lang}/research/{slug}"', body)
                    main = body.split("<main", 1)[1].split("</main>", 1)[0]
                    if lang != "ru":
                        parser = Reader()
                        parser.feed(body)
                        self.assertIsNone(CYR.search(" ".join(parser.text)))
                        self.assertNotIn('/ru/research/demand-series-', main)
                    self.assertNotIn("/research/demand-series-06-2026-11", main)
                    other = slugs[1] if slug == slugs[0] else slugs[0]
                    self.assertIn(f'/{lang}/research/{other}', main)
                    if slug == slugs[1]:
                        self.assertIn('class="factors-report"', body)
                    else:
                        self.assertIn('data-backtest="all"', body)
                        self.assertIn(f"/{lang}/research/demand-series-05-2026-11", main)
                        if lang != "ru":
                            self.assertNotIn("Целевые годы", body)

    def test_research_assets_only_serve_listed_public_files(self):
        from flightcostapp import research

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            index = root / "index.yaml"
            report = root / "report.html"
            report.write_text("<html>test</html>", encoding="utf-8")
            for name in ("listed.csv", "unlisted.csv", "private.py"):
                (root / name).write_text("test", encoding="utf-8")
            (root / "symlink.csv").symlink_to(root / "private.py")
            index.write_text(json.dumps({"items": [
                {"slug": "public", "report": report.name,
                 "assets": ["listed.csv", "private.py", "symlink.csv"]},
                {"slug": "draft", "report": report.name, "draft": True, "assets": ["listed.csv"]},
                {"slug": "planned", "report": report.name, "planned_release": True,
                 "assets": ["listed.csv"]},
            ]}), encoding="utf-8")
            with mock.patch.multiple(research, ROOT=root, INDEX=index):
                self.assertEqual(self.get("/research/assets/public/listed.csv")[:2], (200, "test"))
                for path in ("public/unlisted.csv", "public/private.py", "public/symlink.csv",
                             "public/../listed.csv", "public/%2e%2e%2flisted.csv",
                             "draft/listed.csv", "planned/listed.csv"):
                    with self.subTest(path=path):
                        self.assertEqual(self.get(f"/research/assets/{path}")[0], 404)
                self.assertEqual(self.get("/ru/research/draft")[0], 404)

    def test_research_calc_marker(self):
        """У каждой публикации — маркер связи с расчётом (STYLE.md): в ленте и в самой статье."""
        from flightcostapp import research
        doc = yaml.safe_load(research.INDEX.read_text(encoding="utf-8"))
        for it in doc["items"]:
            self.assertIn(it.get("calc"), research.CALC, f"{it['slug']}: нет маркера calc")
            self.assertTrue(all((it.get("calc_note") or {}).get(lg) for lg in ("ru", "en", "de")), it["slug"])
            rep = (research.ROOT / it["report"]).read_text(encoding="utf-8")
            self.assertIn('class="calcrow"', rep, f"{it['slug']}: маркер не вшит в статью — пересобрать")
        for lg in ("ru", "en", "de"):
            body = self.get(f"/{lg}/research")[1]
            self.assertIn('class="cm"', body)
            self.assertIn('class="rleg"', body)

    def test_types_index(self):
        st, body, _ = self.get("/en/types")
        self.assertEqual(st, 200)
        self.assertIn('href="/en/type/A320"', body)
        self.assertIn('href="/en/type/MS21"', body)
        self.assertNotIn("USER:", body)

    def test_service_files(self):
        st, body, _ = self.get("/robots.txt")
        self.assertIn(f"Sitemap: {seo.site()}/sitemap.xml", body)
        self.assertIn("Disallow: /api/", body)
        locs = [entry.findtext("sm:loc", namespaces=SITEMAP_NS) for entry in self.sitemap_entries()]
        for lg in seo.LANGS:
            self.assertIn(f"{seo.site()}/{lg}/type/A320", locs)
            self.assertIn(f"{seo.site()}/{lg}/about", locs)
        self.assertEqual(len(locs), len(set(locs)))
        self.assertNotIn(f"{seo.site()}/", locs, "в sitemap только канонические адреса")
        st, body, _ = self.get("/llms.txt")
        self.assertIn("# FlightCost", body)
        self.assertEqual(self.get(f"/{seo.INDEXNOW_KEY}.txt")[1], seo.INDEXNOW_KEY)
        self.assertEqual(self.get("/og.png")[0], 200)
        self.assertEqual(self.get("/favicon.svg")[0], 200)

    def test_llms_links_to_public_arena_and_route_cases(self):
        from flightcostapp import arena_seo, route_pages

        status, body, _ = self.get("/llms.txt")
        self.assertEqual(status, 200)
        links = re.findall(r"\]\(([^)]+)\)", body)
        sitemap = {entry.findtext("sm:loc", namespaces=SITEMAP_NS) for entry in self.sitemap_entries()}
        self.assertNotIn("probe=dev", body)
        for lang in seo.LANGS:
            for path in ("/arena", *arena_seo.PATHS, *route_pages.PATHS, "/research/fra-bcn-a320"):
                url = f"{seo.site()}/{lang}{path}"
                with self.subTest(url=url):
                    self.assertIn(url, sitemap)
                    self.assertEqual(links.count(url), 1)
            cask_link = f"{seo.site()}/{lang}/arena/airlines#cask-comparison"
            with self.subTest(url=cask_link):
                self.assertEqual(links.count(cask_link), 1)
                self.assertNotIn(cask_link, sitemap)


class SiteNavigation(unittest.TestCase):

    def test_grouped_links_keep_the_original_deep_links(self):
        data_tabs = (("map", "/map?lang=ru"), ("data", "/data?lang=ru"))
        about_tabs = (("monitor", "/ru/monitor"), ("series", "/ru/monitor?tab=series"), ("about", "/ru/about"))
        for tabs, parent in ((data_tabs, "/map?lang=ru"), (about_tabs, "/ru/about")):
            for key, target in tabs:
                with self.subTest(key=key):
                    html = seo.site_header("ru", key).split("</header>", 1)[0] + "</header>"
                    header = ET.fromstring(html)
                    main = header.find("nav[@class='site-nav']")
                    self.assertEqual(main.find("a[@aria-current='location']").get("href"), parent)
                    self.assertIsNone(main.find("a[@href='/ru/monitor']"))
                    self.assertIsNone(main.find("a[@href='/data?lang=ru']"))
                    sub = header.find("nav[@class='section-tabs']")
                    self.assertEqual([a.get("href") for a in sub], [p for _, p in tabs])
                    self.assertEqual(sub.find("a[@aria-current='page']").get("href"), target)

    def test_forecast_requires_an_available_report_in_both_headers(self):
        for available in (True, False):
            with self.subTest(available=available), mock.patch.object(
                    seo.forecast_site, "forecast_available", return_value=available):
                header = seo.site_header("de")
                calc = seo.calc_page("de", S._page().decode("utf-8"))
                for page in (header, calc):
                    self.assertEqual('href="/de/forecast"' in page, available)


class CatalogNames(unittest.TestCase):

    def test_every_cyrillic_catalog_name_has_latin(self):
        """Новый тип каталога с русским именем без латинского — по-русски на английской странице."""
        for p in sorted((ROOT / "data" / "aircraft" / "catalog").glob("*.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            icao = str(d.get("icao") or "")
            if seo.TYPE_CODE.match(icao) and CYR.search(str(d.get("name") or "")):
                self.assertIn(icao, seo.LATIN, f"{p.name}: имя «{d['name']}» без латинского в seo.LATIN")

    def test_count_mapping(self):
        """Языковые страницы считаются по виду: страница типа — одна строка."""
        seen = []

        class V:
            def hit(self, page, ip, ua):
                seen.append(page)

        h = S._Handler.__new__(S._Handler)
        h.server = type("Srv", (), {"ctx": type("C", (), {"visits": V()})()})()
        h.headers = {}
        h.client_address = ("127.0.0.1", 0)
        for p in ("/en/", "/en/calc", "/de/about", "/ru/types", "/en/type/A320", "/en/type/B738", "/api/x"):
            h._count(p)
        self.assertEqual(seen, ["/en/", "/en/calc", "/de/about", "/ru/types", "/en/type", "/en/type"])


class TypeEconomics(unittest.TestCase):
    """Блок «экономика на типовом маршруте» из ответа ядра — без ядра."""

    J = {"route": {"distance_nm": 590, "block_h": 2.0, "fuel_kg": 4500, "seats": 170, "pax": 136},
         "answer": {"cost_total": 15000.0, "breakeven_fare_eur": 110.3, "feasible": True, "max_pax": 290,
                    "feasibility": {"ok": True, "limits": []}},
         "cost": [{"item": "fuel", "label": "Топливо", "eur": 9000.0, "prov": "default"},
                  {"item": "airport_charges", "label": "Аэропортовые сборы", "eur": 6000.0, "prov": "derived"}],
         "default_share": 0.6}

    def test_summary(self):
        e = seo.econ_summary(self.J)
        self.assertAlmostEqual(e["per_seat"], 15000 / 170)
        self.assertAlmostEqual(e["cask_ct"], 15000 / (170 * 590 * 1.852) * 100)
        self.assertAlmostEqual(e["per_bh"], 7500)
        self.assertFalse(e["no_model"])

    def test_a321neo_cost_summary_on_each_language_card(self):
        from flightcostapp import prices

        value_url = "https://example.test/appraisal"
        lease_url = "https://example.test/lease"
        observations = [
            {"kind": "value", "value": 47.6, "scale": "m", "currency": "USD",
             "month": "2020-10", "age": "new", "source": value_url, "publisher": "Aviation Strategy (данные AVAC)"},
            {"kind": "lease", "value_low": 456000, "value_high": 488000, "currency": "USD",
             "month": "2026-Q1", "age": "new", "source": lease_url, "variant": "A321-200NX", "publisher": "IBA / ICLG"},
            {"kind": "value", "value": 66, "scale": "m", "currency": "USD",
             "month": "2026-05", "age": 5, "source": "https://example.test/used-aircraft"},
            {"kind": "list", "value": 130, "scale": "m", "currency": "USD",
             "month": "2026-06", "age": "new", "source": "https://example.test/list-price"},
        ]
        series = {2024: [876, 1244, 7, 1059891], 2025: [825, 1190, 7, 1347771]}
        aircraft = {"icao": "A21N", "name": "Airbus A321neo", "seats_typical": 220, "usable": True}
        expected = {
            "ru": ("47,6 млн USD", "456–488 тыс. USD", "в месяц", "1-й квартал 2026", "825 USD за блок-час"),
            "en": ("47.6 million USD", "456–488 thousand USD", "per month", "Q1 2026", "825 USD per block hour"),
            "de": ("47,6 Mio. USD", "456–488 Tsd. USD", "pro Monat", "1. Quartal 2026", "825 USD je Blockstunde"),
        }
        with (mock.patch.object(prices, "of", return_value=observations),
              mock.patch.object(seo, "toir_series", return_value=series),
              mock.patch.object(seo, "_form41_report_year", return_value=2025)):
            for lang, values in expected.items():
                with self.subTest(lang=lang):
                    page = seo.type_page(lang, {}, aircraft, [aircraft])
                    head, _, body = page.partition("</head>")
                    title = seo.T[lang]["cost_type_title"].format(name="Airbus A321neo", icao="A21N")
                    self.assertIn(f"<title>{seo.esc(title)}</title>", head)
                    self.assertIn(f'rel="canonical" href="{seo.site()}/{lang}/type/A21N"', head)
                    section = re.search(r'<section id="aircraft-cost"[^>]*>(.*?)</section>', body, re.S)
                    self.assertIsNotNone(section)
                    summary = section.group(1)
                    self.assertIn('<div class="kpis cost-published">', summary)
                    self.assertNotIn('class="cost-disclosure"', summary)
                    appraisal, lease, monthly, quarter, maintenance = values
                    for label in (appraisal, quarter, maintenance, "2020-10", "2025", "Aviation Strategy", "IBA / ICLG"):
                        self.assertIn(label, summary)
                    self.assertIn(f'<strong class="fc-kpi-number">{lease}</strong>'
                                  f'<span class="fc-value-unit">{monthly} · A321-200NX</span>', summary)
                    self.assertNotRegex(summary, r"перевозчик|U\.S\. airlines|US-Fluggesellschaften")
                    for url in (value_url, lease_url, f"/{lang}/research/toir"):
                        self.assertIn(f'href="{url}"', summary)
                    self.assertNotIn("/used-aircraft", summary)
                    self.assertNotIn("/list-price", summary)
                    self.assertIn(f'href="/{lang}/calc?o=EDDF&amp;d=LEBL&amp;ac=A21N"', body)

        with (mock.patch.object(prices, "of", return_value=[]),
              mock.patch.object(seo, "toir_series", return_value=series),
              mock.patch.object(seo, "_form41_report_year", return_value=2025)):
            page = seo.type_page("en", {}, aircraft, [aircraft])
            self.assertIn('id="aircraft-cost"', page)
            self.assertIn("825 USD per block hour", page)
            self.assertIn("specs, lease rate and operating cost", page.partition("</head>")[0])

        with mock.patch.object(prices, "of", return_value=[]), mock.patch.object(seo, "toir_series", return_value={}):
            page = seo.type_page("en", {}, aircraft, [aircraft])
            summary = page.split('<section id="aircraft-cost"', 1)[1].split("</section>", 1)[0]
            self.assertEqual(summary.count('<p class="dim cost-empty">'), 1)
            self.assertNotIn('class="kpi', summary)
            self.assertNotIn('class="cost-disclosure"', summary)
            self.assertIn("specs, lease rate and operating cost", page.partition("</head>")[0])

    def test_reference_only_type_shows_model_and_lease_assumptions_in_every_language(self):
        from flightcostapp import prices

        aircraft = {"icao": "B779", "name": "Boeing 777-9", "seats_typical": 426, "usable": False}
        defaults = {"lease_eur_month": 400000, "maint_eur_per_fh": 650, "maint_eur_per_fc": 390}
        expected = {"ru": "≈ 56,3 млн EUR", "en": "≈ 56.3 million EUR", "de": "≈ 56,3 Mio. EUR"}
        with mock.patch.object(prices, "of", return_value=[]), mock.patch.object(seo, "toir_series", return_value={}):
            for lang, value in expected.items():
                with self.subTest(lang=lang):
                    page = seo.type_page(lang, {"fleet_default": defaults}, aircraft, [aircraft])
                    summary = page.split('<section id="aircraft-cost"', 1)[1].split("</section>", 1)[0]
                    t = seo.T[lang]
                    for expected_text in (value, t["cost_model_value"], t["cost_model_lease"], t["cost_model_mro"],
                                          "650 EUR", t["cost_model_mro_detail"].format(cycle="390"), "144", "55",
                                          t["cost_timing"][1]):
                        self.assertIn(expected_text, summary)
                    headline, disclosure = summary.split('<details class="cost-disclosure" id="aircraft-cost-details">')
                    self.assertEqual(headline.count('<p class="dim cost-empty">'), 1)
                    self.assertNotIn('class="kpi', headline)
                    self.assertIn('<div data-nosnippet>', disclosure)
                    self.assertEqual(disclosure.count('<div class="kpi">'), 3)
                    self.assertNotIn(value, page.partition("</head>")[0])
                    self.assertNotIn('<a class="cta"', page)
                    self.assertNotIn(t["type_lead"].format(name="Boeing 777-9", icao="B779", facts=""), page)

    def test_missing_aircraft_value_uses_the_published_lease_range_in_its_own_currency(self):
        from flightcostapp import prices

        exact = {"kind": "lease", "value_low": 200, "value_high": 400, "scale": "k", "currency": "GBP",
                 "month": "2024-Q2", "age": 12, "variant": "737-800BCF", "source": "https://example.test/lease"}
        generic = {**exact, "month": "2025-Q3", "age": None, "source": "https://example.test/generic"}
        defaults = {"lease_eur_month": 500000, "maint_eur_per_fh": 650, "maint_eur_per_fc": 390}
        series = {2024: [825, 1190, 7, 1347771]}
        aircraft = {"icao": "B738", "name": "Boeing 737-800", "seats_typical": 189, "usable": True}
        with (mock.patch.object(prices, "of", return_value=[exact, generic]),
              mock.patch.object(seo, "toir_series", return_value=series),
              mock.patch.object(seo, "_form41_report_year", return_value=2025)):
            html, published = seo.aircraft_cost_summary("en", "Boeing 737-800", "B738", defaults)
            self.assertEqual(set(published), {"lease", "maintenance"})
            headline, disclosure = html.split('<details class="cost-disclosure" id="aircraft-cost-details">')
            for text in ("200–400 thousand GBP", "Aircraft age 12 yr", "737-800BCF", "Q2 2024",
                         exact["source"], "825 USD per block hour", "Form 41"):
                self.assertIn(text, headline)
            self.assertIn("≈ 28.1–56.3 million GBP", disclosure)
            self.assertIn('<div data-nosnippet>', disclosure)
            self.assertNotIn('class="kpi needs-review"', disclosure)
            self.assertNotIn("28.1–56.3", headline)
            self.assertNotIn(generic["source"], html)
            self.assertNotIn("500 thousand EUR", html)

            head = seo.type_page("en", {"fleet_default": defaults}, aircraft, [aircraft]).partition("</head>")[0]
            for text in ("200–400 thousand GBP", "825 USD per block hour", "2024"):
                self.assertIn(text, head)
            self.assertNotIn("28.1–56.3", head)

        list_price = {"kind": "list", "value": 100.5, "scale": "m", "currency": "USD",
                      "month": "2018-01", "age": "new", "source": "https://example.test/list"}
        with mock.patch.object(prices, "of", return_value=[list_price]), mock.patch.object(seo, "toir_series", return_value={}):
            html, published = seo.aircraft_cost_summary("en", "Boeing 737-800", "B738", defaults)
            headline, disclosure = html.split('<details class="cost-disclosure" id="aircraft-cost-details">')
            self.assertEqual(set(published), {"price"})
            self.assertIn("List price", headline)
            self.assertIn("100.5 million USD", headline)
            self.assertIn("2018-01", headline)
            self.assertNotIn(seo.T["en"]["cost_model_value"], disclosure)

    def test_b744_ended_program_flags_the_model_lease_and_derived_value(self):
        from flightcostapp import prices

        aircraft = {"icao": "B744", "name": "Boeing 747-400", "seats_typical": 416, "usable": True}
        defaults = {"lease_eur_month": 400000}
        with mock.patch.object(prices, "of", return_value=[]), mock.patch.object(seo, "toir_series", return_value={}):
            for lang in seo.LANGS:
                with self.subTest(lang=lang):
                    html, published = seo.aircraft_cost_summary(lang, aircraft["name"], "B744", defaults)
                    self.assertEqual(published, {})
                    headline, disclosure = html.split('<details class="cost-disclosure" id="aircraft-cost-details">')
                    self.assertIn('<p class="dim cost-empty">', headline)
                    self.assertIn('<div data-nosnippet>', disclosure)
                    self.assertEqual(disclosure.count('<div class="kpi needs-review">'), 2)
                    for label in ("cost_model_lease", "cost_model_value", "cost_review"):
                        self.assertIn(seo.T[lang][label], disclosure)
                    self.assertNotIn('class="kpi', headline)

    def test_form41_latest_rejected_year_is_disclosed_with_previous_year_in_headline(self):
        from flightcostapp import prices

        aircraft = {"icao": "B738", "name": "Boeing 737-800", "seats_typical": 189, "usable": True}
        history = {
            2022: [790, 1080, 3, 100000],
            2023: [810, 1100, 3, 100000],
            2024: [825, 1190, 3, 100000],
        }
        rejected = {
            "single carrier": [835, 1250, 1, 100000],
            "outlier": [2400, 3200, 3, 100000],
        }
        for reason, point in rejected.items():
            with (self.subTest(reason=reason),
                  mock.patch.object(prices, "of", return_value=[]),
                  mock.patch.object(seo, "toir_series", return_value={**history, 2025: point}),
                  mock.patch.object(seo, "_form41_report_year", return_value=2025)):
                html, published = seo.aircraft_cost_summary("en", aircraft["name"], "B738", {})
                self.assertEqual(set(published), {"maintenance"})
                headline, disclosure = html.split('<details class="cost-disclosure" id="aircraft-cost-details">')
                self.assertIn('<div class="kpis cost-published">', headline)
                self.assertIn("825 USD per block hour", headline)
                self.assertIn("2024", headline)
                self.assertNotIn("2025", headline)
                disputed = f"{seo.num(point[0], 'en', 0)} USD per block hour"
                self.assertIn(disputed, disclosure)
                self.assertIn("2025", disclosure)
                self.assertIn('<div class="kpi needs-review">', disclosure)
                self.assertIn(seo.T["en"]["cost_review"], disclosure)
                head = seo.type_page("en", {}, aircraft, [aircraft]).partition("</head>")[0]
                self.assertIn("825 USD per block hour", head)
                self.assertIn("2024", head)
                self.assertNotIn(disputed, head)

    def test_block_translated_and_compared(self):
        e = seo.econ_summary(self.J)
        other = {**e, "seats": 180, "total": 16000.0, "per_seat": 16000 / 180, "cask_ct": 8.0}
        types = [{"icao": "A320", "name": "Airbus A320", "seats_typical": 170, "usable": True},
                 {"icao": "A20N", "name": "Airbus A320neo", "seats_typical": 180, "usable": True}]
        html, comparison = seo.econ_sections("de", types[0], {}, {"A320": e, "A20N": other}, "narrow", types)
        self.assertIn("Frankfurt — Barcelona", html)
        self.assertIn("Treibstoff", html)
        self.assertNotRegex(html, CYR)
        self.assertIn('class="me"', comparison)
        self.assertIn("/de/type/A20N", comparison)

    def test_no_model_and_infeasible(self):
        nm = seo.econ_summary({**self.J, "answer": {**self.J["answer"], "feasible": False,
                               "feasibility": {"limits": [{"key": "no_model"}]}}})
        t = {"icao": "AT76", "name": "ATR 72-600", "seats_typical": 72, "usable": True}
        self.assertIn(seo.T["en"]["no_model"], seo.econ_sections("en", t, {}, {"AT76": nm}, "regional", [t])[0])
        inf = seo.econ_summary({**self.J, "answer": {**self.J["answer"], "feasible": False, "max_pax": 90,
                                "feasibility": {"limits": [{"key": "mtow"}]}}})
        html, comparison = seo.econ_sections("ru", t, {}, {"AT76": inf}, "regional", [t])
        self.assertIn("невыполним", html)
        self.assertIn("90 пассажиров", html)
        self.assertIn(seo.T["ru"]["econ_wait"], seo.econ_sections("ru", t, {}, None, "regional", [t])[0])


if __name__ == "__main__":
    unittest.main()
