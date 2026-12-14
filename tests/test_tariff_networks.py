"""Exercise the normal scheduled collector without a provider key or public network."""

import json
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from flightcostapp import agent_run, tariff_network_runner
from flightcostapp.tariff_sources import MAX_AGE, SourceCache


REGULATOR = "https://regulator.example"
OPERATOR = "https://operator.example"
INDEX = REGULATOR + "/tariffs/index.html"
SCANNED = REGULATOR + "/tariffs/initial.pdf"
RATE = REGULATOR + "/tariffs/revision-2.pdf"
UNREADABLE = REGULATOR + "/broken.pdf"
OTHER = OPERATOR + "/charges.html"
ROSTER = REGULATOR + "/roster.html"
DATE = "2026-01-01"
DATE_QUOTE = "Charges apply from 1 January 2026."
SCOPE = "The public tariff below applies to the listed airports."
RATE_QUOTE = "Landing fee 8.50 EUR per tonne."
ROOT = Path(__file__).resolve().parents[1]


def tariff_pdf(*lines):
    pdf = PdfWriter()
    page = pdf.add_blank_page(350, 240)
    if lines:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        content = DecodedStreamObject()
        rows = " ".join(f"({line}) Tj T*" for line in lines)
        content.set_data(f"BT /F1 10 Tf 13 TL 20 180 Td {rows} ET".encode("ascii"))
        page.replace_contents(content)
    out = BytesIO()
    pdf.write(out)
    return out.getvalue()


def output_group(airports, source, roster):
    date = {"url": source, "date": DATE, "where": "page 1", "quote": DATE_QUOTE}
    evidence = {"code": "landing", "when": {}, "where": "page 1", "quote": RATE_QUOTE}
    rule = {"code": "landing", "rate": 8.5, "currency": "EUR", "base": "per_tonne_mtow",
            "source_url": source, "source_note": "page 1", "date_evidence": date}
    return {"airports": airports, "scope": {"url": roster, "where": "§ 1", "quote": SCOPE},
            "tariff": {"source_url": source, "source": "Published charges", "partial": True,
                       "valid_from": DATE, "rules": [rule], "evidence": [evidence]}}


class NetworkCollection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.work = root / "checkout"
        self.home = root / "agent"
        self.spool = root / "spool"
        self.directory = self.work / "data" / "charges"
        self.directory.mkdir(parents=True)
        (self.work / "skills").mkdir()
        shutil.copyfile(ROOT / "skills" / "SKILL-collect-charges.md", self.work / "skills" / "SKILL-collect-charges.md")
        (self.directory / "_todo.yaml").write_text(json.dumps({
            "airports": {}, "not_found_outside_regular_passenger": {"EEEE": "not scheduled"},
        }))
        (self.directory / "PPPP-2026.json").write_text("{}")
        self.networks = [
            {"id": "missing-text", "publisher": "Regulator", "airports": ["XAAA", "XAAB"],
             "urls": [UNREADABLE]},
            {"id": "licensed-network", "publisher": "Regulator", "airports": ["AAAA", "BBBB", "CCCC", "EEEE", "PPPP"],
             "index_url": INDEX, "scope_url": ROSTER, "link_pattern": r"/tariffs/revision-\d+\.pdf", "urls": [SCANNED]},
            {"id": "another-network", "publisher": "Operator", "airports": ["DDDD", "DDDE"], "urls": [OTHER]},
        ]
        self.save_networks()
        body = f"<p>{SCOPE}</p><p>{DATE_QUOTE}</p><p>{RATE_QUOTE}</p>"
        self.documents = {
            INDEX: ('<a href="/tariffs/revision-2.pdf#one">tariff</a>'
                    '<a href="/tariffs/revision-2.pdf#two">duplicate</a>'
                    '<a href="https://outside.example/tariffs/revision-3.pdf">outside</a>'
                    '<a href="/tariffs/consultation.pdf">draft</a>').encode(),
            SCANNED: tariff_pdf(),
            RATE: tariff_pdf(DATE_QUOTE, RATE_QUOTE),
            UNREADABLE: tariff_pdf(),
            ROSTER: f"<p>{SCOPE}</p>".encode(),
            OTHER: body.encode(),
        }
        first = output_group(["AAAA", "BBBB", "EEEE", "PPPP", "ZZZZ"], RATE, ROSTER)
        invalid = output_group(["CCCC"], RATE, ROSTER)
        invalid["tariff"]["rules"][0]["rate"] = 9999
        self.responses = {"licensed-network": [first, invalid],
                          "another-network": [output_group(["DDDD", "DDDE"], OTHER, OTHER)]}
        self.fetched = []
        self.extractions = []
        self.invocations = []
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(agent_run, "ROOT", self.work).start()
        mock.patch.object(agent_run, "_api_key", return_value="sk-fake-api-key").start()
        self.cache = SourceCache(self.home / "tariff-source-cache", fetch=self.fetch, extract=self.extract)
        mock.patch.object(tariff_network_runner, "SourceCache", return_value=self.cache).start()
        self.real_subprocess = subprocess.run
        mock.patch.object(agent_run.subprocess, "run", side_effect=self.launch).start()

    def save_networks(self):
        (self.directory / "_source_registry.yaml").write_text(json.dumps({
            "version": 1, "networks": self.networks,
        }))

    def fetch(self, url, hosts, path):
        self.fetched.append(url)
        self.assertIn(url.split("/")[2], hosts)
        path.write_bytes(self.documents[url])
        return url

    def extract(self, path):
        from flightcostapp.tariff_sources import _extract
        self.extractions.append(path.suffix)
        return _extract(path)

    def launch(self, argv, **kwargs):
        if argv[0] != "fake-openclaw":
            return self.real_subprocess(argv, **kwargs)
        workspace = Path(argv[argv.index("--cwd") + 1])
        config = argv[argv.index("--config") + 1]
        self.assertEqual(config, agent_run.CHARGES_OPENCLAW_CONFIG)
        self.assertIn('deny: ["pdf"]', Path(config).read_text())
        data = json.loads((workspace / "in" / "network.json").read_text())
        name = {"Regulator": "licensed-network", "Operator": "another-network"}[data["publisher"]]
        self.invocations.append(name)
        task = (workspace / "TASK.md").read_text()
        self.assertIn("out/network-tariffs.json", task)
        self.assertNotIn("Инструмент `pdf` используй", task)
        if name == "licensed-network":
            self.assertEqual(data["tariff_urls"], [RATE])
            self.assertIn("BBBB", data["airports"])
            self.assertNotIn("EEEE", data["airports"])
        (workspace / "out" / "network-tariffs.json").write_text(json.dumps({"groups": self.responses[name]}))
        response = {"status": "ok", "costUsd": 0.07, "toolSummary": {"tools": ["read", "write"]}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(response), "")

    def runner(self):
        return agent_run.Runner(self.home, openclaw="fake-openclaw", config="custom.json5", spool=self.spool)

    def test_scans_and_index_discovery_yield_all_eligible_drafts_in_two_paid_calls(self):
        runner = self.runner()
        self.home.mkdir()
        prior = {"ts": agent_run._now().isoformat(), "cost_usd": 40, "estimated": True}
        runner.ledger.write_text(json.dumps(prior) + "\n")
        self.assertEqual(runner.charges(per_run=2), 4)
        self.assertEqual(self.invocations, ["licensed-network", "another-network"])
        self.assertFalse(runner.stop)
        rows = [json.loads(row) for row in runner.ledger.read_text().splitlines()]
        self.assertEqual(rows[0], prior)
        self.assertEqual([row["cost_usd"] for row in rows[1:]], [0.07, 0.07])
        self.assertTrue(all(not row["estimated"] for row in rows[1:]))
        self.assertEqual(runner.budget.read().reserved, 0)
        self.assertAlmostEqual(runner.budget.read().spent, 40.14)
        self.assertEqual(self.fetched.count(RATE), 1)
        self.assertEqual(self.extractions.count(".pdf"), 2)  # two URLs share blank bytes
        self.assertEqual(sorted(runner.charges_state()), ["AAAA", "BBBB", "DDDD", "DDDE"])
        notices = [json.loads(path.read_text()) for path in self.spool.glob("*.json")]
        self.assertEqual(sorted(len(row["drafts"]) for row in notices), [2, 2])
        for path in runner.out.glob("charges-*.json"):
            draft = json.loads(path.read_text())
            self.assertEqual(agent_run.validate_charges_draft(path, draft["icao"]), 1)
            self.assertTrue(draft["rules"][0]["date_evidence"]["sha256"])
        self.assertEqual(self.runner().charges(per_run=2), 0)
        self.assertEqual(len(self.invocations), 2)

    def test_retry_after_export_failure_reuses_the_paid_result_and_draft_names(self):
        self.networks = self.networks[:2]
        self.save_networks()
        runner = self.runner()
        with mock.patch.object(tariff_network_runner.notify, "post", side_effect=OSError("spool full")):
            with self.assertRaisesRegex(OSError, "spool full"):
                runner.charges(per_run=1)
        self.assertEqual(len(self.invocations), 1)
        names = {path.name for path in runner.out.glob("charges-*.json")}
        self.assertEqual(len(names), 2)
        self.assertEqual(self.runner().charges(per_run=1), 2)
        self.assertEqual(len(self.invocations), 1)
        self.assertEqual({path.name for path in runner.out.glob("charges-*.json")}, names)
        self.assertEqual(len(list(self.spool.glob("*.json"))), 1)

    def test_published_future_edition_updates_only_older_articles_after_index_scan(self):
        network = self.networks[1]
        network["airports"] = ["AAAA", "BBBB"]
        network["urls"].append(RATE)
        self.networks = [network]
        self.save_networks()
        future = "2027-01-01"
        future_quote = "Charges apply from 1 January 2027."
        self.documents[RATE] = tariff_pdf(future_quote, RATE_QUOTE)
        group = output_group(["AAAA", "BBBB"], RATE, ROSTER)
        group["tariff"]["valid_from"] = future
        group["tariff"]["rules"][0]["date_evidence"].update(date=future, quote=future_quote)
        group["tariff"]["unpriced"] = [{"code": "parking", "estimate": True}]
        self.responses["licensed-network"] = [group]
        previously_accepted = {}
        for icao, day in [("AAAA", DATE), ("BBBB", future)]:
            path = self.directory / f"{icao}-2026.json"
            data = {"icao": icao, "valid_from": day,
                    "rules": [{"code": "landing", "rate": 7.0},
                              {"code": "landing", "rate": 10.0, "valid_from": future,
                               "when": {"flight": "INTL"}}]}
            previously_accepted[path] = json.dumps(data)
            path.write_text(previously_accepted[path])
        runner = self.runner()
        self.assertEqual(runner.charges(per_run=1), 1)
        self.assertEqual(self.invocations, ["licensed-network"])
        (path,) = runner.out.glob("charges-*.json")
        draft = json.loads(path.read_text())
        self.assertEqual(draft["icao"], "AAAA")
        self.assertEqual(draft["valid_from"], future)
        self.assertTrue(draft["partial"])
        self.assertNotIn("unpriced", draft)
        self.assertEqual({p: p.read_text() for p in previously_accepted}, previously_accepted)
        self.assertEqual(self.runner().charges(per_run=1), 0)
        self.assertEqual(len(self.invocations), 1)

        accepted = self.directory / path.name.removeprefix("charges-")
        shutil.copyfile(path, accepted)
        changed_date = "2028-01-01"
        changed_quote = "Charges apply from 1 January 2028."
        self.documents[RATE] = tariff_pdf(changed_quote, RATE_QUOTE)
        group["tariff"]["valid_from"] = changed_date
        group["tariff"]["rules"][0]["date_evidence"].update(date=changed_date, quote=changed_quote)
        later = agent_run._now() + timedelta(days=agent_run.WATCH_DAYS + 1)
        self.cache.now = lambda: later.timestamp() + MAX_AGE
        with mock.patch.object(agent_run, "_now", return_value=later):
            self.assertEqual(self.runner().charges(per_run=1), 2)
        self.assertEqual(len(self.invocations), 2)
        self.assertEqual(len(list(runner.out.glob("charges-AAAA-*.json"))), 2)

    def test_recently_loaded_network_is_skipped_before_downloading_and_model_use(self):
        network = self.networks[1]
        network["airports"] = ["AAAA", "BBBB"]
        self.networks = [network]
        self.save_networks()
        now = agent_run._now().date().isoformat()
        for icao in network["airports"]:
            (self.directory / f"{icao}-2026.json").write_text(json.dumps({
                "icao": icao, "checked_at": now, "valid_from": "2020-01-01",
                "rules": [{"code": "landing", "rate": 7.0}],
            }))
        runner = self.runner()
        self.home.mkdir()
        runner.save_charges_state({"AAAA": {"status": "refresh", "url": RATE}})
        self.assertEqual(runner.charges(per_run=3), 0)
        self.assertEqual(runner.watch(per_run=3), 0)
        self.assertEqual(self.fetched, [])
        self.assertEqual(self.invocations, [])
        self.assertFalse(runner.out.exists())

    def test_recently_loaded_icao_is_not_in_the_model_task_for_a_shared_document(self):
        network = self.networks[1]
        network["airports"] = ["AAAA", "BBBB"]
        self.networks = [network]
        self.save_networks()
        recently_loaded = self.directory / "BBBB-2026.json"
        recently_loaded.write_text(json.dumps({"icao": "BBBB", "checked_at": agent_run._now().date().isoformat(),
                                              "valid_from": "2020-01-01", "rules": [{"code": "landing"}]}))
        runner = self.runner()
        original = self.launch

        def launch(argv, **kwargs):
            if argv[0] != "fake-openclaw":
                return original(argv, **kwargs)
            workspace = Path(argv[argv.index("--cwd") + 1])
            request = json.loads((workspace / "in" / "network.json").read_text())
            self.assertEqual(request["airports"], ["AAAA"])
            (workspace / "out" / "network-tariffs.json").write_text(
                json.dumps({"groups": self.responses["licensed-network"]}))
            self.invocations.append("licensed-network")
            return subprocess.CompletedProcess(argv, 0, '{"status":"ok","costUsd":0.07}', "")

        with mock.patch.object(agent_run.subprocess, "run", side_effect=launch):
            self.assertEqual(runner.charges(per_run=1), 1)
        self.assertEqual(list(runner.charges_state()), ["AAAA"])
        self.assertEqual(self.invocations, ["licensed-network"])


class NetworkDiscountEvidence(unittest.TestCase):
    def test_explicit_transfer_discount_requires_the_matching_published_base(self):
        from flightcostapp.tariff_network_drafts import network_drafts
        from flightcostapp.tariff_sources import SourceDocument

        valid_scope = "The public tariff below applies to airport AAAA."
        base_quote = "Airport AAAA passenger fees. EEA 2,33 EUR."
        discount = "Las cuantías de pasajeros aplicables a los pasajeros en conexión se reducirán en un 40%."
        uncertain = "Passenger fees for transfers may be reduced by up to 40%."
        proof = {"date": DATE, "url": OTHER, "where": "page 1", "quote": DATE_QUOTE}
        local = {"code": "passenger", "base": "per_departing_pax", "rate": 2.33, "currency": "EUR",
                 "events": "takeoff", "when": {"flight": "EEA", "pax_type": "local"},
                 "source_url": OTHER, "source_note": "page 1", "date_evidence": proof}
        transfer = {**local, "rate": 1.398, "when": {**local["when"], "pax_type": "transfer"}}
        evidence = [{"code": "passenger", "when": local["when"], "quote": base_quote, "where": "page 1"},
                    {"code": "passenger", "when": transfer["when"], "quote": discount, "where": "page 1"}]
        draft = {"source_url": OTHER, "source": "Published charges", "partial": True, "valid_from": DATE,
                 "rules": [transfer, local], "evidence": evidence}
        scope = {"url": OTHER, "quote": valid_scope, "where": "page 1"}
        payload = {"groups": [{"airports": ["AAAA"], "scope": scope, "tariff": draft}]}
        document = SourceDocument(OTHER, "a" * 64, Path("book.html"),
                                  "\n".join([valid_scope, base_quote, discount, uncertain, DATE_QUOTE]))
        source = mock.Mock()
        source.document.return_value = document

        result, errors = network_drafts(payload, {"AAAA"}, source, [OTHER])
        self.assertEqual(errors, {})
        verified = [entry for entry in result["AAAA"]["evidence"] if entry["confidence"] == "derived"]
        self.assertEqual([entry["quote"] for entry in verified], [discount])
        self.assertEqual(verified[0]["base_evidence"]["quote"], base_quote)
        transfer["rate"] = 1.4
        self.assertEqual(set(network_drafts(payload, {"AAAA"}, source, [OTHER])[1]), {"AAAA"})
        transfer["rate"] = 1.398
        evidence[1]["quote"] = uncertain
        self.assertEqual(set(network_drafts(payload, {"AAAA"}, source, [OTHER])[1]), {"AAAA"})
        evidence[1]["quote"] = discount
        local["when"]["flight"] = "INTL"
        self.assertEqual(set(network_drafts(payload, {"AAAA"}, source, [OTHER])[1]), {"AAAA"})
