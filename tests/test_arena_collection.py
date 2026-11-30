"""Arena collection uses the existing agent budget and saves drafts only."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flightcostapp.arena_collection import run_queue
from flightcostapp.arena_collection_contract import prepare_batches, validate_draft


DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "industry-arena"
QUEUE = DIRECTORY / "collection-queue.json"
SNAPSHOT = DIRECTORY / "collection-known.json"


def disclosed_gaps(assignment):
    return {
        "assignment_id": assignment["id"],
        "organizations": [{"slug": row["slug"], "name": row["name"], "category": assignment["category"]}
                          for row in assignment["organizations"]],
        "records": [],
        "missing": [{"slug": row["slug"], "metric": "revenue", "reason": "not_disclosed",
                     "detail": "Report omits this value for the requested scope.",
                     "attempted_sources": [row["source_hints"][0]["url"]]}
                    for row in assignment["organizations"]],
        "search_log": [],
    }


def disclosed_values(assignment):
    draft = disclosed_gaps(assignment)
    target = assignment["organizations"][0]
    draft["missing"].pop(0)
    draft["records"].append({
        "slug": target["slug"], "start": "2025-01-01", "end": "2025-12-31",
        "period_kind": "year", "scope": "Consolidated annual results", "scope_key": "group",
        "observations": [{
            "metric": "revenue", "value": 12_000_000, "unit": "currency", "currency": "USD",
            "definition": "Revenue in published reporting currency", "comparability_group": None,
            "source": {"url": target["source_hints"][0]["url"], "title": "Annual results",
                       "published_at": "2026-03-01", "locator": "Annual results, p. 6", "evidence": "Revenue, USD 12m"},
        }],
    })
    return draft


class AgentFixture:
    def __init__(self, base, *, allowed=True):
        self.home = Path(base)
        self.allowed = allowed
        self.stop = False
        self.stop_reason = None
        self.started = []
        self.outcome = {}

    def budget_ok(self, job):
        return self.allowed

    def workspace(self, job, tag):
        ws = self.home / "runs" / f"{len(self.started)}-{tag}"
        (ws / "in").mkdir(parents=True)
        (ws / "out").mkdir()
        return ws

    def exec(self, job, workspace, task, model):
        received = json.loads((workspace / "in" / "assignment.json").read_text())
        self.started.append(received["id"])
        outcome = self.outcome.get(received["id"])
        if outcome == "error":
            return {"status": "error"}
        draft = disclosed_gaps(received) if outcome == "empty" else disclosed_values(received)
        (workspace / "out" / "collection.json").write_text(json.dumps(draft), encoding="utf-8")
        return {"status": "ok"}


class ArenaCollection(unittest.TestCase):
    def assignments(self):
        return prepare_batches(json.loads(QUEUE.read_text()), json.loads(SNAPSHOT.read_text()))

    def test_curated_queue_skips_accepted_pilots_and_has_primary_starts(self):
        work = self.assignments()
        self.assertEqual(len(work), 12)
        targets = {row["slug"]: row["source_hints"] for item in work for row in item["organizations"]}
        self.assertEqual(len(targets), 40)
        self.assertFalse({"atr", "avolon", "sia-engineering"} & targets.keys())
        self.assertTrue(all(targets.values()))

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_resume_only_collects_remaining_and_keeps_full_queue_visible(self, prefetch):
        assignments = {item["id"]: item for item in self.assignments()}
        complete = "manufacturers-new"
        empty = ["airlines-local-registry", "mro-focused", "airlines-africa"]
        failed = ["manufacturers-commercial-finance", "airlines-asia-calendar", "airlines-asia-other",
                  "airlines-middle-east", "lessors-fleet-leading"]
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            root = runner.home / "drafts" / "industry-arena" / "2026-11-30"
            root.mkdir(parents=True)
            status = root / "_state.json"
            status.write_text(json.dumps({
                "queued": list(assignments), "finished": [complete, *empty],
                "failed": dict.fromkeys(failed, "previous attempt failed"), "running": None, "stop": "missing_cost",
            }))
            prior = {}
            for batch in (complete, *empty):
                draft = disclosed_values(assignments[batch]) if batch == complete else disclosed_gaps(assignments[batch])
                prior[batch] = json.dumps(draft, indent=4).encode()
                (root / f"{batch}.json").write_bytes(prior[batch])

            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT), 11)
            result = json.loads(status.read_text())
            self.assertEqual(result["queued"], list(assignments))
            self.assertEqual(set(result["finished"]), set(assignments))
            self.assertEqual(result["failed"], {})
            self.assertEqual(runner.started, [batch for batch in assignments if batch != complete])
            self.assertEqual((root / f"{complete}.json").read_bytes(), prior[complete])
            self.assertEqual({path.read_bytes() for path in (root / "history").glob("*.json")},
                             {prior[batch] for batch in empty})
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT), 0)
            self.assertEqual(len(runner.started), 11)

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_empty_retry_stays_pending_and_failed_retry_keeps_gaps(self, prefetch):
        first = self.assignments()[0]["id"]
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            runner.outcome[first] = "empty"
            root = runner.home / "drafts" / "industry-arena" / "2026-11-30"
            status = root / "_state.json"
            draft = root / f"{first}.json"

            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT, only=first), 0)
            gaps = draft.read_bytes()
            self.assertTrue(json.loads(gaps)["missing"])
            checkpoint = json.loads(status.read_text())
            self.assertIn(first, checkpoint["queued"])
            self.assertNotIn(first, checkpoint["finished"])
            self.assertNotIn(first, checkpoint["failed"])

            runner.outcome[first] = "error"
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT, only=first), 0)
            self.assertIn(first, json.loads(status.read_text())["failed"])
            self.assertEqual(draft.read_bytes(), gaps)

            runner.outcome.clear()
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT, only=first), 1)
            self.assertEqual(json.loads(status.read_text())["finished"], [first])
            self.assertTrue(json.loads(draft.read_bytes())["records"])
            self.assertEqual([path.read_bytes() for path in (root / "history").glob("*.json")], [gaps])
            self.assertEqual(runner.started, [first] * 3)
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT, only=first), 0)

    def test_stops_before_model_call_when_budget_unavailable(self):
        with TemporaryDirectory() as work:
            runner = AgentFixture(work, allowed=False)
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT), 0)
            status = runner.home / "drafts" / "industry-arena" / "2026-11-30" / "_state.json"
            self.assertEqual(json.loads(status.read_text())["stop"], "budget")
            self.assertEqual(runner.started, [])

    def test_rejects_unassigned_organization_and_private_evidence_url(self):
        assignment = self.assignments()[0]
        draft = disclosed_gaps(assignment)
        draft["missing"][0]["attempted_sources"] = ["https://127.0.0.1/report.pdf"]
        with self.assertRaisesRegex(ValueError, "public HTTPS"):
            validate_draft(draft, assignment)
        draft = disclosed_gaps(assignment)
        draft["missing"][0]["slug"] = "unassigned"
        with self.assertRaisesRegex(ValueError, "unassigned"):
            validate_draft(draft, assignment)


if __name__ == "__main__":
    unittest.main()
