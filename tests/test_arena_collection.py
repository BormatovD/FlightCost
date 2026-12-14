"""Arena collection uses the existing agent budget and saves drafts only."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flightcostapp.arena_collection import run_queue
from flightcostapp.arena_collection_contract import MAX_COLLECTION_INPUT_BYTES, prepare_batches, validate_draft
from tools.export_arena_collection_known import build_known


ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "data" / "industry-arena"
QUEUE = DIRECTORY / "collection-queue.json"
SNAPSHOT = DIRECTORY / "collection-known.json"


def target(slug, **fields):
    return {"slug": slug, "name": slug, "source_hints": [
        {"url": "https://data.airline.org/annual-report.pdf", "kind": "document"},
    ], **fields}


def gap(metric="revenue", period_kind="year", end="2025-12-31", **fields):
    return {"metric": metric, "period_kind": period_kind, "end": end, **fields}


def accepted_row(metric="revenue", period="year", end="2024-12-31", **fields):
    return {"metric": metric, "period": period, "end": end,
            "source": {"url": "https://data.airline.org/accepted.pdf"}, **fields}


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
        if callable(outcome):
            draft = outcome(received)
        else:
            draft = disclosed_gaps(received) if outcome == "empty" else disclosed_values(received)
        (workspace / "out" / "collection.json").write_text(json.dumps(draft), encoding="utf-8")
        return {"status": "ok"}


class ArenaCollection(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(TemporaryDirectory())
        self.queue_path = Path(work) / "queue.json"
        self.snapshot_path = Path(work) / "snapshot.json"
        self.snapshot = {"schema": 1, "organizations": []}
        template = json.loads(QUEUE.read_text())
        self.queue = {key: template[key] for key in ("schema", "acceptance", "profiles", "instructions")}
        self.queue.update(as_of="2026-11-30", accepted_organizations=["accepted-pilot"], batches=[
            self.batch(batch_id, [target(batch_id), *extra])
            for batch_id, extra in [
                ("complete", [target("accepted-pilot")]), ("empty-one", []), ("empty-two", []),
                ("failed-one", []), ("failed-two", []),
            ]
        ])
        self.write_inputs()

    def batch(self, batch_id, organizations, category="airlines"):
        return {"id": batch_id, "category": category, "priority": "P0", "status": "ready",
                "objective": "Collect a published financial result", "organizations": organizations}

    def write_inputs(self):
        self.queue_path.write_text(json.dumps(self.queue))
        self.snapshot_path.write_text(json.dumps(self.snapshot))

    def assignments(self):
        return prepare_batches(self.queue, self.snapshot)

    def test_curated_queue_and_snapshot_form_assignments_with_primary_starts(self):
        queue = json.loads(QUEUE.read_text(encoding="utf-8"))
        snapshot = SNAPSHOT.read_text(encoding="utf-8")
        arena = json.loads((ROOT / "flightcostapp" / "web" / "arena-data.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot, build_known(queue, arena),
                         "Run python tools/export_arena_collection_known.py after updating the Arena data")
        assignments = prepare_batches(queue, json.loads(snapshot))
        self.assertTrue(assignments)
        self.assertTrue(all(org.get("source_hints") for batch in assignments for org in batch["organizations"]))
        nearest = [batch for batch in assignments if not batch["id"].startswith("history-")]
        history = assignments[len(nearest):]
        self.assertEqual(assignments[:len(nearest)], nearest)
        self.assertEqual(len(nearest), 35)
        self.assertEqual(sum(len(org["gaps"]) for batch in nearest for org in batch["organizations"]), 760)
        self.assertTrue({"gaps-airlines-china-north", "gaps-airlines-china-south-cathay"}.isdisjoint(
            batch["id"] for batch in assignments))
        self.assertTrue(history)
        categories = {
            batch["category"] for batch in history for org in batch["organizations"]
            if any(gap["end"].startswith("2021-") for gap in org["gaps"])
        }
        self.assertEqual(categories, {"airlines", "manufacturers", "lessors", "mro"})
        self.assertLessEqual(QUEUE.stat().st_size, MAX_COLLECTION_INPUT_BYTES)
        self.assertLessEqual(SNAPSHOT.stat().st_size, MAX_COLLECTION_INPUT_BYTES)

    def test_legacy_queue_skips_accepted_pilot(self):
        work = self.assignments()
        self.assertEqual(len(work), 5)
        targets = {row["slug"] for item in work for row in item["organizations"]}
        self.assertEqual(targets, {"complete", "empty-one", "empty-two", "failed-one", "failed-two"})

    def test_explicit_queue_keeps_only_exact_unfilled_gaps(self):
        open_actual = gap("operating_expenses", end="2023-12-31")
        self.queue["batches"] = [self.batch("explicit", [
            target("accepted-pilot", gaps=[gap("operating_expenses"), open_actual]),
            target("all-accepted", gaps=[gap("revenue")]),
            target("empty", gaps=[]),
        ])]
        self.snapshot["organizations"] = [
            {"id": "accepted-pilot", "observations": [
                accepted_row("operating_expense", end="2025-12-31"),
            ]},
            {"id": "all-accepted", "observations": [accepted_row(end="2025-12-31")]},
        ]
        assignment, = self.assignments()
        self.assertEqual(assignment["organizations"], [target("accepted-pilot", gaps=[open_actual])])
        self.assertEqual(len(self.queue["batches"][0]["organizations"][0]["gaps"]), 2)

    def test_snapshot_marker_and_plans_preserve_kind_and_exact_family(self):
        open_end = "2028-12-31"
        backlog_year = gap("backlog")
        different_family = gap("backlog", "snapshot", family="B737")
        undated_total = gap("production_rate", "plan", open_end)
        later_plan = gap("production_rate", "plan", open_end, family="A350")
        self.queue["batches"] = [self.batch("explicit", [
            target("manufacturer", gaps=[
                backlog_year, different_family, gap("backlog", "snapshot"),
                gap("production_rate", "plan", open_end, family="total"), undated_total, later_plan,
            ]),
        ], "manufacturers")]
        self.snapshot["organizations"] = [{
            "id": "manufacturer",
            "observations": [accepted_row("backlog", "snapshot", "2025-12-31", annualSnapshot=True)],
            "plans": [
                accepted_row("production_rate", "plan", open_end, family="total", issued="2026-10-28"),
                accepted_row("production_rate", "plan", open_end, family="A350", issued="2026-12-02"),
            ],
        }]
        assignment, = self.assignments()
        self.assertEqual(assignment["organizations"][0]["gaps"],
                         [backlog_year, different_family, undated_total, later_plan])
        self.assertEqual(assignment["known"]["manufacturer"][0]["issued"], "2026-10-28")

    def test_rejects_malformed_and_duplicate_queue_gaps(self):
        for gaps in (
            None,
            [gap("not_in_profile")],
            [gap(period_kind="yoy")],
            [gap(end="2025-02-29")],
            [gap(end="2027-01-01")],
            [gap(family=[])],
            [gap(famliy="B737")],
            [gap("operating_expenses"), gap("operating_expense", family=None)],
            [gap(period_kind="quarter", end="2025-09-30", start="2025-01-01")],
            [gap(period_kind="quarter", fourth_quarter=True)],
        ):
            with self.subTest(gaps=gaps):
                self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=gaps)])]
                with self.assertRaisesRegex(ValueError, "gap"):
                    self.assignments()

    def test_multiple_batches_share_an_issuer_only_for_disjoint_keys(self):
        quarter = gap(period_kind="quarter", end="2021-09-30", start="2021-07-01")
        previous = gap(end="2021-12-31", start="2021-01-01")
        first = self.batch("first", [target("carrier", gaps=[quarter])])
        second = self.batch("second", [target("carrier", gaps=[previous])])
        self.queue["batches"] = [first, second]
        self.assertEqual([assignment["id"] for assignment in self.assignments()], ["first", "second"])
        second["organizations"][0]["gaps"] = [{**quarter, "start": "2021-07-02"}]
        with self.assertRaisesRegex(ValueError, "overlapping assignments"):
            self.assignments()
        second["organizations"][0].pop("gaps")
        with self.assertRaisesRegex(ValueError, "overlapping assignments"):
            self.assignments()

    def test_historical_quarter_rejects_cumulative_or_different_dates(self):
        quarter = gap(period_kind="quarter", end="2021-09-30", start="2021-07-01")
        self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=[quarter])])]
        assignment, = self.assignments()
        draft = disclosed_values(assignment)
        record = draft["records"][0]
        record.update(period_kind="quarter", end="2021-09-30", start="2021-01-01")
        with self.assertRaisesRegex(ValueError, "quarterly record"):
            validate_draft(draft, assignment)
        record["start"] = "2021-07-02"
        with self.assertRaisesRegex(ValueError, "assigned start date"):
            validate_draft(draft, assignment)
        record["start"] = quarter["start"]
        self.assertEqual(validate_draft(draft, assignment), draft)

    def test_calculated_fourth_quarter_requires_comparable_full_year_and_nine_months(self):
        quarter = gap(period_kind="quarter", end="2021-03-31", start="2021-01-01", fourth_quarter=True)
        self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=[quarter])])]
        assignment, = self.assignments()
        draft = disclosed_values(assignment)
        record = draft["records"][0]
        record.update(period_kind="quarter", end=quarter["end"], start=quarter["start"])
        observation = record["observations"][0]
        self.assertEqual(validate_draft(draft, assignment), draft)
        operand = {key: observation[key] for key in ("metric", "unit", "currency", "source")}
        operand.update(start="2020-04-01", scope_key=record["scope_key"])
        observation.update(calculated=True, formula="FY revenue minus first nine months", inputs=[
            {**operand, "period_kind": "year", "end": "2021-03-31", "value": 20_000_000},
            {**operand, "period_kind": "ytd", "end": "2020-12-31", "value": 8_000_000},
        ])
        self.assertEqual(validate_draft(draft, assignment), draft)
        for field, value, error in (
            ("period_kind", "half", "full-year and nine-month inputs"),
            ("end", "2020-09-30", "first nine months"),
            ("scope_key", "subsidiary", "share metric, reporting scope"),
            ("currency", "CAD", "share metric, reporting scope"),
            ("value", 9_000_000, "full year minus nine months"),
        ):
            with self.subTest(field=field):
                invalid = deepcopy(draft)
                invalid["records"][0]["observations"][0]["inputs"][1][field] = value
                with self.assertRaisesRegex(ValueError, error):
                    validate_draft(invalid, assignment)
        for flag, error in (("true", "calculated must be a boolean"), (1, "calculated must be a boolean"),
                            (False, "must be marked calculated")):
            with self.subTest(calculated=flag):
                invalid = deepcopy(draft)
                invalid["records"][0]["observations"][0]["calculated"] = flag
                with self.assertRaisesRegex(ValueError, error):
                    validate_draft(invalid, assignment)
        self.queue["batches"][0]["organizations"][0]["gaps"][0]["metric"] = "fleet_size"
        assignment, = self.assignments()
        observation.update(metric="fleet_size", unit="aircraft", currency=None)
        for item in observation["inputs"]:
            item.update(metric="fleet_size", unit="aircraft", currency=None)
        with self.assertRaisesRegex(ValueError, "requires an additive metric"):
            validate_draft(draft, assignment)

    def test_draft_rejects_wrong_metric_date_kind_family_and_repeated_pending_key(self):
        self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=[gap()])])]
        assignment, = self.assignments()
        for record_fields, observation_fields in (
            ({}, {"metric": "operating_expenses"}),
            ({"start": "2024-01-01", "end": "2024-12-31"}, {}),
            ({"period_kind": "ytd"}, {}),
            ({}, {"family": "B737"}),
        ):
            with self.subTest(record=record_fields, observation=observation_fields):
                draft = disclosed_values(assignment)
                draft["records"][0].update(record_fields)
                draft["records"][0]["observations"][0].update(observation_fields)
                with self.assertRaisesRegex(ValueError, "outside assigned gaps"):
                    validate_draft(draft, assignment)
        draft = disclosed_values(assignment)
        draft["records"].append({**draft["records"][0], "scope_key": "subsidiary"})
        with self.assertRaisesRegex(ValueError, "duplicate observation"):
            validate_draft(draft, assignment)

    def test_draft_filters_accepted_observation_from_a_mixed_record(self):
        self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=[gap()])])]
        self.snapshot["organizations"] = [{"id": "carrier", "observations": [
            accepted_row("operating_expense", end="2025-12-31"),
        ]}]
        assignment, = self.assignments()
        draft = disclosed_values(assignment)
        observations = draft["records"][0]["observations"]
        observations.append({**observations[0], "metric": "operating_expenses"})
        checked = validate_draft(draft, assignment)
        self.assertEqual(checked["records"][0]["observations"], observations[:1])
        self.assertEqual(checked["missing"], [])

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_discards_known_row_beyond_prompt_limit_and_resumes_with_clean_draft(self, prefetch):
        first = target("echoed", gaps=[gap()])
        second = target("found", gaps=[gap()])
        closed = target("closed", gaps=[gap()])
        self.queue["as_of"] = "2026-12-01"
        self.queue["batches"] = [self.batch("explicit", [first, second, closed])]
        self.snapshot["organizations"] = [
            {"id": "echoed", "observations": [
                accepted_row(end=f"{year}-12-31") for year in range(1976, 2025)
            ]},
            {"id": "closed", "observations": [accepted_row(end="2025-12-31", source=None)]},
        ]
        self.write_inputs()

        def result(assignment):
            self.assertEqual(assignment["organizations"], [first, second])
            self.assertEqual(len(assignment["known"]["echoed"]), 48)
            self.assertTrue(all(row["end"] != "1976-12-31" for row in assignment["known"]["echoed"]))
            draft = disclosed_values(assignment)
            draft["records"][0].update(start="1976-01-01", end="1976-12-31")
            found = disclosed_values({**assignment, "organizations": [second]})
            draft["records"].extend(found["records"])
            draft["missing"].clear()
            return draft

        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            runner.outcome["explicit"] = result
            previous = runner.home / "drafts" / "industry-arena" / "2026-11-30"
            previous.mkdir(parents=True)
            (previous / "explicit.json").write_text("previous edition")
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 1)
            output = previous.parent / "2026-12-01" / "explicit.json"
            original = output.read_bytes()
            draft = json.loads(original)
            self.assertEqual([row["slug"] for row in draft["records"]], ["found"])
            self.assertEqual(len(draft["missing"]), 1)
            self.assertEqual(draft["missing"][0]["slug"], "echoed")
            self.assertEqual(draft["missing"][0]["reason"], "scope_mismatch")
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 0)
            self.assertEqual(runner.started, ["explicit"])
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual((previous / "explicit.json").read_text(), "previous edition")

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_duplicate_only_draft_stays_pending_and_closed_batch_never_runs(self, prefetch):
        self.queue["batches"] = [
            self.batch("explicit", [target("echoed", gaps=[gap(end="2024-12-31")])]),
            self.batch("fully-accepted", [target("closed", gaps=[gap()])]),
        ]
        self.snapshot["organizations"] = [
            {"id": "echoed", "observations": [accepted_row(end="2025-12-31")]},
            {"id": "closed", "observations": [accepted_row(end="2025-12-31")]},
        ]
        self.write_inputs()
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 0)
            root = runner.home / "drafts" / "industry-arena" / self.queue["as_of"]
            state = json.loads((root / "_state.json").read_text())
            self.assertEqual(state["queued"], ["explicit"])
            self.assertEqual(state["finished"], [])
            self.assertEqual(state["failed"], {})
            draft = json.loads((root / "explicit.json").read_text())
            self.assertEqual(draft["records"], [])
            self.assertEqual(validate_draft(draft, self.assignments()[0]), draft)
            self.assertEqual(runner.started, ["explicit"])

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_resume_only_collects_remaining_and_keeps_full_queue_visible(self, prefetch):
        assignments = {item["id"]: item for item in self.assignments()}
        complete = "complete"
        empty = ["empty-one", "empty-two"]
        failed = ["failed-one", "failed-two"]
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

            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 4)
            result = json.loads(status.read_text())
            self.assertEqual(result["queued"], list(assignments))
            self.assertEqual(set(result["finished"]), set(assignments))
            self.assertEqual(result["failed"], {})
            self.assertEqual(runner.started, [batch for batch in assignments if batch != complete])
            self.assertEqual((root / f"{complete}.json").read_bytes(), prior[complete])
            self.assertEqual({path.read_bytes() for path in (root / "history").glob("*.json")},
                             {prior[batch] for batch in empty})
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 0)
            self.assertEqual(len(runner.started), 4)

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_empty_retry_stays_pending_and_failed_retry_keeps_gaps(self, prefetch):
        first = self.assignments()[0]["id"]
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            runner.outcome[first] = "empty"
            root = runner.home / "drafts" / "industry-arena" / "2026-11-30"
            status = root / "_state.json"
            draft = root / f"{first}.json"

            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, only=first), 0)
            gaps = draft.read_bytes()
            self.assertTrue(json.loads(gaps)["missing"])
            checkpoint = json.loads(status.read_text())
            self.assertIn(first, checkpoint["queued"])
            self.assertNotIn(first, checkpoint["finished"])
            self.assertNotIn(first, checkpoint["failed"])

            runner.outcome[first] = "error"
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, only=first), 0)
            self.assertIn(first, json.loads(status.read_text())["failed"])
            self.assertEqual(draft.read_bytes(), gaps)

            runner.outcome.clear()
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, only=first), 1)
            self.assertEqual(json.loads(status.read_text())["finished"], [first])
            self.assertTrue(json.loads(draft.read_bytes())["records"])
            self.assertEqual([path.read_bytes() for path in (root / "history").glob("*.json")], [gaps])
            self.assertEqual(runner.started, [first] * 3)
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, only=first), 0)

    def test_stops_before_model_call_when_budget_unavailable(self):
        with TemporaryDirectory() as work:
            runner = AgentFixture(work, allowed=False)
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path), 0)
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

    @patch("flightcostapp.arena_collection._prepare_sources")
    def test_scheduled_runs_attempt_two_fresh_batches_and_preserve_manual_retry(self, prefetch):
        self.queue["batches"] = [self.batch(bid, [target(bid, gaps=[gap()])])
                                 for bid in ("alpha", "beta", "gamma", "delta")]
        self.write_inputs()
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            runner.outcome.update(alpha="empty", beta="error")
            root = runner.home / "drafts" / "industry-arena" / self.queue["as_of"]
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True), 0)
            self.assertEqual(runner.started, ["alpha", "beta"])
            empty = (root / "alpha.json").read_bytes()
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True), 2)
            self.assertEqual(runner.started, ["alpha", "beta", "delta", "gamma"])
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True), 0)
            self.assertEqual(len(runner.started), 4)
            state = json.loads((root / "_state.json").read_text())
            self.assertEqual(state["attempted"], ["alpha", "beta", "delta", "gamma"])
            self.assertEqual(state["finished"], ["delta", "gamma"])
            self.assertIn("beta", state["failed"])
            self.assertEqual((root / "alpha.json").read_bytes(), empty)

            del runner.outcome["alpha"]
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, only="alpha"), 1)
            self.assertEqual(runner.started[-1], "alpha")
            self.assertEqual([path.read_bytes() for path in (root / "history").glob("*.json")], [empty])

    def test_scheduled_run_rejects_broad_legacy_queue(self):
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            with self.assertRaisesRegex(ValueError, "явно проверенными пробелами"):
                run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True)
            self.assertEqual(runner.started, [])

    def test_scheduled_run_waits_for_review_of_missing_cost(self):
        self.queue["batches"] = [self.batch("explicit", [target("carrier", gaps=[gap()])])]
        self.write_inputs()
        with TemporaryDirectory() as work:
            runner = AgentFixture(work)
            root = runner.home / "drafts" / "industry-arena" / self.queue["as_of"]
            root.mkdir(parents=True)
            status = root / "_state.json"
            status.write_text(json.dumps({"stop": "missing_cost", "attempted": []}))
            self.assertEqual(run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True), 0)
            self.assertEqual(json.loads(status.read_text())["stop"], "missing_cost")
            self.assertEqual(runner.started, [])
            status.write_text("malformed")
            with self.assertRaisesRegex(ValueError, "до проверки контрольного файла"):
                run_queue(runner, self.queue_path, self.snapshot_path, scheduled=True)
            self.assertEqual(runner.started, [])


if __name__ == "__main__":
    unittest.main()
