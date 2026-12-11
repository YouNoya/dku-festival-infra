"""Exercise the recovery guard and execution history with saved outage evidence."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

import execute_notice_recovery as recovery
from notice_approvals import ApprovalStore, ROOT

SCENE = ROOT / "evidence/notice-service-vm/live-watch/20261202T075701120402Z/events.jsonl"
EVENTS = [json.loads(line) for line in SCENE.read_text(encoding="utf-8").splitlines()]
STOP = next(event for event in EVENTS if event["kind"] == "db_stopped")
RESTORED = next(event for event in EVENTS if event["kind"] == "recovered")
STOPPED = {"id": "a" * 64, "state": "exited", "finished_at": "2026-12-02T07:57:18Z"}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        # Use an isolated live-schema store for action tests and inject a fake SSH boundary.
        mode = patch("notice_approvals.LIVE_DB", folder / "live.sqlite3")
        mode.start()
        self.addCleanup(mode.stop)
        self.store = ApprovalStore()
        self.test_store = ApprovalStore(folder / "test.sqlite3")
        self.id = self.store.record_watch_event(STOP)["proposal_id"]
        self.remote = Mock()
        self.remote.inspect.return_value = STOPPED
        self.remote.start.return_value = "started"
        self.remote.verify.return_value = {"verified": True, "notice": {"id": 1, "status": 200}}
        self.connect = Mock(return_value=self.remote)

    def run_recovery(self):
        return recovery.execute(self.store, self.id, connect=self.connect)

    def test_pending_rejected_and_closed_claim_nothing(self):
        self.assertEqual(self.run_recovery()["reason"], "not_approved")
        self.store.decide(self.id, "rejected", "ops")
        self.assertEqual(self.run_recovery()["reason"], "not_approved")
        self.store.record_watch_event(RESTORED)
        self.assertEqual(self.run_recovery()["reason"], "proposal_closed")
        self.connect.assert_not_called()

    def test_test_mode_never_connects(self):
        test_id = self.test_store.record_watch_event(STOP)["proposal_id"]
        self.test_store.decide(test_id, "approved", "test")
        result = recovery.execute(self.test_store, test_id, connect=self.connect)
        self.assertEqual(result["reason"], "test_store")
        self.connect.assert_not_called()

    def test_running_database_is_reported_without_start(self):
        self.store.decide(self.id, "approved", "ops")
        self.remote.inspect.return_value = {**STOPPED, "state": "running"}
        result = self.run_recovery()
        self.assertEqual(result["reason"], "db_not_exited")
        self.assertEqual(result["db"]["state"], "running")
        self.remote.start.assert_not_called()

    def test_inspection_failure_does_not_start(self):
        self.store.decide(self.id, "approved", "ops")
        self.remote.inspect.side_effect = TimeoutExpired("ssh", 1)
        self.assertEqual(self.run_recovery()["reason"], "db_state_unavailable")
        self.remote.start.assert_not_called()

    def test_newer_container_stop_requires_its_own_approval(self):
        self.store.decide(self.id, "approved", "ops")
        self.remote.inspect.return_value = {**STOPPED, "finished_at": "2026-12-02T08:10:00Z"}
        self.assertEqual(self.run_recovery()["reason"], "stop_changed_since_proposal")
        self.remote.start.assert_not_called()

    def test_timeout_is_unknown_and_duplicate_does_not_resend(self):
        self.store.decide(self.id, "approved", "ops")
        self.remote.start.side_effect = TimeoutExpired("ssh", 1)
        first = self.run_recovery()
        second = self.run_recovery()
        self.assertEqual(first["execution"]["command_status"], "unknown")
        self.assertEqual(second["reason"], "existing_execution")
        self.assertEqual(first["execution"]["execution_id"], second["execution"]["execution_id"])
        self.remote.start.assert_called_once()
        self.remote.verify.assert_not_called()

    def test_concurrent_requests_claim_one_dispatch(self):
        self.store.decide(self.id, "approved", "ops")
        gate = Barrier(2)
        def inspect():
            gate.wait(timeout=5)
            return STOPPED
        self.remote.inspect.side_effect = inspect
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(self.run_recovery), pool.submit(self.run_recovery)]
            result = [item.result() for item in results]
        self.remote.start.assert_called_once()
        self.assertEqual({row["reason"] for row in result}, {"executed", "existing_execution"})
        audit = recovery.status(self.store, self.id)
        self.assertEqual(audit["execution"]["command_status"], "succeeded")
        self.assertEqual(audit["execution"]["verification_status"], "verified")
        self.assertEqual(audit["proposal"]["decision"]["operator"], "ops")

    def test_closed_while_inspecting_is_rechecked_as_part_of_claim(self):
        self.store.decide(self.id, "approved", "ops")
        def inspect():
            self.store.record_watch_event(RESTORED)
            return STOPPED
        self.remote.inspect.side_effect = inspect
        self.assertEqual(self.run_recovery()["reason"], "proposal_closed")
        self.remote.start.assert_not_called()

    def test_stopped_container_with_old_healthy_flag_cannot_verify_recovery(self):
        with patch.object(recovery, "ssh_args", return_value=("ssh", "vm")):
            backend = recovery.RemoteRecovery(18088, 1)
        probe = {"status": 200, "error": None}
        database = {**STOPPED, "health": "healthy"}
        with patch.object(recovery, "existing_tunnel", return_value=True), \
             patch.object(recovery, "get", return_value=probe), \
             patch.object(recovery, "request", return_value=(
                 200, {}, {"id": 1, "title": "Solid Cloud 배포 검증"})), \
             patch.object(backend, "inspect", return_value=database), \
             patch.object(recovery.time, "sleep"), \
             patch.object(recovery.time, "monotonic", side_effect=[0, 1, 2, 3, 25]):
            result = backend.verify(STOPPED)
        self.assertFalse(result["verified"])

    def test_post_command_verification_failure_does_not_change_command_result(self):
        self.store.decide(self.id, "approved", "ops")
        self.remote.verify.return_value = {"verified": False}
        result = self.run_recovery()["execution"]
        self.assertEqual((result["command_status"], result["verification_status"]), ("succeeded", "failed"))


if __name__ == "__main__":
    unittest.main()

