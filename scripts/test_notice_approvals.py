"""Run the approval CLI against recorded events and disposable SQLite files."""
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch, sentinel

import watch_notice
from notice_approvals import ApprovalStore


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "notice_approvals.py"
SCENES = ROOT / "evidence" / "notice-service-vm" / "live-watch"
HEALTHY = SCENES / "20261202T081533870769Z" / "events.jsonl"
OUTAGE = SCENES / "20261202T075701120402Z" / "events.jsonl"
CUTOFF = "2026-12-02T07:57:23Z"


class NoticeApprovalsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "approvals.sqlite3"

    def call(self, *args, test_mode=True, expect=0):
        options = ["--test-db", str(self.db)] if test_mode else []
        command = [sys.executable, "-X", "utf8", str(SCRIPT), *options, *map(str, args)]
        result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, expect, result.stderr)
        return json.loads(result.stdout) if expect == 0 else result.stderr

    def pending(self):
        self.call("replay", OUTAGE, "--until", CUTOFF)
        result = self.call("list")
        self.assertEqual(len(result), 1)
        return result[0]["id"]

    def test_normal_replay_has_no_proposal(self):
        self.call("replay", HEALTHY)
        self.assertEqual(self.call("list", "--all"), [])

    def test_outage_persists_evidence_and_first_detection(self):
        proposal_id = self.pending()
        result = self.call("show", proposal_id)
        self.assertEqual((result["vm"], result["service"], result["status"]),
                         ("infra-notices-vm", "db", "pending"))
        self.assertEqual(result["detected_at"], "2026-12-02T07:57:22.141+00:00")
        self.assertEqual(result["action"], "start_postgresql")
        for route, code in {"live": 200, "ready": 503, "list": 503}.items():
            row = result["evidence"][route]
            self.assertEqual(row["status"], code)
            self.assertEqual(row["request_id"], row["vm_log"]["request_id"])

    def test_approve_once_and_keep_actor_and_time(self):
        proposal_id = self.pending()
        acted = self.call("approve", proposal_id, "--operator", "운영자")
        self.assertTrue(acted["changed"])
        self.assertEqual(acted["proposal"]["status"], "approved")
        repeated = self.call("approve", proposal_id, "--operator", "Second")
        self.assertFalse(repeated["changed"])
        self.assertEqual(repeated["proposal"]["decision"], acted["proposal"]["decision"])
        logged = self.call("show", proposal_id)["decision"]
        self.assertEqual(logged["operator"], "운영자")
        self.assertIsNotNone(datetime.fromisoformat(logged["at"]).utcoffset())
        self.assertEqual(self.call("list"), [])

    def test_reject_and_keep_first_decision(self):
        proposal_id = self.pending()
        self.assertTrue(self.call("reject", proposal_id, "--operator", "ops")["changed"])
        rejected = self.call("approve", proposal_id, "--operator", "other")
        self.assertFalse(rejected["changed"])
        self.assertEqual(rejected["proposal"]["decision"]["outcome"], "rejected")

    def test_identical_replay_and_new_event_in_same_incident_have_one_id(self):
        proposal_id = self.pending()
        self.call("replay", OUTAGE, "--until", CUTOFF)
        event = next(row for row in map(json.loads, OUTAGE.read_text(encoding="utf-8").splitlines())
                     if row["kind"] == "db_stopped")
        event["emitted_at_utc"] = "2026-12-02T07:57:24.000+00:00"
        event["decision"]["as_of_utc"] = event["emitted_at_utc"]
        restarted = self.db.parent / "restarted-watch.jsonl"
        restarted.write_text(json.dumps(event) + "\n", encoding="utf-8")
        self.call("replay", restarted)
        self.assertEqual([item["id"] for item in self.call("list", "--all")], [proposal_id])

    def test_recovery_closes_pending_and_blocks_late_approval(self):
        proposal_id = self.pending()
        self.call("replay", OUTAGE)
        action = self.call("approve", proposal_id, "--operator", "late")
        self.assertFalse(action["changed"])
        self.assertEqual(action["proposal"]["status"], "closed")
        self.assertIsNone(action["proposal"]["decision"])
        self.assertEqual(self.call("list"), [])

    def test_recovery_keeps_existing_approval_history(self):
        proposal_id = self.pending()
        history = self.call("approve", proposal_id, "--operator", "ops")["proposal"]["decision"]
        self.call("replay", OUTAGE)
        closed = self.call("show", proposal_id)
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["decision"], history)

    def test_racing_approval_and_recovery_preserve_one_consistent_history(self):
        proposal_id = self.pending()
        gate = Barrier(2)

        def run(*command):
            gate.wait(timeout=5)
            return self.call(*command)

        with ThreadPoolExecutor(max_workers=2) as pool:
            approval = pool.submit(run, "approve", proposal_id, "--operator", "ops")
            recovery = pool.submit(run, "replay", OUTAGE)
            changed = approval.result()["changed"]
            recovery.result()
        closed = self.call("show", proposal_id)
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["decision"] is not None, changed)

    def test_watch_restart_finds_the_existing_proposal_and_closes_on_fresh_success(self):
        proposal_id = self.pending()
        store = ApprovalStore(self.db)
        target = self.db.parent / "watch.jsonl"
        ready = next(event["decision"]["observed"] for event in
                     map(json.loads, HEALTHY.read_text(encoding="utf-8").splitlines())
                     if event["kind"] == "healthy")
        observations = {path: ready[name] for name, (path, _) in watch_notice.TARGETS.items()}

        def successful_probe(_port, path):
            return observations[path].copy()

        def inspect(_connection, _timeout):
            return {"state": "running", "health": "healthy", "logs_ok": False,
                    "ssh_received_at_pc_utc": datetime.now(timezone.utc).isoformat()}, {}

        with patch.object(watch_notice, "ssh_args", return_value=sentinel.connection), \
             patch.object(watch_notice, "existing_tunnel", return_value=None), \
             patch.object(watch_notice, "open_tunnel", return_value=sentinel.tunnel), \
             patch.object(watch_notice, "close_tunnel") as close, \
             patch.object(watch_notice, "get", side_effect=successful_probe), \
             patch.object(watch_notice, "inspect_vm", side_effect=inspect), \
             patch("builtins.print"):
            self.assertEqual(watch_notice.save_watch(Namespace(port=18086, duration=4), target, store), 0)
            close.assert_called_once_with(sentinel.tunnel)

        events = list(map(json.loads, target.read_text(encoding="utf-8").splitlines()))
        recovered = [event for event in events if event["kind"] == "recovered"]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["approval"], {"proposal_id": proposal_id, "status": "closed", "changed": True})
        self.assertEqual(self.call("show", proposal_id)["status"], "closed")

    def test_older_outage_cannot_open_a_proposal_after_its_recovery(self):
        events = list(map(json.loads, OUTAGE.read_text(encoding="utf-8").splitlines()))
        recovered_only = self.db.parent / "recovered-first.jsonl"
        recovered_only.write_text(json.dumps(next(row for row in events if row["kind"] == "recovered")) + "\n",
                                  encoding="utf-8")
        self.call("replay", recovered_only)
        self.call("replay", OUTAGE, "--until", CUTOFF)
        self.assertEqual(self.call("list", "--all"), [])

    def test_new_outage_after_recovery_has_new_id(self):
        first = self.pending()
        self.call("replay", OUTAGE)
        event = next(row for row in map(json.loads, OUTAGE.read_text(encoding="utf-8").splitlines())
                     if row["kind"] == "db_stopped")
        event["emitted_at_utc"] = "2026-12-02T07:58:03.000+00:00"
        event["decision"]["as_of_utc"] = event["emitted_at_utc"]
        later = self.db.parent / "later.jsonl"
        later.write_text(json.dumps(event) + "\n", encoding="utf-8")
        self.call("replay", later)
        second = self.call("list")[0]["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.call("show", first)["status"], "closed")

    def test_late_reemission_of_old_evidence_cannot_reopen_closed_incident(self):
        proposal_id = self.pending()
        self.call("replay", OUTAGE)
        recorded = next(row for row in map(json.loads, OUTAGE.read_text(encoding="utf-8").splitlines())
                        if row["kind"] == "db_stopped")
        recorded["emitted_at_utc"] = "2026-12-02T07:59:00Z"
        duplicate = self.db.parent / "late-output.jsonl"
        duplicate.write_text(json.dumps(recorded) + "\n", encoding="utf-8")
        self.call("replay", duplicate)
        self.assertEqual(self.call("list"), [])
        self.assertEqual([item["id"] for item in self.call("list", "--all")], [proposal_id])

    def test_test_store_cannot_be_opened_as_live(self):
        self.call("replay", OUTAGE, "--until", CUTOFF)
        with patch("notice_approvals.LIVE_DB", self.db):
            with self.assertRaisesRegex(ValueError, "mode"):
                ApprovalStore()

    def test_recorded_events_require_explicit_test_storage(self):
        error = self.call("replay", OUTAGE, test_mode=False, expect=2)
        self.assertIn("--test-db", error)
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()

