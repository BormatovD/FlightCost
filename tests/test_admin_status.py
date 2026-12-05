from itertools import islice, product
import json
from string import ascii_uppercase
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from flightcostapp import agent_run
from flightcostapp.admin_status import (
    _agent, _airport_queue, _airports, _charge_review, _charges_outcome, _charges_timer, _work,
)
from flightcostapp.parsers.airport_charges import parse
from flightcostapp.store import Store


class AdminSnapshot(unittest.TestCase):
    def test_airports_counts_agent_drafts_and_acceptance_packages_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            catalog, out = home / "catalog", home / "out"
            catalog.mkdir()
            out.mkdir()
            (home / "charges_state.json").write_text('{"EDDF":{"status":"draft"}}')
            (out / "charges-EDDF-2027.json").write_text('{"rules":[{"code":"landing"}]}')
            master = home / "master.db"
            unavailable = _airports(home, catalog, master)
            self.assertEqual((unavailable["waiting_review"], unavailable["pending_acceptance"]), (None, None))
            self.assertEqual(unavailable["drafts"], [])
            store = Store(master)
            self.addCleanup(store.db.close)
            with store.db:
                store.db.executemany("INSERT INTO proposals (source_id,status,created_at,payload) VALUES (?,?,'','{}')", [
                    ("airport_charges_tier1", "accepted"), ("other", "pending"),
                ])
            first = _airports(home, catalog, master)
            self.assertEqual((first["waiting_review"], first["pending_acceptance"]), (1, 0))
            with store.db:
                store.db.execute("UPDATE proposals SET status='pending' WHERE source_id='airport_charges_tier1'")
            second = _airports(home, catalog, master)
            self.assertEqual((second["waiting_review"], second["pending_acceptance"]), (1, 1))

    def test_airports_counts_the_entire_validated_network_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            catalog, out = home / "catalog", home / "out"
            catalog.mkdir()
            out.mkdir()
            state = {}
            for chars in islice(product(ascii_uppercase, repeat=4), 143):
                icao = "".join(chars)
                name = f"{icao}-2026-aaaaaaaa.json"
                state[icao] = {"status": "draft", "network": "network", "file": name}
                (out / f"charges-{name}").write_text('{"rules":[{"code":"landing"}]}')
            (home / "charges_state.json").write_text(json.dumps(state))
            master = home / "master.db"
            Store(master).db.close()
            result = _airports(home, catalog, master)
            self.assertEqual(result["waiting_review"], 143)
            self.assertEqual(len(result["drafts"]), 20)

    def test_charge_review_compares_future_rates_and_leaves_inputs_untouched(self):
        now = datetime(2026, 11, 29, 17, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            master = folder / "master.db"
            export = folder / "export" / "drafts"
            export.mkdir(parents=True)
            source = "https://example.com/tariffs"
            published = {"icao": "EDDF", "source_url": source, "valid_from": "2026-01-01",
                         "rules": [
                             {"code": "landing", "base": "per_movement", "rate": 25},
                             {"code": "prm", "base": "per_departing_pax", "rate": 0.8},
                             {"code": "parking", "base": "per_tonne_mtow", "rate": 1, "minimum": 30},
                         ]}
            store = Store(master)
            try:
                store.commit_facts(parse(json.dumps(published).encode(),
                                         {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"}))
            finally:
                store.db.close()
            candidate = {**published, "valid_from": "2027-01-01", "rules": [
                {**published["rules"][1], "rate": 0.89},
                {**published["rules"][2], "minimum": 32},
                {"code": "security", "base": "per_departing_pax", "rate": 2.5},
            ]}
            draft = export / "charges-EDDF-2027.json"
            draft.write_text(json.dumps(candidate))
            archived = export / "accepted-charges-OMDB-2026.json"
            archived.write_text("{}")
            invalid = export / "charges-KLAS-2026.json"
            invalid.write_text("{}")
            before = {file: file.read_bytes() for file in (master, draft, archived, invalid)}
            previews = {row["icao"]: row for row in _charge_review(master, now)}
            self.assertEqual(set(previews), {"EDDF", "KLAS"})
            self.assertEqual(previews["KLAS"]["status"], "needs_review")
            row = previews["EDDF"]
            self.assertEqual((row["status"], row["date"], row["source"]),
                             ("compared", "2027-01-01", source))
            self.assertEqual((row["published"], row["added"], row["changed"], row["omitted"]),
                             (4, 1, 2, 1))
            self.assertEqual([(rate["before"], rate["after"]) for rate in row["samples"]],
                             [(30, 32), (0.8, 0.89), (None, 2.5)])
            self.assertEqual({file: file.read_bytes() for file in before}, before)

    def test_charges_timer_only_reports_a_future_systemd_attempt(self):
        now = datetime(2026, 11, 28, 10, tzinfo=timezone.utc)
        future = "Mon 2026-11-30 07:40:00 UTC"
        for state, value, expected in [
            ("active", future, ("2026-11-30T07:40:00+00:00", "scheduled")),
            ("inactive", future, (None, "inactive")),
            ("failed", future, (None, "inactive")),
            ("active", "Thu 2026-11-26 07:40:00 UTC", (None, "unscheduled")),
            ("active", "n/a", (None, "unscheduled")),
            ("active", "unrecognized timestamp", (None, "unavailable")),
            (None, "", (None, "unavailable")),
        ]:
            with self.subTest(state=state, value=value):
                with patch("flightcostapp.admin_status._properties", return_value={
                    "ActiveState": state, "NextElapseUSecRealtime": value,
                }):
                    self.assertEqual(_charges_timer(now), expected)

    def test_charges_outcome_uses_only_safe_fields_and_newer_systemd_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / "charges_outcome.json"
            stored = {"started_at": "2026-11-23T06:30:00+00:00",
                      "finished_at": "2026-11-23T07:00:00+00:00",
                      "reason": "completed", "drafts": 1, "error": "private upstream error"}
            failed = {"ActiveState": "failed", "Result": "timeout",
                      "StateChangeTimestamp": "Mon 2026-11-23 07:30:00 UTC"}
            path.write_text(json.dumps(stored), encoding="utf-8")
            self.assertEqual(_charges_outcome(home, failed, None), {
                "reason": "systemd_timeout", "at": "2026-11-23T07:30:00+00:00",
            })
            failed["Result"] = "private upstream error"
            self.assertEqual(_charges_outcome(home, failed, None)["reason"], "systemd_failed")
            stored["finished_at"] = "2026-11-23T08:00:00+00:00"
            path.write_text(json.dumps(stored), encoding="utf-8")
            self.assertEqual(_charges_outcome(home, failed, None), {
                "reason": "completed", "at": "2026-11-23T08:00:00+00:00", "drafts": 1,
            })
            newer_start = "Mon 2026-11-23 08:20:00 UTC"
            self.assertIsNone(_charges_outcome(home, {
                "ActiveState": "inactive", "ExecMainStartTimestamp": newer_start,
            }, None))
            self.assertIsNotNone(_charges_outcome(home, {
                "ActiveState": "activating", "ExecMainStartTimestamp": newer_start,
            }, None))
            newer_ledger = datetime(2026, 11, 23, 8, 30, tzinfo=timezone.utc)
            self.assertIsNone(_charges_outcome(home, failed, newer_ledger))
            stored["reason"] = "private upstream error"
            path.write_text(json.dumps(stored), encoding="utf-8")
            self.assertIsNone(_charges_outcome(home, {}, None))

    def test_charges_legacy_ledger_preserves_last_completion(self):
        now = datetime(2026, 11, 28, 10, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "ledger.jsonl").write_text(json.dumps({
                "job": "charges", "status": "error", "ts": "2026-11-23T08:00:00+00:00",
                "model": "openai/gpt-6.1-sol", "cost_usd": 0.21, "error": "private upstream error",
            }) + "\n", encoding="utf-8")
            with patch("flightcostapp.admin_status._properties", side_effect=[{"ActiveState": "inactive"}, {}]):
                _, agent = _agent(home, now)
        self.assertEqual(agent["last_finished"], "2026-11-23T08:00:00+00:00")
        self.assertFalse(agent["active"])
        self.assertIsNone(agent["outcome"])
        self.assertNotIn("private upstream error", json.dumps(agent))

    def test_work_counts_current_rates_and_reports_last_import_separately(self):
        af = "airport_charge"
        ef = "enroute_rate"
        old, recent = "2026-10-01T08:30:00", "2026-11-19T10:30:00"
        with tempfile.TemporaryDirectory() as directory:
            master = Path(directory) / "master.db"
            with sqlite3.connect(master) as db:
                db.execute("""CREATE TABLE facts (
                    domain TEXT, key TEXT, value REAL, value_text TEXT, valid_from TEXT,
                    valid_to TEXT, source_id TEXT, created_at TEXT
                )""")
                db.executemany("INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                    (af, "KJFK/landing/r1", 1, "rule", "2026-01-01", None, "tier1", old),
                    (af, "KJFK/landing/r1", 2, "rule", "2026-10-01", None, "tier1", recent),
                    (af, "KJFK/parking/r2", 3, "rule", "2026-12-01", None, "tier1", recent),
                    (af, "KJFK/_info/s", 1, "metadata", "2026-10-01", None, "tier1", recent),
                    (ef, "UA/intl", 2, "", "2026-10-01", "2026-11-21", "fas_ans_rates", old),
                    (ef, "EU/intl", 3, "", "2026-10-01", None, "crco_enroute_rates", old),
                ])
            now = datetime(2026, 11, 23, tzinfo=timezone.utc)
            with patch("flightcostapp.admin_status._next_timer", return_value="2026-11-24T04:30:00+00:00"):
                work = _work(master, {"next": None}, {"observations": 23, "recent": [
                    {"route": "JFK-LHR", "at": "2026-11-21T10:00:00+00:00", "observations": 7},
                ]}, now)
        self.assertEqual(work["airports"], {"total": 1, "next_at": None, "last": {
            "at": recent + "+00:00", "label": "KJFK", "count": 2,
        }})
        self.assertEqual(work["enroute"]["total"], 1)
        self.assertEqual(work["enroute"]["last"]["count"], 2)
        self.assertEqual(work["terminal"], {"total": 0, "next_at": "2026-11-24T04:30:00+00:00", "last": None})
        self.assertEqual(work["tickets"]["total"], 23)
        self.assertEqual(work["tickets"]["last"]["kind"], "collection")
        self.assertEqual(work["tickets"]["last"]["count"], 7)

    def test_airport_queue_respects_deferred_manual_and_explicit_order(self):
        todo = {"airports": {"ZBAA": {"city": "Пекин"}}, "regions": {"china": {
            "name": "Китай", "prefixes": ["Z"], "min": 3,
            "candidates": [{"icao": code} for code in ("ZBAA", "ZSHC", "ZGGG")],
        }}}
        manual = [{"icao": "ZSPD", "city": "Шанхай", "added_at": "2026-11-20"}]
        with patch("flightcostapp.airport_queue.queue_airports", return_value=(manual, ["ZBAA"])):
            with patch.dict("os.environ", {"FCA_AGENT_CHARGES_ONLY": ""}):
                queued, stored, deferred = _airport_queue(todo, set(), {}, Path("."))
            with patch.dict("os.environ", {"FCA_AGENT_CHARGES_ONLY": "ZBAA,ZGGG,ZSHC"}):
                explicit, _, _ = _airport_queue(todo, set(), {}, Path("."))
        self.assertEqual([row["icao"] for row in queued], ["ZSPD", "ZSHC", "ZGGG"])
        self.assertEqual([row["icao"] for row in explicit], ["ZGGG", "ZSHC"])
        self.assertEqual(stored, [queued[0]])
        self.assertEqual(deferred, [{"icao": "ZBAA", "city": "Пекин", "region": "Китай", "origin": "deferred"}])


class ChargesRunOutcome(unittest.TestCase):
    def test_incomplete_cost_does_not_consume_a_search_attempt(self):
        candidate = "TEST", {"city": "Test", "url": "https://example.test/tariff.pdf"}, "test"
        for wrote_draft in (False, True):
            with self.subTest(wrote_draft=wrote_draft), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                runner = agent_run.Runner(home)
                runner.save_charges_state({"TEST": {"tries": agent_run.CHARGES_MAX_TRIES - 1}})
                original = runner.charges_state()

                def execute(_job, workspace, *_args):
                    if wrote_draft:
                        (workspace / "out" / "TEST-2026.json").write_text("{}")
                    runner.stop = True
                    runner.stop_reason = "missing_cost"
                    return {"status": "ok", "costUsd": None,
                            "costIncompleteReason": "pdf_auxiliary_usage_not_reported"}

                with (
                    patch.object(agent_run, "pick_charges", return_value=candidate),
                    patch.object(agent_run.urllib.request, "urlopen", side_effect=OSError),
                    patch.object(agent_run, "validate_charges_draft", side_effect=ValueError("нужно исправить")),
                    patch.object(runner, "budget_ok", return_value=True),
                    patch.object(runner, "say") as say,
                    patch.object(runner, "exec", side_effect=execute) as run,
                ):
                    self.assertEqual(runner.charges(per_run=3), 0)
                    run.assert_called_once()
                self.assertEqual(runner.charges_state(), original)
                self.assertEqual((runner.out / "charges-TEST-2026.json").exists(), wrote_draft)
                if wrote_draft:
                    self.assertIn("нужно исправить", say.call_args.args[0])
                    self.assertIn("OpenClaw не учёл вспомогательную обработку PDF", say.call_args.args[0])
                    self.assertNotIn("исчерпан бюджет", say.call_args.args[0])
                outcome = json.loads((home / "charges_outcome.json").read_text())
                self.assertEqual(outcome["reason"], "missing_cost")

    def test_charges_distinguishes_normal_waiting_from_failed_attempts(self):
        candidate = "TEST", {"city": "Test", "url": "https://example.test/tariff.pdf"}, "test"
        for pick, result, expected in [
            (None, {"status": "ok"}, "queue_empty"),
            (candidate, {"status": "ok"}, "no_valid_drafts"),
            (candidate, {"status": "error", "error": {"message": "private error"}}, "run_error"),
            (candidate, {"status": "timeout"}, "run_timeout"),
            (candidate, OSError("private error"), "failed_start"),
        ]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                runner = agent_run.Runner(home)
                with (
                    patch.object(agent_run, "pick_charges", return_value=pick),
                    patch("flightcostapp.tariff_network_runner.collect_network_tariffs", return_value=(None, set())),
                    patch.object(agent_run.urllib.request, "urlopen", side_effect=OSError),
                    patch.object(runner, "budget_ok", return_value=True),
                    patch.object(runner, "say"),
                    patch.object(runner, "exec", side_effect=[result]) as execute,
                ):
                    self.assertEqual(runner.charges(per_run=1), 0)
                    self.assertEqual(execute.call_count, int(pick is not None))
                outcome = json.loads((home / "charges_outcome.json").read_text(encoding="utf-8"))
                self.assertEqual(set(outcome), {"started_at", "finished_at", "reason", "drafts"})
                self.assertEqual(outcome["reason"], expected)
                self.assertEqual(outcome["drafts"], 0)
                self.assertLessEqual(outcome["started_at"], outcome["finished_at"])

    def test_completed_run_records_draft_count_after_a_failed_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runner = agent_run.Runner(home)
            candidate = "TEST", {"city": "Test", "url": "https://example.test/tariff.pdf"}, "test"
            failed = ("TSTE", *candidate[1:])

            def execute(job, workspace, task, model):
                if workspace.name.endswith("-TSTE"):
                    return {"status": "error", "costUsd": 0.1}
                (workspace / "out" / "TEST-2026.json").write_text("{}", encoding="utf-8")
                return {"status": "ok", "costUsd": 0.2}

            with (
                patch.object(agent_run, "pick_charges", side_effect=[failed, candidate, None]),
                patch("flightcostapp.tariff_network_runner.collect_network_tariffs", return_value=(None, set())),
                patch.object(agent_run, "validate_charges_draft", return_value=1),
                patch.object(agent_run.urllib.request, "urlopen", side_effect=OSError),
                patch.object(runner, "budget_ok", return_value=True),
                patch.object(runner, "say"),
                patch.object(runner, "exec", side_effect=execute),
            ):
                self.assertEqual(runner.charges(per_run=3), 1)
            outcome = json.loads((home / "charges_outcome.json").read_text(encoding="utf-8"))
            self.assertEqual(outcome["reason"], "completed")
            self.assertEqual(outcome["drafts"], 1)
            self.assertTrue((runner.out / "charges-TEST-2026.json").exists())

    def test_busy_charges_attempt_records_outcome_without_entering_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runner = agent_run.Runner(home)
            with (
                patch.object(agent_run, "HOME", home),
                patch.object(agent_run, "Runner", return_value=runner),
                patch.object(agent_run.fcntl, "flock", side_effect=BlockingIOError),
                patch.object(runner, "charges") as run,
                patch("builtins.print"),
            ):
                self.assertEqual(agent_run.main(["charges"]), 0)
            run.assert_not_called()
            outcome = json.loads((home / "charges_outcome.json").read_text(encoding="utf-8"))
            self.assertEqual(outcome["reason"], "busy")
