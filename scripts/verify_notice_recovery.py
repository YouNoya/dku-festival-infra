"""Run one controlled VM drill for the approved PostgreSQL recovery CLI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from threading import Event
import time
from uuid import uuid4

from execute_notice_recovery import DEFAULT_PORT, LOG_TAG, START_LOCK, VM_DIRECTORY
from measure_notice_baseline import close_tunnel, get, listener_exists, open_tunnel, succeeded
from measure_notice_db_drill import (
    PROBES, docker_state, journal, prepare_services, remote, sample_route, select_notice, timer_probe,
)
from deploy_notice_vm import ROOT, request, ssh_args
from notice_approvals import VM, ApprovalStore

ACTOR = "과제 검증"
WATCH_PORT = 18086
CHECK_PORT = 18089
FALLBACK_SECONDS = 60


def command(script, *args, timeout=35):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / script), *args],
        check=True, capture_output=True, encoding="utf-8", timeout=timeout,
    )
    return json.loads(result.stdout)


def wait_event(path, kind, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event["kind"] == kind:
                    return event
        time.sleep(0.2)
    raise RuntimeError(f"Watch event {kind} did not arrive before the deadline.")


def stop_with_fallback(connection, unit, db_id):
    timer = unit + "-fallback"
    fallback = """
set -eu
if [ "$(docker inspect --format '{{.State.Status}}' "$1")" = exited ]; then
    printf '%s\\n' NOTICE_FALLBACK_START
    docker start "$1" >/dev/null
    printf '%s\\n' NOTICE_FALLBACK_RETURNED
fi
"""
    fallback_command = (
        f"systemd-run --quiet --expand-environment=no --unit={timer} --on-active={FALLBACK_SECONDS}s "
        f"--timer-property=AccuracySec=1s /usr/bin/flock -w 12 {START_LOCK} /bin/sh -c "
        f"{shlex.quote(fallback)} sh {db_id}"
    )
    script = f"""
set -eu
cd {VM_DIRECTORY}
event() {{ printf 'NOTICE_DRILL %s %s\\n' "$1" "$(date +%s.%N)"; }}
test "$(docker compose --env-file .env.notices ps -q db)" = {db_id}
{fallback_command}
systemctl is-active --quiet {timer}.timer
event fallback_armed
event db_stop_requested
docker compose --env-file .env.notices stop -t 10 db
test "$(docker inspect --format '{{{{.State.Status}}}}:{{{{.State.ExitCode}}}}' {db_id})" = exited:0
event db_stopped
"""
    remote(connection, f"sudo -n systemd-run --quiet --no-block --expand-environment=no --unit={unit} "
           f"--property=RuntimeMaxSec=20s /usr/bin/flock -n {START_LOCK} /bin/sh -c {shlex.quote(script)}")


def disarm_fallback(connection, unit):
    timer = shlex.quote(unit + "-fallback.timer")
    script = f"""
set -eu
if systemctl is-active --quiet {timer} && systemctl stop {timer} 2>/dev/null; then
    printf '%s\\n' disarmed
elif [ "$(systemctl show -p ActiveState --value {timer})" = inactive ]; then
    printf '%s\\n' already_inactive
else
    exit 1
fi
"""
    return remote(connection, f"sudo -n /bin/sh -c {shlex.quote(script)}")


def audit_source(connection, unit, execution_id, *, since=None):
    lower = datetime.fromisoformat(since).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if since else "5 minutes ago"
    messages = remote(connection, f"sudo -n journalctl -q -t {LOG_TAG} --since {shlex.quote(lower)} --no-pager -o json")
    markers, window = [], []
    for line in messages.splitlines():
        entry = json.loads(line)
        message = entry.get("MESSAGE", "")
        if since and re.fullmatch(r"execution=[0-9a-f]{32} (dispatch|returned|command_error)", message):
            window.append(message)
        if message.startswith(f"execution={execution_id} "):
            seen = datetime.fromtimestamp(int(entry["__REALTIME_TIMESTAMP"]) / 1_000_000, timezone.utc)
            markers.append({"message": message, "vm_journal_at_utc": seen.isoformat(timespec="milliseconds")})
    fallback = remote(connection, f"sudo -n journalctl -q -u {unit}-fallback.service --no-pager -o cat")
    timer = remote(connection, f"sudo -n systemctl show -p ActiveState --value {unit}-fallback.timer")
    return {
        "executor_markers": [entry["message"] for entry in markers],
        "executor_timeline": markers,
        **({"executor_window_since_vm_utc": since, "executor_window_markers": window} if since else {}),
        "fallback_markers": [line for line in fallback.splitlines() if line.startswith("NOTICE_FALLBACK_")],
        "fallback_timer_state_before_disarm": timer,
    }


def observe_failed_drill(connection, ids, unit, initial, report, detail_path, notice):
    """Keep the independent HTTP probes running while the VM can recover."""
    deadline = time.monotonic() + FALLBACK_SECONDS + 15
    while time.monotonic() < deadline:
        try:
            after = docker_state(connection, ids)
            if (after["db"]["started_at"] != initial["db"]["started_at"]
                    and all(row["state"] == "running" and row["health"] == "healthy" for row in after.values())):
                code, _, detail = request(f"http://127.0.0.1:{CHECK_PORT}", detail_path)
                report["http_after"] = check_http(CHECK_PORT)
                if code == 200 and all(map(succeeded, report["http_after"].values())):
                    report["container_after"] = after
                    report["notice"] = {"id": notice["id"], "status": code, "same_as_before": detail == notice}
                    report["vm_events"] = journal(connection, unit)
                    attempt = (report.get("result") or {}).get("execution") or {}
                    report["source"] = audit_source(connection, unit, attempt.get("execution_id"))
                    return True
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            report["last_fallback_observation_error"] = type(error).__name__
        time.sleep(1)
    report["fallback_observation_timed_out"] = True
    return False


def check_http(port):
    return {"version": get(port, "/version", read_version=True),
            **{name: get(port, route) for name, (route, _) in PROBES.items()}}


def validate_preflight(checks, *, s1):
    if not all(map(succeeded, checks.values())):
        raise RuntimeError("Version, liveness, readiness, and listing must return HTTP 200.")
    version = checks["version"]
    if s1 and (version.get("version"), version.get("db_pool_size")) != ("0.2.0", 4):
        raise RuntimeError("S1 requires Notice API 0.2.0 and database pool size 4.")


def graph_command(action, proposal_id, notice_id, *, timeout=35):
    return command("notice_recovery_graph.py", "--live", "--notice-id", str(notice_id),
                   action, proposal_id, timeout=timeout)


def prepare_graph_approval(report, proposal_id, notice_id):
    initial = graph_command("begin", proposal_id, notice_id)
    restored = graph_command("show", proposal_id, notice_id)
    report["graph_paused"] = initial
    report["graph_after_restart"] = restored
    if not (initial["process_id"] != restored["process_id"]
            and initial["thread_id"] == restored["thread_id"] == proposal_id
            and initial["phase"] == restored["phase"] == "waiting_for_approval"
            and initial["interrupt_id"] and initial["interrupt_id"] == restored["interrupt_id"]
            and initial["proposal"] == restored["proposal"]
            and restored["proposal"]["status"] == "pending"
            and restored["proposal"]["decision"] is None and restored["execution"] is None):
        raise RuntimeError("The new process did not restore the same pending proposal and approval checkpoint.")


def run(report, path, *, s1=False, langgraph=False):
    if langgraph:
        # Import before any outage so a missing dependency cannot consume the recovery window.
        import notice_recovery_graph  # noqa: F401

        if listener_exists(DEFAULT_PORT):
            raise RuntimeError("The recovery verification port is in use.")
    if ApprovalStore().active_incident_since() is not None:
        raise RuntimeError("An existing incident is open. The drill does not reuse or change it.")
    connection = ssh_args()
    if langgraph:
        if remote(connection, "hostname -s") != VM:
            raise RuntimeError("The SSH host is not the base Notice VM.")
        report["ssh_hostname"] = VM
    ids, initial = prepare_services(connection)
    report["container_before"] = initial
    unit = "notice-approved-drill-" + uuid4().hex[:12]
    report["vm_unit"] = unit
    if not timer_probe(connection, unit):
        raise RuntimeError("Independent VM timer preflight failed.")
    report["timer_preflight_passed"] = True
    tunnel = open_tunnel(connection, CHECK_PORT)
    watcher = None
    sample_pool = None
    sample_stop = Event()
    sample_jobs = []
    requested = False
    healthy = False
    stage = "preflight"
    try:
        base = f"http://127.0.0.1:{CHECK_PORT}"
        report["http_before"] = check_http(CHECK_PORT)
        validate_preflight(report["http_before"], s1=s1)
        detail_path, notice = select_notice(base)
        report["notice_before"] = {"id": notice["id"], "status": 200, "list_matches_detail": True}
        if s1:
            report["sample_intervals_s"] = {name: interval for name, (_, interval) in PROBES.items()}
            probes = report["http_samples"] = {name: [] for name in PROBES}
            sample_pool = ThreadPoolExecutor(max_workers=len(PROBES))
            sample_jobs = [sample_pool.submit(sample_route, CHECK_PORT, route, interval, sample_stop, probes[name])
                           for name, (route, interval) in PROBES.items()]
        events_path = path / "watch-events.jsonl"
        watcher = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(ROOT / "scripts/watch_notice.py"), "--duration", "85" if s1 else "50",
             "--port", str(WATCH_PORT), "--output", str(events_path),
             *(["--redact-error-details", "--record-probes"] if langgraph else [])],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        wait_event(events_path, "healthy", 12)
        print("Preflight HTTP and independent VM timer passed. Queueing one DB stop.", flush=True)
        requested = True
        stop_with_fallback(connection, unit, ids["db"])
        stage = "wait_for_fresh_proposal"
        event = wait_event(events_path, "db_stopped", 22)
        stage = "verify_stop_and_proposal"
        report["vm_events"] = journal(connection, unit)
        if not {"fallback_armed", "db_stopped"} <= report["vm_events"].keys():
            raise RuntimeError("Expected confirmed DB stop and an active fallback timer.")
        approval = event.get("approval") or {}
        if not approval.get("changed") or approval.get("status") != "pending":
            raise RuntimeError("Expected a fresh pending proposal for this drill.")
        proposal_id = approval["proposal_id"]
        report["proposal_id"] = proposal_id
        if langgraph:
            stage = "restore_approval_checkpoint"
            prepare_graph_approval(report, proposal_id, notice["id"])
            print("A fresh process reloaded the same pending approval checkpoint.", flush=True)
        print("Fresh proposal observed. Recording the explicit drill approval.", flush=True)
        stage = "record_explicit_approval"
        report["approval"] = command("notice_approvals.py", "approve", proposal_id, "--operator", ACTOR)
        if not report["approval"]["changed"]:
            raise RuntimeError("The explicit approval was not recorded.")
        stage = "execute_and_verify_recovery"
        if langgraph:
            report["graph_resume_requested_at_pc_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            result = graph_command("resume", proposal_id, notice["id"], timeout=45)
            report["graph_resume_returned_at_pc_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        else:
            result = command("execute_notice_recovery.py", "--notice-id", str(notice["id"]), "execute", proposal_id,
                             timeout=45)
        report["result"] = result
        execution = result.get("execution") or {}
        if execution.get("command_status") != "succeeded" or execution.get("verification_status") != "verified":
            raise RuntimeError("Approved execution or its service verification did not succeed.")
        stage = "verify_duplicate_and_final_state"
        if langgraph:
            if (result.get("thread_id") != proposal_id or result.get("phase") != "completed"
                    or result.get("process_id") in {
                        report["graph_paused"]["process_id"], report["graph_after_restart"]["process_id"]}):
                raise RuntimeError("The approved graph did not finish in a new process.")
            report["source_before_duplicate"] = audit_source(
                connection, unit, execution["execution_id"], since=report["vm_events"]["db_stop_requested"],
            )
            duplicate = graph_command("resume", proposal_id, notice["id"])
            report["duplicate"] = duplicate
            if duplicate.get("execution") != execution or duplicate.get("phase") != "completed":
                raise RuntimeError("The duplicate graph resume did not return the same completed execution.")
        else:
            duplicate = command("execute_notice_recovery.py", "execute", proposal_id)
            report["duplicate"] = {"reason": duplicate["reason"], "execution_id": duplicate["execution"]["execution_id"]}
            if duplicate["reason"] != "existing_execution" or duplicate["execution"]["execution_id"] != execution["execution_id"]:
                raise RuntimeError("A duplicate execution was not resolved to the existing record.")
        recovered = wait_event(events_path, "recovered", 8)
        report["watch_recovered_at"] = recovered["emitted_at_utc"]
        report["proposal_final"] = command("notice_approvals.py", "show", proposal_id)
        after = docker_state(connection, ids)
        report["container_after"] = after
        code, _, final_notice = request(base, detail_path)
        report["notice"] = {"id": notice["id"], "status": code, "same_as_before": final_notice == notice}
        report["http_after"] = check_http(CHECK_PORT)
        healthy = all(row["state"] == "running" and row["health"] == "healthy" for row in after.values())
        if (not healthy or final_notice != notice or after["api"]["started_at"] != initial["api"]["started_at"]
                or after["db"]["volumes"] != initial["db"]["volumes"]):
            raise RuntimeError("Final container and existing notice verification failed.")
        validate_preflight(report["http_after"], s1=s1)

        source = audit_source(
            connection, unit, execution["execution_id"],
            since=report["vm_events"]["db_stop_requested"] if langgraph else None,
        )
        report["source"] = source
        expected = [f"execution={execution['execution_id']} dispatch", f"execution={execution['execution_id']} returned"]
        if langgraph and not (
            report["source_before_duplicate"]["executor_window_markers"] == source["executor_window_markers"] == expected
        ):
            raise RuntimeError("The fixed VM journal window does not show exactly one approved execution before and after replay.")
        if source["executor_markers"] != expected or source["fallback_markers"] or report["proposal_final"]["status"] != "closed":
            raise RuntimeError("Start attribution or final proposal state did not match the drill.")
        report["verified"] = True
        print("Approved VM start, duplicate suppression, and recovery were verified.", flush=True)
    except (Exception, KeyboardInterrupt):
        report["failure_stage"] = stage
        if s1 and requested and not healthy:
            print("Approval path did not complete. Observing the existing VM fallback.", flush=True)
            healthy = observe_failed_drill(connection, ids, unit, initial, report, detail_path, notice)
        raise
    finally:
        try:
            if requested and healthy:
                try:
                    cleanup = disarm_fallback(connection, unit)
                    report["fallback_cleanup"] = cleanup
                    report["fallback_disarmed_after_health_check"] = cleanup == "disarmed"
                except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                    report["fallback_cleanup_error"] = type(error).__name__
                    if report["verified"]:
                        raise
            elif requested:
                report["fallback_left_armed_for_vm_recovery"] = True
        finally:
            sample_stop.set()
            if sample_pool is not None:
                sample_pool.shutdown()
            close_tunnel(tunnel)
            if watcher is not None:
                watcher.wait(timeout=88 if s1 else 53)
            for job in sample_jobs:
                job.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--s1", action="store_true", help="require v0.2.0 with pool size 4 and record continuous S1 probes")
    parser.add_argument("--langgraph", action="store_true", help="verify S1 through a restarted LangGraph process")
    args = parser.parse_args()
    if args.langgraph and not args.s1:
        parser.error("--langgraph requires --s1.")
    started = datetime.now(timezone.utc)
    evidence_dir = "s1-langgraph" if args.langgraph else ("s1-outage" if args.s1 else "approved-recovery")
    path = ROOT / "evidence" / "notice-service-vm" / evidence_dir / started.strftime("%Y%m%dT%H%M%S%fZ")
    path.mkdir(parents=True, exist_ok=False)
    report = {"started_at_utc": started.isoformat(), "verified": False}
    try:
        run(report, path, s1=args.s1, langgraph=args.langgraph)
    except (Exception, KeyboardInterrupt) as error:
        report["verified"] = False
        report["error"] = type(error).__name__
        raise
    finally:
        output = path / "verification.json"
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(output.relative_to(ROOT), flush=True)
    print(json.dumps({
        "proposal_id": report["proposal_id"], "execution_id": report["result"]["execution"]["execution_id"],
        "command_status": report["result"]["execution"]["command_status"],
        "verification_status": report["result"]["execution"]["verification_status"],
        "start_source": report["source"], "notice": report["notice"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

