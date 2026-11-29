from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from flightcostapp.agent_budget import Budget, BudgetError, MONTH_USD


OCTOBER = datetime(2025, 10, 31, 20, tzinfo=timezone.utc)
NOVEMBER = datetime(2025, 11, 1, 1, tzinfo=timezone.utc)


def row(run, cost, *, at=OCTOBER, status="ok"):
    return {"run": run, "ts": at.isoformat(), "status": status, "cost_usd": cost}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.ledger = self.home / "ledger.jsonl"
        self.budget = Budget(self.home)

    def seed(self, *rows):
        self.ledger.write_text("".join(json.dumps(entry) + "\n" for entry in rows), "utf-8")

    def test_legacy_rows_and_read_only_snapshot(self):
        empty, history = self.budget.snapshot(OCTOBER)
        self.assertEqual(empty.as_dict(), {"spent": 0, "reserved": 0, "available": MONTH_USD,
                                           "limit": MONTH_USD, "reconciliation": None})
        self.assertEqual(history, [])
        self.assertEqual(list(self.home.iterdir()), [])
        legacy = {"ts": "2025-11-01T00:05:00+03:00", "cost_usd": "3.14"}
        stale = {"ts": "2025-09-30T23:59:00", "cost_usd": "unknown"}
        hold = row("legacy-hold", 2, status="running")
        self.seed(legacy, stale, hold)
        original = self.ledger.read_bytes()

        state, history = self.budget.snapshot(OCTOBER)

        self.assertEqual((state.spent, state.reserved, state.available), (3.14, 2, 74.86))
        self.assertEqual(history, [legacy, stale, hold])
        self.assertEqual(self.ledger.read_bytes(), original)
        self.assertEqual(list(self.home.iterdir()), [self.ledger])

    def test_retry_holds_are_independent_and_settlement_uses_exact_run_id(self):
        self.assertTrue(self.budget.reserve(row("name", 2), now=OCTOBER))
        self.assertTrue(self.budget.reserve(row("name-retry", 2), now=OCTOBER))
        with self.assertRaises(BudgetError):
            self.budget.reserve(row("name-retry", 2), now=OCTOBER)
        self.budget.settle(row("name", 0.3))
        with self.assertRaises(BudgetError):
            self.budget.settle(row("name", 0))
        with self.assertRaises(BudgetError):
            self.budget.settle(row("missing", 0))

        state, history = self.budget.snapshot(OCTOBER)

        self.assertEqual((state.spent, state.reserved, state.available), (0.3, 2, 77.7))
        self.assertEqual([(h["run"], h["status"]) for h in history], [("name", "ok"), ("name-retry", "running")])
        self.assertEqual(history[0]["started_at"], OCTOBER.isoformat())

    def test_parallel_processes_can_reserve_only_up_to_the_exact_limit(self):
        script = """
import sys
from datetime import datetime
from pathlib import Path
from flightcostapp.agent_budget import Budget
home, run, now = sys.argv[1:]
assert sys.stdin.readline() == 'start\\n'
print(int(Budget(Path(home), 0.3).reserve({'run': run, 'cost_usd': 0.1}, now=datetime.fromisoformat(now))))
"""
        processes = [subprocess.Popen([sys.executable, "-c", script, str(self.home), str(i), OCTOBER.isoformat()],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for i in range(7)]
        try:
            for process in processes:
                process.stdin.write("start\n")
                process.stdin.flush()
            admitted = []
            for process in processes:
                result, error = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, error)
                admitted.append(int(result))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

        self.assertEqual(sum(admitted), 3)
        state = Budget(self.home, 0.3).read(OCTOBER)
        self.assertEqual((state.spent, state.reserved, state.available), (0, 0.3, 0))
        self.assertFalse(state.can_reserve(0))

    def test_reconciliation_sets_accounted_base_and_keeps_active_holds(self):
        first = row("before", 2.5)
        self.seed(first)
        first_cutoff = OCTOBER.replace(hour=21)
        self.assertTrue(self.budget.reserve(row("overlap", 2), now=OCTOBER))
        self.assertTrue(self.budget.reserve(row("orphan", 3), now=OCTOBER))
        self.budget.reconcile(6.8, 5.125, at=first_cutoff)
        self.assertEqual((self.budget.read(OCTOBER).spent, self.budget.read(OCTOBER).reserved), (6.8, 5))
        self.budget.settle(row("overlap", 0.3, at=OCTOBER.replace(hour=22)))
        old_content = self.ledger.read_bytes()
        self.budget.reconcile(6.8, 5.125, at=first_cutoff)
        self.assertEqual(self.ledger.read_bytes(), old_content)

        state, history = self.budget.snapshot(OCTOBER)

        self.assertEqual((state.spent, state.reserved, state.available), (7.1, 3, 69.9))
        self.assertEqual(state.as_dict()["reconciliation"], {"at": first_cutoff.isoformat(),
                                                            "accounted_usd": 6.8, "platform_usd": 5.125})
        self.assertEqual(history[0], first)
        self.assertEqual(len(history), 3)
        marker = json.loads(old_content.splitlines()[-1])
        self.assertEqual(float(marker["platform_usd"]), 5.125)
        self.budget.reconcile(7.6, 6.7, at=OCTOBER.replace(hour=23))
        self.assertEqual(self.budget.read(OCTOBER).spent, 7.6)
        with self.assertRaises(BudgetError):
            self.budget.reconcile(0, 0, at=first_cutoff)

    def test_rollover_and_late_completion_charge_original_utc_month(self):
        self.assertTrue(self.budget.reserve(row("cross-month", 2), now=OCTOBER))
        self.budget.reconcile(8, 6, at=OCTOBER.replace(hour=21))
        self.assertEqual(self.budget.read(NOVEMBER).available, MONTH_USD)
        self.budget.settle(row("cross-month", 0.5, at=NOVEMBER))

        before = self.budget.read(OCTOBER)
        after = self.budget.read(NOVEMBER)

        self.assertEqual((before.spent, before.reserved), (8.5, 0))
        self.assertEqual((after.spent, after.reserved), (0, 0))

    def test_corrupt_current_amount_fails_closed_and_preserves_file(self):
        self.seed(row("unknown", "unknown"))
        original = self.ledger.read_bytes()
        self.assertIsNone(self.budget.read(OCTOBER).available)
        self.assertFalse(self.budget.read(OCTOBER).can_reserve(0.1))
        with self.assertRaises(BudgetError):
            self.budget.reserve(row("next", 0.1), now=OCTOBER)
        with self.assertRaises(BudgetError):
            self.budget.reconcile(10, 7, at=OCTOBER)
        self.assertEqual(self.ledger.read_bytes(), original)

    def test_unsafe_paths_and_oversize_ledgers_fail_closed(self):
        unrelated = self.home / "other.jsonl"
        unrelated.write_text(json.dumps(row("other", 9)) + "\n", "utf-8")
        self.ledger.symlink_to(unrelated)
        self.assertIsNone(self.budget.read(OCTOBER).spent)
        with self.assertRaises(BudgetError):
            self.budget.reserve(row("next", 1), now=OCTOBER)
        self.assertEqual(json.loads(unrelated.read_text("utf-8")), row("other", 9))
        self.ledger.unlink()
        self.seed(row("legacy", 9))
        with patch("flightcostapp.agent_budget._MAX_LEDGER_BYTES", 2):
            self.assertIsNone(self.budget.read(OCTOBER).spent)
            with self.assertRaises(BudgetError):
                self.budget.reserve(row("next", 1), now=OCTOBER)

    def test_interrupted_replacement_keeps_the_original_file(self):
        self.seed(row("existing", 0.2))
        original = self.ledger.read_bytes()
        with patch("flightcostapp.agent_budget.os.replace", side_effect=OSError("rename failed")):
            with self.assertRaises(BudgetError):
                self.budget.reserve(row("next", 1), now=OCTOBER)

        self.assertEqual(self.ledger.read_bytes(), original)
        self.assertEqual(list(self.home.iterdir()), [self.ledger])
        self.assertEqual(self.budget.read(OCTOBER).spent, 0.2)

    def test_reconciliation_cli(self):
        now = datetime.now(timezone.utc)
        command = [sys.executable, "-m", "flightcostapp.agent_budget"]
        subprocess.run(command + ["reconcile", "--home", str(self.home), "--accounted", "7.65",
                                  "--platform", "6.111", "--at", now.isoformat()],
                       check=True, capture_output=True, text=True)

        self.assertEqual(self.budget.read(now).spent, 7.65)
        status = subprocess.run(command + ["status", "--home", str(self.home)],
                                check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(status.stdout)["limit"], MONTH_USD)


if __name__ == "__main__":
    unittest.main()
