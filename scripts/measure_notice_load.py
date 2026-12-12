"""Compare bounded read traffic levels on the deployed Notice API."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import shlex
import subprocess
from threading import Event
import time

from deploy_notice_vm import ROOT, run_remote, ssh_args
from measure_notice_baseline import (
    PATH, TIMEOUT, attach_logs, close_tunnel, existing_tunnel, fetch_logs, get,
    health, open_tunnel, succeeded, timestamp,
)


PROFILE = (("low", 2), ("medium", 5), ("high", 10), ("return_to_low", 2))
STAGE_SECONDS = 30
WORKERS = 5
METRICS_INTERVAL = 5
ERROR_LIMIT = 3
READY_LIMIT = 2

# This Python code runs over SSH and reads only host counters and Docker status.
SNAPSHOT = r"""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess


def counters():
    return [int(value) for value in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


docker = ['sudo', '-n', 'docker']
project = 'label=com.docker.compose.project=infra-notices'
format_ps = '{{.Label "com.docker.compose.service"}}|{{.Names}}|{{.State}}|{{.Status}}'
containers = subprocess.check_output(
    docker + ['ps', '-a', '--filter', project, '--format', format_ps], text=True, timeout=5
)
services = {}
for line in containers.splitlines():
    service, name, state, status = line.split('|', 3)
    if service in ('api', 'db'):
        services[service] = {'name': name, 'state': state, 'status': status}
running = [info['name'] for info in services.values() if info['state'] == 'running']
started = utc()
before = counters()
stats = subprocess.check_output(
    docker + ['stats', '--no-stream', '--format', '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}'] + running,
    text=True, timeout=6
) if running else ''
after = counters()
for line in stats.splitlines():
    name, cpu, memory = line.split('|', 2)
    for info in services.values():
        if info['name'] == name:
            info.update(cpu_pct=float(cpu.rstrip('%')), memory_usage=memory)
fields = [b - a for a, b in zip(before, after)]
total = sum(fields)
mem = {key: int(value.split()[0]) for line in Path('/proc/meminfo').read_text().splitlines()
       for key, value in [line.split(':', 1)] if key in ('MemTotal', 'MemAvailable')}
print(json.dumps({
    'vm_window_started_at_utc': started, 'vm_sampled_at_utc': utc(),
    'vm_busy_pct': round((total - fields[3] - fields[4]) / total * 100, 3) if total else None,
    'vm_iowait_pct': round(fields[4] / total * 100, 3) if total else None,
    'vm_steal_pct': round(fields[7] / total * 100, 3) if total else None,
    'mem_available_mib': round(mem['MemAvailable'] / 1024, 3),
    'mem_total_mib': round(mem['MemTotal'] / 1024, 3), 'services': services
}))
"""


def snapshot(connection):
    return json.loads(run_remote(
        connection, "python3 -c " + shlex.quote(SNAPSHOT), timeout=13, capture=True
    ))


def watch_stage(connection, port, stop, stop_for_health, snapshotter=snapshot):
    resources = []
    unhealthy = 0
    while not stop.is_set():
        started = time.perf_counter()
        ready = get(port, "/health/ready")
        unhealthy = 0 if succeeded(ready) else unhealthy + 1
        if unhealthy >= READY_LIMIT:
            stop_for_health.set()
        sample = {"pc_sample_started_at_utc": timestamp(), "ready": ready}
        try:
            sample.update(snapshotter(connection))
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            sample["resource_error"] = type(error).__name__
        resources.append(sample)
        stop.wait(max(0, METRICS_INTERVAL - (time.perf_counter() - started)))
    return resources


def severe(row):
    return row["error"] == "timeout" or (row["status"] is not None and row["status"] >= 500)


def scheduled_lookup(port, rate, slot, visitor_period):
    sample = get(port, PATH)
    if visitor_period:
        sample.update(slot=slot, visitor=1 + slot % (rate * visitor_period))
    return sample


def run_stage(connection, port, name, rate, duration, pool, *, workers=WORKERS, snapshotter=snapshot, visitor_period=None):
    stage = {"name": name, "target_rps": rate, "target_seconds": duration, "health_before": health(port),
             "samples": [], "skipped_capacity": 0, "missed_schedule": 0, "stop_reason": None}
    if not all(map(succeeded, stage["health_before"].values())):
        stage["stop_reason"] = "health_before"
        stage.update(window_s=0.0, resources=[], health_after=health(port))
        return stage

    stop = Event()
    stop_for_health = Event()
    pending = []
    failures = 0
    stage["started_at_utc"] = timestamp()
    window_start = time.perf_counter()
    monitor = pool.submit(watch_stage, connection, port, stop, stop_for_health, snapshotter)
    try:
        for slot in range(rate * duration + 1):
            delay = window_start + slot / rate - time.perf_counter()
            stop_for_health.wait(max(0, delay))
            complete = [f for f in pending if f.done()]
            pending = [f for f in pending if f not in complete]
            for future in complete:
                row = future.result()
                stage["samples"].append(row)
                failures += severe(row)
            if stop_for_health.is_set() or failures >= ERROR_LIMIT:
                stage["stop_reason"] = "repeated_ready_failure" if stop_for_health.is_set() else "timeout_or_5xx_limit"
                break
            if slot == rate * duration:
                break
            if time.perf_counter() >= window_start + (slot + 1) / rate:
                stage["missed_schedule"] += 1
            elif len(pending) >= workers:
                stage["skipped_capacity"] += 1
            else:
                pending.append(pool.submit(scheduled_lookup, port, rate, slot, visitor_period))

        stage["window_s"] = round(time.perf_counter() - window_start, 3)
        for future in pending:
            row = future.result()
            stage["samples"].append(row)
            failures += severe(row)
    finally:
        stop.set()
        stage["resources"] = monitor.result()
    stage["samples"].sort(key=lambda row: row["started_at_utc"])
    stage["health_after"] = health(port)
    if not stage["stop_reason"]:
        if stop_for_health.is_set() or not all(map(succeeded, stage["health_after"].values())):
            stage["stop_reason"] = "health_after"
        elif failures >= ERROR_LIMIT:
            stage["stop_reason"] = "timeout_or_5xx_limit"
    return stage


def resource_summary(stage):
    good = [row for row in stage["resources"] if "resource_error" not in row]
    available = [row["mem_available_mib"] for row in good]
    values = [row["vm_busy_pct"] for row in good if row["vm_busy_pct"] is not None]
    result = {
        "resource_samples": len(good),
        "vm_cpu_pct_mean": round(sum(values) / len(values), 3) if values else None,
        "vm_cpu_pct_peak": max(values, default=None),
        "vm_mem_available_mib_min": min(available, default=None),
        "container_cpu_pct_peak": {},
        "container_status": {},
    }
    for service in ("api", "db"):
        rows = [row["services"][service] for row in good if service in row["services"]]
        result["container_cpu_pct_peak"][service] = max(
            (row["cpu_pct"] for row in rows if "cpu_pct" in row), default=None
        )
        result["container_status"][service] = sorted({row["status"] for row in rows})
    return result


def collect(connection, port, match, duration, *, profile=PROFILE, workers=WORKERS, db_snapshot=None,
            progress=None, snapshotter=snapshot, log_reader=fetch_logs, visitor_period=None):
    report = {
        "started_at_utc": timestamp(),
        "conditions": {
            "method": "GET", "path": PATH, "socket_timeout_s": TIMEOUT, "http_connection": "new per request",
            "planned_profile": profile, "target_stage_s": duration, "max_concurrent_list_requests": workers,
            "metrics_interval_s": METRICS_INTERVAL, "timeout_or_5xx_limit_per_stage": ERROR_LIMIT,
            "consecutive_ready_failure_limit": READY_LIMIT, "port": port, "reused_tunnel": bool(match),
            "existing_tunnel_probe_vm_log": match, "percentile_method": "nearest rank",
        },
        "initial_health": health(port),
        "version_before": get(port, "/version", read_version=True),
        "stages": [],
    }
    if not succeeded(report["version_before"]) or not all(map(succeeded, report["initial_health"].values())):
        raise RuntimeError("Preflight did not return healthy status and version.")
    report["preflight_resources"] = snapshotter(connection)
    if set(report["preflight_resources"]["services"]) != {"api", "db"}:
        raise RuntimeError("Preflight did not find both Compose services.")
    if progress:
        progress("preflight", report)
    else:
        print(f"Preflight: version {report['version_before']['version']}, live and ready 200, port {port}.", flush=True)

    hold = False
    with ThreadPoolExecutor(max_workers=workers + 1) as pool:
        for name, rate in profile:
            if hold and name != "return_to_low":
                continue
            if progress:
                progress("stage_start", {"name": name, "target_rps": rate, "duration": duration})
            before = db_snapshot(connection) if db_snapshot else None
            stage = run_stage(connection, port, name, rate, duration, pool, workers=workers, snapshotter=snapshotter,
                              visitor_period=visitor_period)
            if db_snapshot:
                stage["db_before"] = before
                stage["db_after"] = db_snapshot(connection)
            report["stages"].append(stage)
            hold = hold or stage["stop_reason"] is not None
            if progress:
                progress("stage_end", stage)
            else:
                print(f"{name}: {len(stage['samples'])} GET requests; stop={stage['stop_reason']}.", flush=True)

    report["final_health"] = health(port)
    report["final_list"] = get(port, PATH)
    report["version_after"] = get(port, "/version", read_version=True)
    try:
        logs = log_reader(connection, {"/notices"})
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        logs = {}
        report["log_collection_error"] = type(error).__name__
    measured = [stage for stage in report["stages"] if stage["samples"]]
    attach_logs(measured, logs)
    for stage in report["stages"]:
        samples = stage["samples"]
        window = stage["window_s"]
        stage.setdefault("summary", {})
        stage["summary"].update(
            resource_summary(stage),
            actual_rps=round(len(samples) / window, 3) if window else None,
            status_counts=dict(Counter(str(row["status"]) for row in samples if row["status"] is not None)),
            missing_status_count=sum(row["status"] is None for row in samples),
            matched_success=sum(succeeded(row) and row["vm_log"] is not None for row in samples),
        )
    report["finished_at_utc"] = timestamp()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18084, help="temporary tunnel port if 18081 cannot be verified")
    parser.add_argument("--stage-seconds", type=int, default=STAGE_SECONDS, help="duration of each level (1 to 30)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.stage_seconds <= STAGE_SECONDS:
        parser.error("use a valid port and a stage duration of 1 to 30 seconds")
    connection = ssh_args()
    match = existing_tunnel(connection)
    tunnel = None if match else open_tunnel(connection, args.port)
    try:
        report = collect(connection, 18081 if match else args.port, match, args.stage_seconds)
    finally:
        if tunnel:
            close_tunnel(tunnel)

    run_id = datetime.fromisoformat(report["started_at_utc"]).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = ROOT / "evidence" / "notice-service-vm" / "load" / run_id / "measurement.json"
    destination.parent.mkdir(parents=True, exist_ok=False)
    destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for stage in report["stages"]:
        print(json.dumps({"name": stage["name"], "target_rps": stage["target_rps"], **stage["summary"]}))
    print(destination.relative_to(ROOT))


if __name__ == "__main__":
    main()

