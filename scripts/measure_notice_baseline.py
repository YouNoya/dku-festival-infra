"""Measure the deployed Notice API through the school's VPN and SSH tunnel."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import math
import socket
import subprocess
import time

from deploy_notice_vm import APP_DIR, COMPOSE, ROOT, run_remote, ssh_args


PATH = "/notices?page=1&page_size=20"
TIMEOUT = 3
INTERVAL = 0.5
WARMUP = 3
COUNT = 40
ROUNDS = 3


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def get(port, path, *, read_version=False):
    started_at = timestamp()
    connection = HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
    row = {"started_at_utc": started_at, "status": None, "request_id": None, "error": None}
    started = time.perf_counter()
    try:
        connection.request("GET", path, headers={"Connection": "close"})
        with connection.getresponse() as response:
            row["status"] = response.status
            row["request_id"] = response.getheader("X-Request-ID")
            body = response.read()
            elapsed_ms = (time.perf_counter() - started) * 1000
            row["response_bytes"] = len(body)
    except (OSError, HTTPException) as error:
        elapsed_ms = (time.perf_counter() - started) * 1000
        row["error"] = "timeout" if isinstance(error, TimeoutError) else type(error).__name__
    finally:
        connection.close()
    row["client_ms"] = round(elapsed_ms, 3)
    if read_version and row["status"] == 200 and row["error"] is None:
        version = json.loads(body)
        row["version"] = version["version"]
        if "db_pool_size" in version:
            row["db_pool_size"] = version["db_pool_size"]
    return row


def health(port):
    return {name: get(port, f"/health/{name}") for name in ("live", "ready")}


def succeeded(row):
    return row["status"] == 200 and row["error"] is None


def fetch_logs(connection, paths, *, since="10m"):
    output = run_remote(
        connection,
        f"{APP_DIR} && {COMPOSE} logs --no-color --no-log-prefix --since {since} --tail 2000 api",
        capture=True,
    )
    logs = {}
    keys = ("timestamp", "request_id", "method", "path", "status_code", "duration_ms")
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        entry = json.loads(line)
        if entry.get("method") == "GET" and entry.get("path") in paths and all(key in entry for key in keys):
            logs[entry["request_id"]] = {key: entry[key] for key in keys}
    return logs


def listener_exists(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def existing_tunnel(connection):
    if listener_exists(18081):
        version = get(18081, "/version")
        if succeeded(version) and version["request_id"]:
            logs = fetch_logs(connection, {"/version"}, since="1m")
            match = logs.get(version["request_id"])
            return match if match and match["status_code"] == 200 else None
    return None


def open_tunnel(connection, port):
    if listener_exists(port):
        raise RuntimeError(f"Port {port} is in use. Choose an unused port with --port.")
    ssh, target = connection
    tunnel = subprocess.Popen(
        [*ssh, "-N", "-o", "ExitOnForwardFailure=yes", "-L", f"127.0.0.1:{port}:127.0.0.1:18080", target],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while tunnel.poll() is None and time.monotonic() < deadline:
            if listener_exists(port) and tunnel.poll() is None:
                return tunnel
            time.sleep(0.2)
        raise RuntimeError("SSH tunnel unavailable. Check the school VPN and the existing SSH settings.")
    except BaseException:
        close_tunnel(tunnel)
        raise


def close_tunnel(tunnel):
    if tunnel.poll() is None:
        tunnel.terminate()
        tunnel.wait(timeout=5)


def measure(port):
    for _ in range(WARMUP):
        get(port, PATH)
        time.sleep(INTERVAL)

    samples = []
    next_start = time.perf_counter()
    for _ in range(COUNT):
        time.sleep(max(0, next_start - time.perf_counter()))
        next_start = time.perf_counter() + INTERVAL
        samples.append(get(port, PATH))
    return samples


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"p50": None, "p95": None}
    return {
        "p50": ordered[math.ceil(0.5 * len(ordered)) - 1],
        "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
    }


def attach_logs(rounds, logs):
    for run in rounds:
        samples = run["samples"]
        successful = [row for row in samples if succeeded(row)]
        for row in samples:
            matched = logs.get(row["request_id"])
            row["vm_log"] = matched if matched and matched["status_code"] == row["status"] else None
        server_ms = [row["vm_log"]["duration_ms"] for row in successful if row["vm_log"]]
        run["summary"] = {
            "total": len(samples),
            "http_200_complete": len(successful),
            "success_rate_pct": 100 * len(successful) / len(samples),
            "http_non_200": sum(row["status"] not in (None, 200) and row["error"] is None for row in samples),
            "timeouts": sum(row["error"] == "timeout" for row in samples),
            "other_errors": sum(row["error"] not in (None, "timeout") for row in samples),
            "client_ms": percentiles(row["client_ms"] for row in successful),
            "vm_ms": percentiles(server_ms),
            "matched_logs": sum(row["vm_log"] is not None for row in samples),
        }


def collect(connection, port, existing_match):
    report = {
        "started_at_utc": timestamp(),
        "release": {"recorded_version": "0.1.0", "recorded_deployed_at_utc": "2026-12-01T11:49:18Z",
                    "record_source": "docs/NOTICE_VM.md"},
        "conditions": {
            "method": "GET", "path": PATH, "interval_s": INTERVAL, "count_per_round": COUNT,
            "round_count": ROUNDS, "socket_timeout_s": TIMEOUT, "warmup_per_round": WARMUP,
            "concurrency": 1, "http_connection": "new per request", "percentile_method": "nearest rank",
            "port": port, "reused_tunnel": bool(existing_match), "existing_tunnel_probe_vm_log": existing_match,
        },
        "rounds": [],
    }
    report["version_before"] = get(port, "/version", read_version=True)
    report["initial_health"] = health(port)
    if not succeeded(report["version_before"]) or not all(map(succeeded, report["initial_health"].values())):
        raise RuntimeError("Preflight failed. Check /version, /health/live and /health/ready.")
    print(f"Preflight: version {report['version_before']['version']}, live 200, ready 200; port {port} "
          f"({'existing verified tunnel' if existing_match else 'temporary tunnel'}).", flush=True)

    for number in range(1, ROUNDS + 1):
        before = health(port)
        samples = measure(port)
        after = health(port)
        report["rounds"].append({"round": number, "health_before": before, "health_after": after, "samples": samples})
        print(f"Round {number}/{ROUNDS}: {len(samples)} requests captured.", flush=True)
    report["version_after"] = get(port, "/version", read_version=True)
    try:
        logs = fetch_logs(connection, {"/notices"})
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as error:
        logs = {}
        report["log_collection_error"] = type(error).__name__
    attach_logs(report["rounds"], logs)
    report["finished_at_utc"] = timestamp()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18083, help="temporary tunnel port if 18081 cannot be verified")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    connection = ssh_args()
    match = existing_tunnel(connection)
    if match:
        report = collect(connection, 18081, match)
    else:
        tunnel = open_tunnel(connection, args.port)
        try:
            report = collect(connection, args.port, None)
        finally:
            close_tunnel(tunnel)

    run_id = report["started_at_utc"].replace(":", "").replace("-", "").replace(".", "").replace("+0000", "Z")
    directory = ROOT / "evidence" / "notice-service-vm" / "baseline" / run_id
    directory.mkdir(parents=True, exist_ok=False)
    destination = directory / "measurement.json"
    destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for run in report["rounds"]:
        print(json.dumps({"round": run["round"], **run["summary"]}))
    print(destination.relative_to(ROOT))


if __name__ == "__main__":
    main()

