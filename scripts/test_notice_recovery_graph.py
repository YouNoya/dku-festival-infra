"""Run persisted LangGraph approval scenarios in separate Windows/Python processes."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "scripts/notice_recovery_graph.py"
APPROVALS = ROOT / "scripts/notice_approvals.py"
FIXTURE = ROOT / "evidence/notice-service-vm/s1-outage/20261202T115232781285Z/watch-events.jsonl"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab = Path(temp.name) / "lab"
        result = self.graph("init")
        self.proposal_id = result["thread_id"]
        self.assertEqual(result["proposal"]["id"], self.proposal_id)
        self.assertEqual(result["phase"], "waiting_for_approval")
        self.assertEqual(result["mock_start_calls"], [])
        self.assertIsNotNone(result["interrupt_id"])

    def graph_command(self, verb, *args):
        return [sys.executable, "-B", "-X", "utf8", str(GRAPH), "--lab", str(self.lab), verb, *args]

    def run_json(self, cmd):
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def graph(self, verb, *args):
        return self.run_json(self.graph_command(verb, *args))

    def approval(self, *args):
        return self.run_json([
            sys.executable, "-B", "-X", "utf8", str(APPROVALS), "--test-db",
            str(self.lab / "approvals.sqlite3"), *args,
        ])

    def approve(self):
        return self.approval("approve", self.proposal_id, "--operator", "로컬 검증")

    def test_restart_pending_then_approve_resume_and_repeat(self):
        before = self.graph("show", self.proposal_id)
        self.assertEqual(before["thread_id"], self.proposal_id)
        self.assertEqual(before["phase"], "waiting_for_approval")
        self.assertEqual(before["proposal"]["evidence"]["ready"]["status"], 503)
        self.assertTrue(before["proposal"]["evidence"]["list"]["vm_log"])
        self.assertEqual(before["proposal"]["evidence"]["db"]["state"], "exited")
        approval = self.approve()
        self.assertTrue(approval["changed"])
        self.assertEqual(approval["proposal"]["decision"]["operator"], "로컬 검증")
        after = self.graph("resume", self.proposal_id)
        duplicate = self.graph("resume", self.proposal_id)
        self.assertEqual(after["phase"], "completed")
        self.assertEqual(after["command_result"], "succeeded")
        self.assertEqual(after["execution"]["verification_status"], "verified")
        observed = after["execution"]["verification"]
        self.assertEqual(observed["source"], "local_simulator")
        self.assertEqual(observed["http_statuses"]["ready"], [200, 200, 200])
        self.assertEqual(observed["http_statuses"]["list"], [200, 200, 200])
        self.assertEqual(observed["notice"], {"id": 1, "status": 200, "same_as_before": True})
        self.assertEqual(after["execution"]["execution_id"], duplicate["execution"]["execution_id"])
        self.assertEqual(duplicate["mock_start_calls"], after["mock_start_calls"])
        self.assertEqual(len(after["mock_start_calls"]), 1)

    def test_pending_resume_keeps_waiting(self):
        result = self.graph("resume", self.proposal_id)
        self.assertEqual(result["phase"], "waiting_for_approval")
        self.assertIsNone(result["proposal"]["decision"])
        self.assertIsNone(result["execution"])
        self.assertEqual(result["mock_start_calls"], [])

    def test_rejected_has_no_execution(self):
        self.approval("reject", self.proposal_id, "--operator", "로컬 검증")
        result = self.graph("resume", self.proposal_id)
        self.assertEqual(result["proposal"]["status"], "rejected")
        self.assertEqual(result["phase"], "completed")
        self.assertIsNone(result["execution"])
        self.assertEqual(result["mock_start_calls"], [])

    def test_already_approved_but_closed_has_no_execution(self):
        self.approve()
        self.approval("replay", str(FIXTURE))
        result = self.graph("resume", self.proposal_id)
        self.assertEqual(result["proposal"]["status"], "closed")
        self.assertEqual(result["proposal"]["decision"]["outcome"], "approved")
        self.assertEqual(result["phase"], "completed")
        self.assertIsNone(result["execution"])
        self.assertEqual(result["mock_start_calls"], [])

    def test_two_processes_resume_same_proposal(self):
        self.approve()
        args = self.graph_command("resume", self.proposal_id)
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8") as one, \
             subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8") as two:
            outputs = []
            for proc in (one, two):
                try:
                    out, err = proc.communicate(timeout=25)
                except subprocess.TimeoutExpired:
                    for child in (one, two):
                        child.kill()
                    raise
                self.assertEqual(proc.returncode, 0, err)
                outputs.append(json.loads(out))
        self.assertEqual({row["phase"] for row in outputs}, {"completed"})
        self.assertEqual(len({row["execution"]["execution_id"] for row in outputs}), 1)
        self.assertTrue(all(len(row["mock_start_calls"]) == 1 for row in outputs))

    def test_recovery_closes_proposal_between_claim_and_dispatch(self):
        import notice_recovery_graph as workflow

        self.approve()
        real_claim = workflow.recovery.claim_execution

        def claim_then_close(store, proposal_id, container_id):
            claim = real_claim(store, proposal_id, container_id)
            self.assertIsNone(claim[0])
            workflow.replay(store, FIXTURE, None)
            return claim

        with patch.object(workflow.recovery, "claim_execution", side_effect=claim_then_close):
            result = workflow.run(self.lab, "resume", self.proposal_id)

        self.assertEqual(result["proposal"]["status"], "closed")
        self.assertEqual(result["command_result"], "skipped")
        self.assertEqual(result["execution"]["verification_status"], "not_run")
        self.assertEqual(result["mock_start_calls"], [])

    def test_abrupt_exit_after_dispatch_preserves_unconfirmed_result(self):
        self.approve()
        proc = subprocess.run(
            self.graph_command("resume", self.proposal_id, "--simulate-crash-after-start"),
            capture_output=True, encoding="utf-8", timeout=25,
        )
        self.assertEqual(proc.returncode, 74, proc.stderr)
        before = self.graph("show", self.proposal_id)
        after = self.graph("resume", self.proposal_id)
        for result in (before, after):
            self.assertEqual(result["command_result"], "unconfirmed")
            self.assertEqual(result["execution"]["command_status"], "dispatching")
            self.assertEqual(result["execution"]["verification_status"], "pending")
            self.assertEqual(len(result["mock_start_calls"]), 1)
        self.assertEqual(after["phase"], "completed")
        self.assertEqual(before["execution"]["execution_id"], after["execution"]["execution_id"])


class LiveWorkflowTests(unittest.TestCase):
    def setUp(self):
        from notice_approvals import ApprovalStore

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        override = patch("notice_approvals.LIVE_DB", root / "test-live-ledger.sqlite3")
        override.start()
        self.addCleanup(override.stop)
        self.store = ApprovalStore()
        self.checkpoints = root / "live-checkpoints"
        events = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8-sig").splitlines()]
        self.failure = next(event for event in events if event["kind"] == "db_stopped")
        self.recovered = next(event for event in events if event["kind"] == "recovered")
        self.id = self.store.record_watch_event(self.failure)["proposal_id"]
        self.backend = Mock()
        self.backend.inspect.return_value = {
            "id": "1" * 64, "state": "exited",
            "finished_at": self.failure["inspection"]["db_sampled_at_vm_utc"],
        }
        self.backend.start.return_value = "started"
        self.backend.verify.return_value = {"verified": True}
        self.connect = Mock(return_value=self.backend)

    def run_live(self, action):
        import notice_recovery_graph as workflow
        return workflow.run_live(self.store, self.checkpoints, action, self.id, connect=self.connect)

    def test_wait_for_durable_explicit_approval_then_start_once(self):
        initial = self.run_live("begin")
        found = self.run_live("show")
        self.assertEqual(found["interrupt_id"], initial["interrupt_id"])
        self.assertEqual(found["thread_id"], self.id)
        self.assertEqual(self.run_live("resume")["phase"], "waiting_for_approval")
        self.connect.assert_not_called()
        self.store.decide(self.id, "approved", "test")
        successful = self.run_live("resume")
        replayed = self.run_live("resume")
        self.assertEqual(successful["execution"]["verification_status"], "verified")
        self.assertEqual(replayed["execution"]["execution_id"], successful["execution"]["execution_id"])
        self.backend.start.assert_called_once()

    def test_live_rejected_proposal_never_connects(self):
        self.run_live("begin")
        self.store.decide(self.id, "rejected", "test")
        self.assertEqual(self.run_live("resume")["proposal"]["status"], "rejected")
        self.connect.assert_not_called()

    def test_live_closed_proposal_never_connects(self):
        self.run_live("begin")
        self.store.decide(self.id, "approved", "test")
        self.store.record_watch_event(self.recovered)
        self.assertEqual(self.run_live("resume")["proposal"]["status"], "closed")
        self.connect.assert_not_called()

    def test_live_refuses_replayed_test_store(self):
        from notice_approvals import ApprovalStore
        import notice_recovery_graph as workflow

        replayed = ApprovalStore(self.checkpoints.parent / "replayed.sqlite3")
        proposal_id = replayed.record_watch_event(self.failure)["proposal_id"]
        replayed.decide(proposal_id, "approved", "test")
        with self.assertRaises(ValueError):
            workflow.run_live(replayed, self.checkpoints, "begin", proposal_id, connect=self.connect)
        self.connect.assert_not_called()

    def test_live_unknown_is_reported_without_resending(self):
        self.run_live("begin")
        self.store.decide(self.id, "approved", "test")
        self.backend.start.side_effect = TimeoutError
        first = self.run_live("resume")
        repeated = self.run_live("resume")
        self.assertEqual(first["command_result"], "unconfirmed")
        self.assertEqual(repeated["execution"]["command_status"], "unknown")
        self.assertEqual(repeated["execution"]["execution_id"], first["execution"]["execution_id"])
        self.backend.start.assert_called_once()
        self.backend.verify.assert_not_called()



    def test_drill_journal_checks_all_dispatches_in_the_fixed_window(self):
        import verify_notice_recovery as drill

        old_id, other_id = "1" * 32, "2" * 32
        raw = "\n".join(json.dumps({
            "MESSAGE": f"execution={key} dispatch", "__REALTIME_TIMESTAMP": "1796292000000000",
        }) for key in (old_id, other_id))
        with patch.object(drill, "remote", side_effect=[raw, "", "active"]) as remote:
            audit = drill.audit_source(None, "notice-approved-drill-example", old_id,
                                       since="2026-12-03T10:00:00+00:00")
        self.assertEqual(audit["executor_markers"], [f"execution={old_id} dispatch"])
        self.assertEqual(audit["executor_window_markers"], [
            f"execution={old_id} dispatch", f"execution={other_id} dispatch",
        ])
        self.assertIn("2026-12-03 10:00:00 UTC", remote.call_args_list[0].args[1])



    def test_elapsed_fallback_timer_cleanup_keeps_no_active_timer(self):
        import verify_notice_recovery as drill

        with patch.object(drill, "remote", return_value="already_inactive") as remote:
            self.assertEqual(drill.disarm_fallback(None, "notice-approved-drill-example"), "already_inactive")
        command = remote.call_args.args[1]
        self.assertIn("is-active --quiet", command)
        self.assertIn("ActiveState", command)


if __name__ == "__main__":
    unittest.main()

