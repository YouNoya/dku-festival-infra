"""Watch the deployed Notice API through its VPN/SSH path and report evidence."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
import json
from pathlib import Path
import sqlite3
import subprocess
from threading import Event, Lock
import time

from deploy_notice_vm import APP_DIR, COMPOSE, ROOT, ssh_args
from diagnose_notice import RECENT, ROUTES, diagnose_observations, instant, probe, utc
from measure_notice_baseline import PATH, TIMEOUT, close_tunnel, existing_tunnel, get, open_tunnel
from notice_approvals import ApprovalStore

TARGETS = {"live": (ROUTES["live"], 1.0), "ready": (ROUTES["ready"], 1.0), "list": (PATH, 0.5)}
DEFAULT_PORT = 18086
DEFAULT_DURATION = 120
SSH_REFRESH = 2
PROBE_FRESHNESS = timedelta(seconds=TIMEOUT + max(interval for _, interval in TARGETS.values()))
READ_EVIDENCE = f"""
db_ids=$(sudo -n docker ps -aq --filter label=com.docker.compose.project=infra-notices --filter label=com.docker.compose.service=db)
set -- $db_ids
if [ "$#" -eq 1 ]; then
    printf 'DB '
    sudo -n docker inspect --format '{{{{.State.Status}}}}|{{{{if .State.Health}}}}{{{{.State.Health.Status}}}}{{{{end}}}}' "$1" || printf 'unknown|\\n'
else
    printf 'DB unknown|\\n'
fi
printf 'DB_TIME '
date -u --iso-8601=ns
if {APP_DIR} && {COMPOSE} logs --since 30s --tail 300 --no-color --no-log-prefix api; then
    printf 'LOGS_OK\\n'
fi
printf 'VM_CLOCK '
date -u --iso-8601=ns
"""


def now():
    return datetime.now(timezone.utc)


def sample(port, path, interval, stop, lock, rows, *, record=None):
    while not stop.is_set():
        started = time.monotonic()
        row = get(port, path)
        row["finished_at_utc"] = utc(now())
        with lock:
            rows.append(row)
        if record is not None:
            record({key: row.get(key) for key in ("request_id", "finished_at_utc", "status", "error")})
        stop.wait(max(0, interval - (time.monotonic() - started)))


def inspect_vm(connection, timeout):
    ssh, target = connection
    before = now()
    result = subprocess.run([*ssh, target, READ_EVIDENCE], capture_output=True, timeout=timeout, check=True)
    after = now()
    state, health, db_time, vm_clock = "unknown", "", None, None
    logs, logs_ok = {}, False
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("DB "):
            state, _, health = line[3:].partition("|")
        elif line.startswith("DB_TIME "):
            db_time = utc(instant(line[8:]))
        elif line.startswith("VM_CLOCK "):
            vm_clock = utc(instant(line[9:]))
        elif line == "LOGS_OK":
            logs_ok = True
        elif line.startswith("{"):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("path") in ROUTES.values() and entry.get("request_id"):
                logs[entry["request_id"]] = entry
    return {
        "state": state, "health": health or None, "db_sampled_at_vm_utc": db_time,
        "ssh_started_at_pc_utc": utc(before), "ssh_received_at_pc_utc": utc(after),
        "vm_clock_utc": vm_clock, "logs_ok": logs_ok,
    }, logs


def evaluate(rows, cutoff, *, since=None, inspection=None, logs=None, failure_as_of=None):
    probes = {
        name: [probe(name, {**row, "vm_log": logs.get(row["request_id"]) if logs else None}, "pc", i)
               for i, row in enumerate(series)]
        for name, series in rows.items()
    }
    states = ()
    if inspection:
        states = ((instant(inspection["ssh_received_at_pc_utc"]), inspection["state"], "db_inspected"),)
    return diagnose_observations("pc", probes, states, cutoff=cutoff, recovery_since=since,
                                 failure_as_of=failure_as_of, failure_freshness=PROBE_FRESHNESS)


def samples_added_since(before, after):
    # Snapshots copy the lane buffer without copying its rows.
    if before:
        for index in range(len(after) - 1, -1, -1):
            if after[index] is before[-1]:
                return after[index + 1:]
    return after


def review_inspection(before, after, started, finished, inspection, logs, *, since=None):
    # A contrary result arriving during SSH invalidates even a subsequently rebuilt streak.
    expected = {"live": 200, "ready": 503, "list": 503}
    contradicted = any(
        (row["status"] != status or row["error"])
        for name, status in expected.items()
        for row in samples_added_since(before[name], after[name])
    )
    reason = None
    if not inspection:
        reason = "ssh_unavailable"
    elif not timedelta(0) <= finished - started <= RECENT:
        reason = "ssh_budget_exceeded"
    elif not started <= instant(inspection["ssh_received_at_pc_utc"]) <= finished:
        reason = "ssh_observation_outside_review"
    elif contradicted:
        reason = "contradictory_http_sample_during_ssh"
    elif inspection["state"] in {"running", "restarting"}:
        reason = "db_already_running"
    elif inspection["state"] != "exited" or not inspection.get("db_sampled_at_vm_utc"):
        reason = "db_exit_unconfirmed"
    elif evaluate(before, started)["diagnosis"] != "db_dependency_suspected":
        reason = "http_evidence_incomplete_at_ssh_start"

    if reason:
        decision = evaluate(after, finished, since=since, logs=logs)
    else:
        decision = evaluate(after, finished, since=since, inspection=inspection, logs=logs,
                            failure_as_of=started)
        if not decision["proposal"]:
            reason = "http_or_db_evidence_expired_at_decision"

    observation = inspection or {}
    decision["inspection_review"] = {
        "http_snapshot_at_pc_utc": utc(started),
        "ssh_started_at_pc_utc": observation.get("ssh_started_at_pc_utc", utc(started)),
        "ssh_completed_at_pc_utc": observation.get("ssh_received_at_pc_utc", utc(finished)),
        "decision_at_pc_utc": utc(finished),
        "observed_db_state": observation.get("state"),
        "deferred_reason": reason,
    }
    return decision


def monitor(connection, port, duration, emit, *, incident_since=None, record_probes=False):
    rows = {name: deque(maxlen=24) for name in TARGETS}
    lock, stop = Lock(), Event()
    deadline = time.monotonic() + duration
    proposal_sent, startup_healthy = False, False
    next_inspection = 0
    last_errors = {}
    last_inspection = None
    ssh_failure = None
    last_diagnosis = None

    def record(name, row):
        emit("http_probe", route=name, **row)

    with ThreadPoolExecutor(max_workers=len(TARGETS)) as pool:
        jobs = [
            pool.submit(sample, port, path, interval, stop, lock, rows[name],
                        record=partial(record, name) if record_probes else None)
            for name, (path, interval) in TARGETS.items()
        ]
        try:
            while time.monotonic() < deadline:
                for job in jobs:
                    if job.done():
                        job.result()
                with lock:
                    latest = {name: list(series) for name, series in rows.items()}
                    cutoff = now()
                decision = evaluate(latest, cutoff, since=incident_since)
                errors = {name: row["error"] for name, row in decision["observed"].items() if row and row["error"]}
                if errors != last_errors:
                    emit("probe_transport_error" if errors else "probe_transport_restored",
                         errors=errors, observed=decision["observed"])
                    last_errors = errors

                diagnosis = decision["diagnosis"]
                if record_probes:
                    signature = (diagnosis, tuple(decision["failure_evidence"]["blocked_routes"].items()))
                    if signature != last_diagnosis:
                        emit("diagnosis_evaluated", decision=decision)
                        last_diagnosis = signature
                if diagnosis == "recovered":
                    # Correlate recovery requests as well, with the remaining run budget.
                    budget = deadline - time.monotonic()
                    extra = {}
                    if budget > 0.25:
                        try:
                            inspected, logs = inspect_vm(connection, min(5, budget))
                            extra["inspection"] = inspected
                            with lock:
                                current = {name: list(series) for name, series in rows.items()}
                                checked_at = now()
                            decision = evaluate(current, checked_at, since=incident_since,
                                                inspection=inspected, logs=logs)
                        except (OSError, subprocess.SubprocessError, ValueError) as error:
                            extra["ssh_error"] = type(error).__name__
                    if decision["diagnosis"] == "recovered":
                        emit("recovered", decision=decision, **extra)
                        startup_healthy = True
                        incident_since, proposal_sent, last_inspection = None, False, None
                elif diagnosis == "healthy" and not startup_healthy and incident_since is None:
                    emit("healthy", decision=decision)
                    startup_healthy = True
                elif diagnosis == "db_dependency_suspected" and incident_since is None:
                    incident_since = cutoff
                    next_inspection = 0
                    emit("db_dependency_suspected", decision=decision)

                budget = deadline - time.monotonic()
                if incident_since is not None and time.monotonic() >= next_inspection and budget > 0.25:
                    next_inspection = time.monotonic() + SSH_REFRESH
                    ssh_started = now()
                    try:
                        inspection, logs = inspect_vm(connection, min(RECENT.total_seconds(), budget))
                    except (OSError, subprocess.SubprocessError, ValueError) as error:
                        ssh_completed = now()
                        with lock:
                            after = {name: list(series) for name, series in rows.items()}
                            checked_at = now()
                        failure = type(error).__name__
                        if not proposal_sent:
                            decision = review_inspection(latest, after, cutoff, checked_at, None, {},
                                                         since=incident_since)
                            decision["inspection_review"]["ssh_started_at_pc_utc"] = utc(ssh_started)
                            decision["inspection_review"]["ssh_completed_at_pc_utc"] = utc(ssh_completed)
                            emit("proposal_deferred", decision=decision, error=failure)
                        if failure != ssh_failure:
                            emit("ssh_evidence_unavailable", error=failure, diagnosis=diagnosis)
                        ssh_failure = failure
                    else:
                        if ssh_failure:
                            emit("ssh_evidence_restored")
                            ssh_failure = None
                        with lock:
                            after = {name: list(series) for name, series in rows.items()}
                            checked_at = now()
                        decision = review_inspection(latest, after, cutoff, checked_at, inspection, logs,
                                                     since=incident_since)
                        facts = (inspection["state"], inspection["health"], inspection["logs_ok"])
                        if decision["proposal"] and not proposal_sent:
                            emit("db_stopped", decision=decision, inspection=inspection,
                                 first_detected_at=utc(incident_since))
                            proposal_sent = True
                        else:
                            if not proposal_sent and decision["inspection_review"]["deferred_reason"]:
                                emit("proposal_deferred", decision=decision, inspection=inspection)
                            if facts != last_inspection:
                                kind = "db_state_observed"
                                if (inspection["state"] == "restarting" or inspection["health"] == "starting"
                                        or (last_inspection and last_inspection[0] == "exited" and facts[0] == "running")):
                                    kind = "recovery_in_progress"
                                emit(kind, observed=decision["observed"], inspection=inspection)
                        last_inspection = facts
                stop.wait(0.2)
        finally:
            stop.set()


def cli(args, emit, *, incident_since=None):
    emit("session_started", duration_s=args.duration, intervals_s={key: value[1] for key, value in TARGETS.items()},
         socket_timeout_s=TIMEOUT)
    tunnel = None
    reason = "elapsed"
    try:
        connection = ssh_args()
        match = existing_tunnel(connection)
        port = 18081 if match else args.port
        tunnel = None if match else open_tunnel(connection, args.port)
        emit("tunnel_connected", port=port, reused=bool(match))
        monitor(connection, port, args.duration, emit, incident_since=incident_since,
                record_probes=getattr(args, "record_probes", False))
    except KeyboardInterrupt:
        reason = "interrupted"
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        reason = "connection_or_monitor_error"
        emit("monitor_error", error=type(error).__name__, detail=str(error))
    finally:
        if tunnel:
            close_tunnel(tunnel)
        emit("session_finished", reason=reason)
    return 1 if reason == "connection_or_monitor_error" else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION, help="monitoring seconds (1 to 900)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="local port for an owned temporary tunnel")
    parser.add_argument("--output", type=Path, help="new JSONL evidence file")
    parser.add_argument("--record-probes", action="store_true", help="write individual HTTP observations to JSONL")
    parser.add_argument("--redact-error-details", action="store_true", help="omit diagnostic exception text from evidence")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.duration <= 900:
        parser.error("provide a valid port and a duration of 1 to 900 seconds")
    run_id = now().strftime("%Y%m%dT%H%M%S%fZ")
    destination = args.output or ROOT / "evidence" / "notice-service-vm" / "live-watch" / run_id / "events.jsonl"
    try:
        return save_watch(args, destination, ApprovalStore())
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"Cannot open the approval store or event file: {error}\n")


def save_watch(args, destination, store):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as events:
        publish_lock = Lock()

        def publish(event):
            line = json.dumps(event, ensure_ascii=False)
            with publish_lock:
                events.write(line + "\n")
                events.flush()
                if event["kind"] != "http_probe":
                    print(line, flush=True)

        def emit(kind, **data):
            if kind == "monitor_error" and (getattr(args, "redact_error_details", False)
                                            or getattr(args, "record_probes", False)):
                data.pop("detail", None)
            event = {"kind": kind, "emitted_at_utc": utc(now()), **data}
            try:
                registered = store.record_watch_event(event)
            except (OSError, ValueError, sqlite3.Error) as error:
                event["approval_error"] = type(error).__name__
                publish(event)
                raise RuntimeError("Could not save the approval event.") from error
            if registered:
                event["approval"] = registered
            publish(event)

        return cli(args, emit, incident_since=store.active_incident_since())


if __name__ == "__main__":
    raise SystemExit(main())

