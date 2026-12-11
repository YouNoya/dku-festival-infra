"""Run one bounded DB stop/start drill on the deployed Notice API."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import shlex
from threading import Event
import time
from uuid import uuid4

from deploy_notice_vm import APP_DIR, COMPOSE, ROOT, request, run_remote, ssh_args
from measure_notice_baseline import (
    PATH, TIMEOUT, close_tunnel, existing_tunnel, fetch_logs, get, open_tunnel, succeeded, timestamp,
)

HOLD_SECONDS = 15
FALLBACK_SECONDS = 38
PROBES = {"list": (PATH, 0.5), "live": ("/health/live", 1.0), "ready": ("/health/ready", 1.0)}
INSPECT = (
    '{"id":{{json .Id}},"state":{{json .State.Status}},"started_at":{{json .State.StartedAt}},'
    '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}},'
    '"volumes":[{{range .Mounts}}{{if eq .Type "volume"}}{{json .Name}}{{end}}{{end}}]}'
)


def remote(connection, command, timeout=12):
    return run_remote(connection, command, timeout=timeout, capture=True).strip()


def docker_state(connection, ids):
    raw = remote(connection, f"sudo -n docker inspect --format {shlex.quote(INSPECT)} {' '.join(ids.values())}")
    return dict(zip(ids, (json.loads(line) for line in raw.splitlines()), strict=True))


def prepare_services(connection):
    ids = {}
    for service in ("api", "db"):
        ids[service] = remote(connection, f"{APP_DIR} && {COMPOSE} ps -q {service}")
    if any(not value or not all(c in "0123456789abcdef" for c in value) or len(value) != 64
           for value in ids.values()):
        raise RuntimeError("Expected exactly one full container ID for each Compose service.")
    state = docker_state(connection, ids)
    if any(s["state"] != "running" or s["health"] != "healthy" for s in state.values()):
        raise RuntimeError("Both Compose services must be running and healthy before the drill.")
    if "infra-notices_notices_data" not in state["db"]["volumes"]:
        raise RuntimeError("The expected PostgreSQL volume is missing.")
    return ids, state


def timer_probe(connection, unit):
    probe = unit + "-probe"
    remote(connection, f"sudo -n systemd-run --quiet --unit={probe} --on-active=2s "
           f"--timer-property=AccuracySec=1s /usr/bin/echo NOTICE_TIMER_OK && sudo -n systemctl is-active {probe}.timer")
    time.sleep(4)
    return "NOTICE_TIMER_OK" in remote(connection, f"sudo -n journalctl -q -u {probe}.service --no-pager -o cat")


def start_drill(connection, unit, db_id):
    fallback = unit + "-fallback"
    compose = "/usr/bin/docker compose --env-file .env.notices"
    script = f"""
set -eu
event() {{ printf 'NOTICE_DRILL %s %s\\n' "$1" "$(date +%s.%N)"; }}
test "$({compose} ps -q db)" = {db_id}
systemd-run --quiet --unit={fallback} --on-active={FALLBACK_SECONDS}s --timer-property=AccuracySec=1s /usr/bin/docker start {db_id}
systemctl is-active --quiet {fallback}.timer
event fallback_armed
event db_stop_requested
if {compose} stop -t 10 db &&
   test "$(docker inspect --format '{{{{.State.Status}}}}:{{{{.State.ExitCode}}}}' {db_id})" = "exited:0"; then
    event db_stopped
    sleep {HOLD_SECONDS}
else
    event stop_unexpected
fi
event db_start_requested
{compose} start db
event db_start_returned
"""
    remote(connection, f"sudo -n systemd-run --quiet --no-block --expand-environment=no --unit={unit} "
           "--property=RuntimeMaxSec=34s --working-directory=/home/ubuntu/infra-notices "
           f"/usr/bin/flock -n /run/lock/notice-db-drill.lock /bin/sh -c {shlex.quote(script)}")


def journal(connection, unit):
    raw = remote(connection, f"sudo -n journalctl -q -u {unit}.service --no-pager -o cat")
    events = {}
    for line in raw.splitlines():
        if line.startswith("NOTICE_DRILL "):
            _, name, epoch = line.split()
            events[name] = datetime.fromtimestamp(float(epoch), timezone.utc).isoformat(timespec="milliseconds")
    return events


def sample_route(port, path, interval, stop, rows):
    while not stop.is_set():
        started = time.monotonic()
        row = get(port, path)
        row["finished_at_utc"] = timestamp()
        rows.append(row)
        stop.wait(max(0, interval - (time.monotonic() - started)))


def select_notice(base):
    code, _, page = request(base, PATH)
    if code == 200:
        for item in page["items"]:
            if item["title"].startswith("Solid Cloud 배포 검증"):
                path = f"/notices/{int(item['id'])}"
                code, _, detail = request(base, path)
                if code == 200 and detail == item:
                    return path, detail
    raise RuntimeError("No previously verified deployment notice was found on page 1.")


def observe(connection, port, unit, db_id, report):
    rows = report["probes"]
    stop = Event()
    with ThreadPoolExecutor(max_workers=len(PROBES)) as pool:
        jobs = [pool.submit(sample_route, port, path, interval, stop, rows[name])
                for name, (path, interval) in PROBES.items()]
        try:
            time.sleep(6)
            if any(len(series) < 3 or not all(map(succeeded, series)) for series in rows.values()):
                raise RuntimeError("Baseline probing was not healthy.")
            report["drill_launch_attempted"] = True
            start_drill(connection, unit, db_id)
            print("VM-side drill queued. Continuing all three HTTP probes.", flush=True)
            deadline = time.monotonic() + FALLBACK_SECONDS + 8
            while time.monotonic() < deadline:
                events = journal(connection, unit)
                report["vm_events"] = events
                started = events.get("db_start_returned")
                if started:
                    if all(len(series) >= 3 and all(succeeded(row) and row["started_at_utc"] >= started
                                                        for row in series[-3:]) for series in rows.values()):
                        break
                time.sleep(1)
        finally:
            stop.set()
            for job in jobs:
                job.result()


def analyze(connection, report):
    logs = fetch_logs(connection, {"/notices", "/health/live", "/health/ready"})
    events = report.get("vm_events", {})
    transitions = (
        ("db_stop_requested", "stopping"), ("db_stopped", "down"),
        ("db_start_requested", "recovering"), ("db_start_returned", "start_returned"),
    )
    for name, rows in report["probes"].items():
        counts = {}
        for row in rows:
            match = logs.get(row["request_id"])
            matched = match and match["status_code"] == row["status"]
            row["vm_log"] = match if matched else None
            observed_at = match["timestamp"] if matched else row["started_at_utc"]
            elapsed = datetime.fromisoformat(observed_at)
            phase = "before"
            for key, label in transitions:
                if key in events and elapsed >= datetime.fromisoformat(events[key]):
                    phase = label
            row["phase"] = phase
            row["phase_clock"] = "VM" if matched else "PC"
            code = row["error"] or str(row["status"])
            counts.setdefault(phase, Counter())[code] += 1
        report["status_counts"][name] = counts

    if "db_start_requested" in events:
        started = datetime.fromisoformat(events["db_start_requested"])
        report["recovery"] = {}
        for name in ("ready", "list"):
            consecutive = []
            first_bad = None
            first_good = None
            for row in report["probes"][name]:
                log = row["vm_log"]
                if not log or "db_stop_requested" not in events or log["timestamp"] < events["db_stop_requested"]:
                    continue
                received = datetime.fromisoformat(log["timestamp"])
                completed = received + timedelta(milliseconds=log["duration_ms"])
                if not succeeded(row):
                    first_bad = first_bad or row["finished_at_utc"]
                    consecutive.clear()
                elif received >= started:
                    first_good = first_good or {"vm_elapsed_s": round((completed - started).total_seconds(), 3),
                                                "pc_observed_at_utc": row["finished_at_utc"]}
                    consecutive.append(row["finished_at_utc"])
                    if len(consecutive) == 3:
                        report["recovery"][name] = {
                            "first_failure_pc_utc": first_bad,
                            "first_success": first_good,
                            "third_consecutive_success_pc_utc": consecutive[-1],
                            "first_failure_to_first_success_pc_s": round((
                                datetime.fromisoformat(first_good["pc_observed_at_utc"])
                                - datetime.fromisoformat(first_bad)).total_seconds(), 3) if first_bad else None,
                        }
                        break


def run(connection, port, unit, report):
    base = f"http://127.0.0.1:{port}"
    report["version_before"] = get(port, "/version", read_version=True)
    if not succeeded(report["version_before"]):
        raise RuntimeError("Version probe failed.")
    path, original = select_notice(base)
    ids, report["container_before"] = prepare_services(connection)
    report["timer_preflight_passed"] = timer_probe(connection, unit)
    if not report["timer_preflight_passed"]:
        raise RuntimeError("Independent VM-side timer preflight failed.")
    print(f"Preflight OK: version {report['version_before']['version']}, test notice {original['id']}, "
          f"tunnel {port}, independent timer verified.", flush=True)
    observe(connection, port, unit, ids["db"], report)
    report["vm_events"] = journal(connection, unit)
    for _ in range(6):
        report["container_after"] = docker_state(connection, ids)
        if all(state["health"] == "healthy" for state in report["container_after"].values()):
            break
        time.sleep(1)
    report["final_probes"] = {name: get(port, path) for name, (path, _) in PROBES.items()}
    code, _, restored = request(base, path)
    report["notice"] = {"id": original["id"], "status_after": code, "identical_after": original == restored}
    before, after = report["container_before"], report["container_after"]
    report["verification"] = {
        "api_same_id_and_start_time": before["api"]["id"] == after["api"]["id"]
        and before["api"]["started_at"] == after["api"]["started_at"],
        "same_db_restarted": before["db"]["id"] == after["db"]["id"]
        and before["db"]["started_at"] != after["db"]["started_at"],
        "same_db_volume": before["db"]["volumes"] == after["db"]["volumes"],
        "both_healthy": all(state["health"] == "healthy" for state in after.values()),
    }
    if report["verification"]["both_healthy"] and all(map(succeeded, report["final_probes"].values())):
        remote(connection, f"sudo -n systemctl stop {unit}-fallback.timer")
        report["fallback_timer_disarmed_after_verification"] = True
    analyze(connection, report)
    if (not all(report["verification"].values()) or not report["notice"]["identical_after"]
            or not all(map(succeeded, report["final_probes"].values())) or "db_stopped" not in report["vm_events"]
            or set(report.get("recovery", {})) != {"ready", "list"}):
        raise RuntimeError("Check saved drill evidence for incomplete verification.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18085, help="temporary SSH tunnel port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    connection = ssh_args()
    match = existing_tunnel(connection)
    tunnel = None if match else open_tunnel(connection, args.port)
    port = 18081 if match else args.port
    unit = "notice-db-drill-" + uuid4().hex[:12]
    report = {
        "started_at_utc": timestamp(), "port": port, "reused_tunnel": bool(match), "unit": unit,
        "settings": {"interval_s": {name: delay for name, (_, delay) in PROBES.items()},
                     "list_path": PATH, "socket_timeout_s": TIMEOUT,
                     "db_hold_s": HOLD_SECONDS, "fallback_delay_s": FALLBACK_SECONDS},
        "probes": {name: [] for name in PROBES}, "status_counts": {},
    }
    try:
        run(connection, port, unit, report)
    except (KeyboardInterrupt, Exception) as error:
        report["client_error"] = type(error).__name__
        raise
    finally:
        report["finished_at_utc"] = timestamp()
        run_id = datetime.fromisoformat(report["started_at_utc"]).strftime("%Y%m%dT%H%M%S%fZ")
        destination = ROOT / "evidence" / "notice-service-vm" / "db-drill" / run_id / "measurement.json"
        destination.parent.mkdir(parents=True, exist_ok=False)
        destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if tunnel:
            close_tunnel(tunnel)
        print(destination.relative_to(ROOT), flush=True)
    print(json.dumps(report["vm_events"]))
    print(json.dumps(report["status_counts"]))
    print(json.dumps(report["verification"]))


if __name__ == "__main__":
    main()

