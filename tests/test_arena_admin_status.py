"""Private Telegram dashboard status for Arena collection."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flightcostapp.admin_status import _arena_collector, build_snapshot


NOW = datetime(2026, 11, 30, 22, tzinfo=timezone.utc)
EDITION = "2026-11-30"
ACTIVE_QUEUE = ["europe", "asia", "africa"]


class ArenaAdminStatus(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "agent"
        self.checkpoint = self.home / "drafts" / "industry-arena" / EDITION / "_state.json"
        self.checkpoint.parent.mkdir(parents=True)
        self.queue = self.root / "collection-queue.json"
        policy = dict.fromkeys(("draft_keys", "required_record_fields", "required_observation_fields",
                                "required_source_fields", "required_gap_fields", "gap_reason_codes"), [])
        policy["status_values"] = ["ready"]
        self.queue.write_text(json.dumps({
            "schema": 1, "as_of": EDITION, "acceptance": policy, "instructions": ["Use primary documents."],
            "profiles": {"airlines": {"metrics": ["revenue"], "instructions": ["Check the reporting date."]}},
            "accepted_organizations": ["finished-pilot"],
            "batches": [
                self.batch("africa", "P2", "nairobi"),
                self.batch("europe", "P0", "helsinki", "paris", "finished-pilot"),
                self.batch("asia", "P1", "tokyo"),
            ],
        }))
        self.queue.with_name("collection-known.json").write_text(json.dumps({"schema": 1, "organizations": []}))

    @staticmethod
    def batch(batch_id, priority, *slugs):
        return {"id": batch_id, "priority": priority, "category": "airlines", "status": "ready",
                "objective": "Prepare a draft", "organizations": [{"slug": slug, "name": slug} for slug in slugs]}

    def write_state(self, *, hour=20, **fields):
        self.checkpoint.write_text(json.dumps({"queued": ACTIVE_QUEUE, "finished": [], "failed": {},
                                               "running": None, "stop": None, **fields}))
        epoch = NOW.replace(hour=hour).timestamp()
        os.utime(self.checkpoint, (epoch, epoch))

    def status(self, service_state="inactive", **fields):
        with patch("flightcostapp.admin_status._properties", return_value={"ActiveState": service_state, **fields}):
            return _arena_collector(self.home, NOW, self.queue)

    def test_idle_uses_reviewed_denominators_and_excludes_accepted_pilot(self):
        result = self.status()
        self.assertEqual((result["status"], result["reason"], result["queue_date"]), ("ready", None, EDITION))
        self.assertEqual(result["batches"], {"total": 3, "pending": 3, "finished": 0, "failed": 0, "running": 0})
        self.assertEqual(result["organizations"]["pending"], 4)
        self.assertIsNone(result["updated_at"])
        self.assertIsNone(result["current"])

    def test_active_batch_counts_targets_and_emits_only_known_fields(self):
        self.write_state(finished=["asia", "asia", "../private"], running="europe",
                         failed={"europe": "Retry", "africa": "https://restricted.example/internal"},
                         exception="not visible", stop=None)
        result = self.status("activating", ExecMainStartTimestamp="Mon 2026-11-30 19:00:00 UTC")
        self.assertEqual((result["status"], result["service_state"]), ("running", "activating"))
        self.assertEqual(result["current"], {"id": "europe", "organizations": 2})
        self.assertEqual(result["organizations"], {"total": 4, "pending": 0, "finished": 1, "failed": 1,
                                                   "running": 2})
        self.assertEqual(result["updated_at"], "2026-11-30T20:00:00+00:00")
        self.assertNotIn("restricted", json.dumps(result))
        self.assertNotIn("../private", json.dumps(result))
        self.assertNotIn("exception", result)

    def test_budget_and_time_leave_pending_work_visible(self):
        for stop in ("budget", "time_limit", "missing_cost"):
            with self.subTest(stop=stop):
                self.write_state(finished=["europe"], stop=stop)
                result = self.status()
                self.assertEqual((result["status"], result["reason"]), ("paused", stop))
                self.assertEqual(result["organizations"]["finished"], 2)
                self.assertEqual(result["batches"]["pending"], 2)

    def test_scheduled_worker_and_timer_are_visible(self):
        self.write_state(running="europe")
        units = {
            "fca-agent@arena.service": {"ActiveState": "failed", "Result": "timeout",
                                        "StateChangeTimestamp": "Mon 2026-11-30 17:00:00 UTC"},
            "fca-agent@arena-scheduled.service": {"ActiveState": "activating",
                                                  "ExecMainStartTimestamp": "Mon 2026-11-30 19:00:00 UTC"},
            "fca-agent-arena.timer": {"ActiveState": "active",
                                      "NextElapseUSecRealtime": "Thu 2026-12-03 03:40:00 UTC"},
        }
        with patch("flightcostapp.admin_status._properties", side_effect=lambda unit, *_: units[unit]):
            result = _arena_collector(self.home, NOW, self.queue)
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["current"], {"id": "europe", "organizations": 2})
        self.assertEqual(result["timer_state"], "scheduled")
        self.assertEqual(result["next"], "2026-12-03T03:40:00+00:00")

    def test_crash_and_new_launch_do_not_show_old_current_batch(self):
        self.write_state(finished=["asia"], running="europe")
        result = self.status("failed", Result="timeout", StateChangeTimestamp="Mon 2026-11-30 21:00:00 UTC")
        self.assertEqual((result["status"], result["reason"]), ("failed", "time_limit"))
        self.assertIsNone(result["current"])
        self.assertEqual(result["batches"]["pending"], 2)
        self.assertEqual(result["updated_at"], "2026-11-30T21:00:00+00:00")
        result = self.status("activating", ExecMainStartTimestamp="Mon 2026-11-30 21:00:00 UTC")
        self.assertEqual(result["status"], "running")
        self.assertIsNone(result["current"])
        self.assertEqual(result["batches"]["finished"], 1)
        result = self.status("inactive")
        self.assertEqual((result["status"], result["reason"]), ("failed", "interrupted"))
        result = self.status("unknown")
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "state_unavailable"))

    def test_completion_and_failed_provider_use_fixed_reason_codes(self):
        self.write_state(finished=ACTIVE_QUEUE)
        self.assertEqual(self.status()["status"], "complete")
        self.write_state(stop="quota")
        result = self.status("failed")
        self.assertEqual((result["status"], result["reason"]), ("failed", "quota"))
        self.write_state(stop="secret embedded in error")
        result = self.status()
        self.assertEqual((result["status"], result["reason"]), ("failed", "failed_run"))
        self.assertNotIn("secret", json.dumps(result))

    def test_acceptance_can_remove_finished_batches_from_same_edition(self):
        self.write_state(finished=["asia", "africa"])
        with patch("flightcostapp.admin_status._arena_batches", return_value=(EDITION, {"europe": 2, "africa": 1})):
            result = self.status()
        self.assertEqual((result["status"], result["reason"]), ("ready", None))
        self.assertEqual(result["batches"], {"total": 2, "pending": 1, "finished": 1, "failed": 0, "running": 0})

    def test_acceptance_can_add_pending_batches_to_same_edition(self):
        self.write_state(finished=["asia", "africa"])
        with patch("flightcostapp.admin_status._arena_batches",
                   return_value=(EDITION, {"europe": 2, "new-mro": 3, "africa": 1})):
            result = self.status()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["batches"], {"total": 3, "pending": 2, "finished": 1, "failed": 0, "running": 0})
        self.assertEqual(result["organizations"]["pending"], 5)

    def test_unknown_queue_version_and_symlink_are_unavailable(self):
        self.write_state(queued=["changed-edition"], finished=ACTIVE_QUEUE)
        result = self.status()
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "state_unavailable"))
        self.assertEqual(result["organizations"]["pending"], 4)
        target = self.root / "external"
        self.checkpoint.parent.rename(target)
        self.checkpoint.parent.symlink_to(target, target_is_directory=True)
        result = self.status()
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "state_unavailable"))
        self.assertIsNone(result["updated_at"])

    def test_missing_config_is_distinct_from_an_idle_queue(self):
        self.queue.unlink()
        result = self.status()
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "queue_unavailable"))
        self.assertIsNone(result["queue_date"])

    def test_missing_checkpoint_after_a_native_run_is_not_ready(self):
        result = self.status(ExecMainStartTimestamp="Mon 2026-11-30 21:00:00 UTC")
        self.assertEqual((result["status"], result["reason"]), ("unavailable", "state_unavailable"))

    def test_build_snapshot_keeps_legacy_sections_and_adds_arena(self):
        with patch("flightcostapp.admin_status._properties", return_value={"ActiveState": "inactive"}):
            result = build_snapshot(home=self.home, charges_dir=self.root / "charges", master=self.root / "master.db",
                                    ticket_queue=self.root / "tickets.db", fare_db=self.root / "fare.db",
                                    arena_queue=self.queue, now=NOW)
        self.assertIn("agent", result)
        self.assertIn("airports", result)
        self.assertIn("tickets", result)
        self.assertEqual(result["arena_collector"]["organizations"]["total"], 4)


if __name__ == "__main__":
    unittest.main()
