"""Verify the offline diagnosis CLI using the recorded experiments."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "evidence" / "notice-service-vm"
BASELINE = RUNS / "baseline/20261201T120039033Z/measurement.json"
LOAD = RUNS / "load/20261202T054910254000Z/measurement.json"
# Exercise the same sanitized recording in the workspace and in the submission.
DRILL = ROOT / "evidence/submission/masked/notice-service-vm/db-drill/20261202T062820753000Z/measurement.json"


class NoticeDiagnosisTests(unittest.TestCase):
    def cli(self, path, *args):
        process = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "scripts/diagnose_notice.py"), str(path), *args],
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_normal_run_without_db_inspection(self):
        result = self.cli(BASELINE)
        self.assertEqual(result["diagnosis"], "healthy")
        self.assertEqual(result["db"]["state"], "unknown")
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["observed"]["list"]["status"], 200)

    def test_high_load_keeps_serving_and_reports_latency(self):
        result = self.cli(LOAD, "--at", "2026-12-02T14:50:46.300+09:00")
        self.assertEqual(result["diagnosis"], "latency_increase")
        self.assertEqual([item["p95_ms"] for item in result["load_windows"]],
                         [103.333, 135.174, 168.815])
        self.assertEqual(result["observed"]["ready"]["status"], 200)
        self.assertIsNone(result["proposal"])

    def test_outage_proposes_only_with_matching_vm_evidence(self):
        result = self.cli(DRILL, "--at", "2026-12-02T06:28:45Z")
        self.assertEqual(result["diagnosis"], "db_stopped")
        self.assertEqual(result["db"]["state"], "exited")
        self.assertEqual(result["proposal"]["action"], "start_postgresql")
        for name, code in {"live": 200, "ready": 503, "list": 503}.items():
            observed = result["observed"][name]
            self.assertEqual(observed["status"], code)
            self.assertEqual(observed["request_id"], observed["vm_log"]["request_id"])
        self.assertEqual(result["db"]["event"], "db_stopped")

    def test_existing_start_request_suppresses_duplicate_proposal(self):
        result = self.cli(DRILL, "--at", "2026-12-02T06:28:53Z")
        self.assertEqual(result["diagnosis"], "recovery_in_progress")
        self.assertEqual(result["db"]["state"], "start_requested")
        self.assertIsNone(result["proposal"])

    def test_recovered_after_three_successes(self):
        result = self.cli(DRILL)
        self.assertEqual(result["diagnosis"], "recovered")
        self.assertTrue(all(item["status"] == 200 for item in result["observed"].values()))
        self.assertIsNone(result["proposal"])

    def test_503_without_stop_evidence_leaves_db_state_unknown(self):
        record = json.loads(DRILL.read_text(encoding="utf-8"))
        del record["vm_events"]
        with TemporaryDirectory() as tempdir:
            evidence = Path(tempdir) / "arbitrary.json"
            evidence.write_text(json.dumps(record), encoding="utf-8")
            result = self.cli(evidence, "--at", "2026-12-02T06:28:45Z")
        self.assertEqual(result["diagnosis"], "db_dependency_suspected")
        self.assertEqual(result["db"]["state"], "unknown")
        self.assertIsNone(result["proposal"])

    def test_unaligned_final_probe_does_not_confirm_recovery(self):
        record = json.loads(DRILL.read_text(encoding="utf-8"))
        record["probes"]["ready"][-1].update(status=None, error="timeout", vm_log=None)
        with TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "drill.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            result = self.cli(path)
        self.assertEqual(result["diagnosis"], "recovery_in_progress")
        self.assertIsNone(result["observed"]["ready"])
        self.assertEqual(result["unplaced_latest_probes"]["ready"]["error"], "timeout")

    def test_old_stop_event_is_not_current_state(self):
        result = self.cli(DRILL, "--at", "2026-12-02T06:32:00Z")
        self.assertEqual(result["diagnosis"], "insufficient_evidence")
        self.assertEqual(result["db"]["state"], "unknown")
        self.assertIsNone(result["proposal"])

    def test_before_any_observation_is_insufficient(self):
        result = self.cli(DRILL, "--at", "2026-12-02T06:28:25Z")
        self.assertEqual(result["diagnosis"], "insufficient_evidence")
        self.assertTrue(all(item is None for item in result["observed"].values()))
        self.assertIsNone(result["proposal"])

    def test_success_before_outage_does_not_see_future_failure(self):
        result = self.cli(DRILL, "--at", "2026-12-02T06:28:34Z")
        self.assertEqual(result["diagnosis"], "healthy")
        self.assertEqual(result["db"]["state"], "unknown")
        self.assertIsNone(result["proposal"])


if __name__ == "__main__":
    unittest.main()

