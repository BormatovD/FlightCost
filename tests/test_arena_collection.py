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


class AgentFixture:
    def __init__(self, base, *, allowed=True):
        self.home = Path(base)
        self.allowed = allowed
        self.stop = False
        self.stop_reason = None
        self.started = []

    def budget_ok(self, job):
        return self.allowed

    def workspace(self, job, tag):
        ws = self.home / "runs" / tag
        (ws / "in").mkdir(parents=True)
        (ws / "out").mkdir()
        return ws

    def exec(self, job, workspace, task, model):
        received = json.loads((workspace / "in" / "assignment.json").read_text())
        self.started.append(received["id"])
        (workspace / "out" / "collection.json").write_text(json.dumps(disclosed_gaps(received)))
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
        first = self.assignments()[0]["id"]
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT, only=first), 1)
            status = runner.home / "drafts" / "industry-arena" / "2026-11-30" / "_state.json"
            result = json.loads(status.read_text())
            self.assertEqual(len(result["queued"]), 12)
            self.assertEqual(result["finished"], [first])
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT), 11)
            self.assertEqual(len(runner.started), 12)
            self.assertEqual(run_queue(runner, QUEUE, SNAPSHOT), 0)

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
