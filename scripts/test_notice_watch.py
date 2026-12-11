"""Replay the observed S1 inspection delay without contacting the VM."""
from contextlib import redirect_stdout
from datetime import timedelta
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import watch_notice as watch
from diagnose_notice import diagnose_observations, instant, probe, utc
from notice_approvals import ApprovalStore

FIXTURE = Path(__file__).resolve().parents[1] / "evidence" / "notice-service-vm" / "s1-outage" / (
    "20261202T114001254789Z/watch-events.jsonl"
)


class NoticeWatchTests(unittest.TestCase):
    def setUp(self):
        events = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
        suspected = next(e for e in events if e["kind"] == "db_dependency_suspected")
        confirmed = next(e for e in events if e["kind"] == "db_state_observed")
        self.started = instant(suspected["emitted_at_utc"])
        self.inspection = confirmed["inspection"]
        self.finished = instant(self.inspection["ssh_received_at_pc_utc"])
        self.before = {
            name: [{**row, "finished_at_utc": row["observed_at"]} for row in series]
            for name, series in suspected["decision"]["recent_probes"].items()
        }
        self.logs = {row["request_id"]: row["vm_log"] for row in confirmed["observed"].values()}
        self.after = {name: series.copy() for name, series in self.before.items()}

    def decide(self, inspection=None):
        return watch.review_inspection(
            self.before, self.after, self.started, self.finished, inspection, self.logs,
            since=self.started,
        )

    def add(self, name, status, *, offset_ms=100, error=None):
        self.after[name].append({
            "finished_at_utc": utc(self.started + timedelta(milliseconds=offset_ms)),
            "status": status, "request_id": f"simulated-{name}-{offset_ms}", "error": error,
        })

    def test_recorded_ssh_delay_preserves_qualified_failure_evidence(self):
        probes = {name: [probe(name, row, "pc", i) for i, row in enumerate(series)]
                  for name, series in self.after.items()}
        ordinary = diagnose_observations(
            "pc", probes, [(self.finished, "exited", "db_inspected")], cutoff=self.finished,
        )
        self.assertIsNone(ordinary["proposal"])
        result = self.decide(self.inspection)
        self.assertEqual(result["diagnosis"], "db_stopped")
        self.assertEqual(result["proposal"]["action"], "start_postgresql")
        self.assertEqual(len(result["recent_probes"]["list"]), 2)
        self.assertEqual(len(result["failure_evidence"]["probes"]["list"]), 3)
        self.assertEqual(result["failure_evidence"]["checked_at"], utc(self.started))
        self.assertEqual(result["observed"]["list"]["vm_log"]["request_id"],
                         result["observed"]["list"]["request_id"])

    def test_recovery_in_either_route_invalidates_older_failures(self):
        for route in ("ready", "list"):
            with self.subTest(route=route):
                self.after[route] = self.before[route].copy()
                self.add(route, 200)
                for offset in (200, 300, 400):
                    self.add(route, 503, offset_ms=offset)
                other = "list" if route == "ready" else "ready"
                self.add(other, 503, offset_ms=350)
                fresh = watch.evaluate(self.after, self.finished, inspection=self.inspection)
                self.assertIsNotNone(fresh["proposal"])
                self.assertIsNone(self.decide(self.inspection)["proposal"])
                self.after[other] = self.before[other].copy()
                self.after[route] = self.before[route].copy()

    def test_new_timeout_or_liveness_failure_blocks_a_proposal(self):
        for route, status, error in (("ready", None, "timeout"), ("live", 503, None)):
            with self.subTest(route=route):
                self.add(route, status, error=error)
                self.assertIsNone(self.decide(self.inspection)["proposal"])
                self.after[route] = self.before[route].copy()

    def test_running_unknown_or_unavailable_db_blocks_a_proposal(self):
        for inspection in (None, {**self.inspection, "state": "unknown"},
                           {**self.inspection, "state": "running"}):
            with self.subTest(inspection=inspection):
                self.assertIsNone(self.decide(inspection)["proposal"])

    def test_inspection_after_budget_does_not_reuse_failures(self):
        self.finished = self.started + timedelta(seconds=5, milliseconds=1)
        inspection = {**self.inspection, "ssh_received_at_pc_utc": utc(self.finished)}
        self.assertIsNone(self.decide(inspection)["proposal"])

    def test_stale_failures_at_inspection_start_are_not_reused(self):
        self.started = self.finished + timedelta(seconds=4, milliseconds=1)
        self.finished = self.started + timedelta(milliseconds=100)
        self.inspection = {**self.inspection, "ssh_received_at_pc_utc": utc(self.finished)}
        decision = self.decide(self.inspection)
        self.assertIsNone(decision["proposal"])
        self.assertEqual(decision["inspection_review"]["deferred_reason"], "http_evidence_incomplete_at_ssh_start")

    def test_repeated_result_stores_one_pending_proposal(self):
        decision = self.decide(self.inspection)
        event = {"kind": "db_stopped", "emitted_at_utc": utc(self.finished),
                 "first_detected_at": utc(self.started),
                 "inspection": self.inspection, "decision": decision}
        with TemporaryDirectory() as folder:
            store = ApprovalStore(Path(folder) / "approvals.sqlite3")
            first = store.record_watch_event(event)
            again = store.record_watch_event(event)
            self.assertTrue(first["changed"])
            self.assertFalse(again["changed"])
            self.assertEqual(first["proposal_id"], again["proposal_id"])


class StaggeredWatchTests(unittest.TestCase):
    def setUp(self):
        self.zero = instant("2026-12-03T12:33:00+00:00")
        self.started = self.at(5.25)
        self.finished = self.at(5.8)
        self.before = {
            "live": self.samples("live", (4, 5), 200),
            "list": self.samples("list", (0, 2.1, 4.2), 503),
            "ready": self.samples("ready", (1, 3.1, 5.2), 503),
        }
        self.after = {name: series.copy() for name, series in self.before.items()}
        self.inspection = {
            "state": "exited", "health": "unhealthy", "logs_ok": False,
            "ssh_started_at_pc_utc": utc(self.started),
            "ssh_received_at_pc_utc": utc(self.finished),
            "db_sampled_at_vm_utc": "2026-12-03T12:33:05.400+00:00",
        }

    def at(self, offset):
        return self.zero + timedelta(seconds=offset)

    def samples(self, lane, offsets, status, error=None):
        return [{"finished_at_utc": utc(self.at(offset)), "status": status, "error": error,
                 "request_id": f"replay-{lane}-{offset}"} for offset in offsets]

    def review(self, inspection=None):
        return watch.review_inspection(
            self.before, self.after, self.started, self.finished, inspection, {}, since=self.started,
        )

    def test_staggered_503_qualifies_with_current_ssh_exited_evidence(self):
        suspected = watch.evaluate(self.before, self.started)
        self.assertEqual(suspected["diagnosis"], "db_dependency_suspected")
        self.assertIsNone(suspected["proposal"])
        result = self.review(self.inspection)
        self.assertEqual(result["diagnosis"], "db_stopped")
        self.assertEqual(result["proposal"]["action"], "start_postgresql")
        self.assertEqual(
            [sample["request_id"] for sample in result["failure_evidence"]["probes"]["list"]],
            ["replay-list-0", "replay-list-2.1", "replay-list-4.2"],
        )


    def test_latest_failure_can_expire_during_ssh_even_with_fresh_live(self):
        self.finished = self.at(8.3)
        self.after["live"] += self.samples("live", (8,), 200)
        self.after["ready"] += self.samples("ready", (7.3,), 503)
        result = self.review({**self.inspection, "ssh_received_at_pc_utc": utc(self.finished)})
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["inspection_review"]["deferred_reason"], "http_or_db_evidence_expired_at_decision")
        self.assertEqual(result["failure_evidence"]["blocked_routes"]["list"], "latest_probe_missing_or_stale")

    def test_missing_streak_intervening_success_and_long_span_are_blocked(self):
        for ready in (self.samples("ready", (3.1, 5.2), 503),
                      self.samples("ready", (1, 5.2), 503) + self.samples("ready", (3.1,), 200),
                      self.samples("ready", (0.15, 3.1, 5.2), 503)):
            with self.subTest(ready=ready):
                ordered = sorted(ready, key=lambda row: row["finished_at_utc"])
                self.before["ready"] = self.after["ready"] = ordered
                result = self.review(self.inspection)
                self.assertIsNone(result["proposal"])
                self.assertEqual(result["inspection_review"]["deferred_reason"], "http_evidence_incomplete_at_ssh_start")

    def test_fresh_incompatible_http_during_ssh_blocks_proposal(self):
        for name, status, error in (("ready", 200, None), ("list", 500, None), ("ready", None, "timeout"),
                                    ("live", 503, None)):
            with self.subTest(route=name, status=status):
                self.after[name] = self.before[name] + self.samples(name, (5.5,), status, error)
                result = self.review(self.inspection)
                self.assertIsNone(result["proposal"])
                self.assertEqual(result["inspection_review"]["deferred_reason"], "contradictory_http_sample_during_ssh")
                self.after[name] = self.before[name].copy()

    def test_contradictory_sample_appended_during_ssh_is_not_hidden_by_clock_change(self):
        self.after["ready"] += self.samples("ready", (0.5,), 200)
        self.after["ready"] += self.samples("ready", (5.6,), 503)
        result = self.review(self.inspection)
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["inspection_review"]["deferred_reason"], "contradictory_http_sample_during_ssh")

    def test_ssh_error_unknown_and_running_db_block_proposal(self):
        for inspection, reason in (
            (None, "ssh_unavailable"),
            ({**self.inspection, "state": "unknown"}, "db_exit_unconfirmed"),
            ({**self.inspection, "state": "running"}, "db_already_running"),
            ({**self.inspection, "db_sampled_at_vm_utc": None}, "db_exit_unconfirmed"),
            ({**self.inspection, "ssh_received_at_pc_utc": utc(self.at(5.1))}, "ssh_observation_outside_review"),
        ):
            with self.subTest(reason=reason):
                result = self.review(inspection)
                self.assertEqual(result["inspection_review"]["deferred_reason"], reason)
                self.assertIsNone(result["proposal"])

    def test_staggered_events_keep_one_id_and_recovery_closes_the_proposal(self):
        first = self.review(self.inspection)
        self.finished = self.at(5.9)
        duplicate = self.review({**self.inspection, "ssh_received_at_pc_utc": utc(self.finished)})
        recovered_at = self.at(9)
        recovered = watch.evaluate({name: series + self.samples(name, (6, 7, 8), 200)
                                    for name, series in self.after.items()}, recovered_at, since=self.started)
        self.assertEqual(recovered["diagnosis"], "recovered")
        with TemporaryDirectory() as folder:
            store = ApprovalStore(Path(folder) / "approvals.sqlite3")
            writes = [store.record_watch_event({
                "kind": "db_stopped", "decision": decision, "inspection": self.inspection,
                "emitted_at_utc": decision["as_of_utc"], "first_detected_at": utc(self.started),
            }) for decision in (first, duplicate)]
            self.assertTrue(writes[0]["changed"])
            self.assertFalse(writes[1]["changed"])
            key = writes[0]["proposal_id"]
            self.assertEqual(writes[1]["proposal_id"], key)
            store.record_watch_event({"kind": "recovered", "decision": recovered,
                                      "emitted_at_utc": utc(recovered_at)})
            self.assertEqual(store.show(key)["status"], "closed")
            self.assertEqual(store.list(), [])

    def test_probe_jsonl_omits_body_and_exception_detail(self):
        def local_cli(args, emit, *, incident_since=None):
            stop = Event()

            def fake_get(port, path):
                stop.set()
                return {"request_id": "probe-1", "status": 503, "error": None,
                        "body": "private post", "authorization": "hidden"}

            with patch.object(watch, "get", side_effect=fake_get):
                watch.sample(0, "/notices", 0.5, stop, Lock(), [],
                             record=lambda row: emit("http_probe", route="list", **row))
            emit("monitor_error", error="RuntimeError", detail="private connection text")
            return 1

        with TemporaryDirectory() as folder, redirect_stdout(StringIO()) as output:
            directory = Path(folder)
            event_file = directory / "events.jsonl"
            store = ApprovalStore(directory / "approvals.sqlite3")
            with patch.object(watch, "cli", side_effect=local_cli):
                self.assertEqual(watch.save_watch(SimpleNamespace(record_probes=True), event_file, store), 1)
            raw = event_file.read_text(encoding="utf-8")
        probe_event, error_event = map(json.loads, raw.splitlines())
        self.assertEqual(set(probe_event), {"kind", "emitted_at_utc", "request_id", "finished_at_utc",
                                           "status", "error", "route"})
        self.assertEqual(probe_event["request_id"], "probe-1")
        self.assertNotIn("detail", error_event)
        self.assertNotIn("http_probe", output.getvalue())
        self.assertNotIn("private", raw)

    def test_monitor_emits_and_persists_proposal_with_replayed_inputs(self):
        elapsed = 0

        class ReplayStop(Event):
            def wait(self, timeout=None):
                nonlocal elapsed
                elapsed = 10

        def submit(_target, _port, path, _interval, _stop, _lock, buffer, *, record):
            name = next(lane for lane, (route, _) in watch.TARGETS.items() if route == path)
            buffer.extend(self.before[name])
            self.assertIsNotNone(record)
            record(self.before[name][-1])
            return SimpleNamespace(done=lambda: False)

        def inspect(_connection, _timeout):
            nonlocal elapsed
            elapsed = (self.finished - self.started).total_seconds()
            return self.inspection, {}

        def local_cli(_args, emit, *, incident_since=None):
            watch.monitor(None, 0, 10, emit, incident_since=incident_since, record_probes=True)
            return 0

        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            root = Path(folder)
            store = ApprovalStore(root / "approvals.sqlite3")
            event_file = root / "events.jsonl"
            with (patch.object(watch, "cli", side_effect=local_cli),
                  patch.object(watch, "Event", ReplayStop),
                  patch.object(watch, "ThreadPoolExecutor") as pool,
                  patch.object(watch, "time", SimpleNamespace(monotonic=lambda: elapsed)),
                  patch.object(watch, "now", side_effect=lambda: self.started + timedelta(seconds=elapsed)),
                  patch.object(watch, "inspect_vm", side_effect=inspect)):
                pool.return_value.__enter__.return_value.submit.side_effect = submit
                self.assertEqual(watch.save_watch(SimpleNamespace(record_probes=True), event_file, store), 0)
            events = [json.loads(line) for line in event_file.read_text(encoding="utf-8").splitlines()]
            (proposal,) = store.list()
        kinds = [row["kind"] for row in events]
        self.assertEqual(kinds.count("db_stopped"), 1)
        self.assertEqual(kinds.count("http_probe"), 3)
        stopped = next(row for row in events if row["kind"] == "db_stopped")
        self.assertEqual(stopped["approval"]["proposal_id"], proposal["id"])
        review = stopped["decision"]["inspection_review"]
        self.assertEqual(review["ssh_started_at_pc_utc"], utc(self.started))
        self.assertEqual(review["ssh_completed_at_pc_utc"], utc(self.finished))
        self.assertIsNone(review["deferred_reason"])
