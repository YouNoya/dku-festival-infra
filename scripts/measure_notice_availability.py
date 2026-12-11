"""Measure GET availability through the existing Solid Cloud failover gateway."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import re
import shutil
import subprocess
import time

from measure_notice_baseline import close_tunnel, listener_exists, open_tunnel
from notice_failover import APP, BACKENDS, COMPOSE, LIST, PORT, ROOT, connection, name, remote
from notice_failover_cloud import nodes

INTERVAL = 5
WINDOW = 30 * 60
SAMPLES = WINDOW // INTERVAL
TIMEOUT = 3
MAX_START_DELAY = 1
TARGET_PERCENT = 99
FIXTURE_SOURCE = (
    "evidence/notice-service-vm/api-vm-failover/20261203T080501019003Z/measurement.json"
)
REQUEST_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I
)


def utc():
    return datetime.now(timezone.utc)


def iso(value):
    return value.isoformat(timespec="milliseconds")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def valid_notice(data):
    if not isinstance(data, dict):
        return False
    if not (type(data.get("id")) is int and data["id"] > 0
            and all(isinstance(data.get(field), str) for field in ("title", "body", "created_at"))):
        return False
    try:
        return datetime.fromisoformat(data["created_at"]).utcoffset() is not None
    except ValueError:
        return False


def valid_payload(route, data, notice_id):
    if route == "detail":
        return valid_notice(data) and data["id"] == notice_id
    if not isinstance(data, dict):
        return False
    if route == "version":
        return isinstance(data.get("version"), str) and bool(data["version"])
    if route == "ready":
        return data.get("status") == "ready"
    return (
        type(data.get("page")) is int and data["page"] == 1
        and type(data.get("page_size")) is int and data["page_size"] == 20
        and type(data.get("has_next")) is bool
        and isinstance(data.get("items"), list) and len(data["items"]) <= 20
        and all(valid_notice(item) for item in data["items"])
    )


def decode_output(raw):
    header, _, body = raw.partition(b"\r\n\r\n")
    lines = header.decode("iso-8859-1").splitlines()
    status_line = re.fullmatch(r"HTTP/1\.[01] (\d{3})(?: .*)?", lines[0]) if lines else None
    if not status_line:
        return None, {}, b""
    headers = {}
    for line in lines[1:]:
        key, separator, value = line.partition(":")
        if separator:
            headers[key.lower()] = value.strip()
    return int(status_line[1]), headers, body


def probe(curl, port, route, path, notice_id, *, slot=None, scheduled=None):
    started = time.monotonic()
    row = {
        "route": route, "path": path, "slot": slot, "scheduled_at_utc": scheduled,
        "started_at_utc": iso(utc()), "http_status": None, "request_id": None,
        "backend": None, "response_valid": None, "attempted": False,
    }
    try:
        result = subprocess.run(
            [curl, "-q", "--noproxy", "*", "--http1.1", "--silent", "--include",
             "--max-time", str(TIMEOUT), "--max-filesize", "262144",
             "--header", "Connection: close", f"http://127.0.0.1:{port}{path}"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4,
        )
    except OSError as error:
        row.update(outcome="generator_error", error_type=type(error).__name__)
    except subprocess.TimeoutExpired:
        row.update(outcome="generator_timeout")
    else:
        status, headers, raw = decode_output(result.stdout)
        request_id = headers.get("x-request-id", "")
        backend = headers.get("x-notice-backend")
        row.update(
            attempted=True, http_status=status, curl_exit=result.returncode,
            request_id=request_id if REQUEST_ID.fullmatch(request_id) else None,
            backend=backend if backend in BACKENDS else None,
        )
        if result.returncode == 28:
            row["outcome"] = "timeout"
        elif result.returncode in (5, 6, 7, 52, 55, 56):
            row["outcome"] = "connection_failure"
        elif result.returncode == 63 and status == 200:
            row.update(outcome="invalid_response", response_valid=False)
        elif result.returncode:
            row["outcome"] = "transfer_error"
        elif status != 200:
            row["outcome"] = "http_5xx" if status and status >= 500 else "http_other"
        else:
            try:
                data = json.loads(raw)
            except (UnicodeError, ValueError):
                data = None
            valid = (
                headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"
                and valid_payload(route, data, notice_id)
            )
            row.update(outcome="success" if valid else "invalid_response", response_valid=valid)
            if route == "version" and valid:
                row["version"] = data["version"]
                if type(data.get("db_pool_size")) is int:
                    row["db_pool_size"] = data["db_pool_size"]
    row.update(finished_at_utc=iso(utc()), client_ms=round((time.monotonic() - started) * 1000, 3))
    return row


def matches_lab(version, lab):
    backend = version["backend"]
    request_id = version["request_id"]
    if version["outcome"] != "success" or not backend or not request_id:
        return False
    # The backend label selects a known lab VM. Require the same request in that VM's API log.
    output = remote(
        backend, lab,
        f"{APP} && {COMPOSE} logs --no-color --no-log-prefix --since 1m --tail 200 api"
        f" | grep -F -- '{request_id}' || true",
        timeout=12,
    )
    for line in output.splitlines():
        if line.startswith("{"):
            entry = json.loads(line)
            if (entry.get("request_id"), entry.get("method"), entry.get("path"),
                entry.get("status_code")) == (request_id, "GET", "/version", 200):
                return True
    return False


def choose_tunnel(curl, lab):
    if listener_exists(PORT):
        version = probe(curl, PORT, "version", "/version", None)
        if matches_lab(version, lab):
            return PORT, None, version
    # Reuse a proven listener, or take an unused port without closing someone else's tunnel.
    port = next((candidate for candidate in (PORT, 18095, 18096, 18097)
                 if not listener_exists(candidate)), None)
    if port is None:
        raise RuntimeError("No free lab tunnel port.")
    if remote("gateway", lab, "hostname -s && systemctl is-active haproxy", timeout=12).splitlines() != [
        name("gateway"), "active"
    ]:
        raise RuntimeError("Lab gateway identity or HAProxy readiness check failed.")
    tunnel = open_tunnel(connection("gateway", lab), port)
    try:
        version = probe(curl, port, "version", "/version", None)
        if not matches_lab(version, lab):
            raise RuntimeError("The lab API request could not be matched to its VM log.")
        return port, tunnel, version
    except BaseException:
        close_tunnel(tunnel)
        raise


def route_summary(rows, expected):
    attempted = [row for row in rows if row["attempted"]]
    outcomes = Counter(row["outcome"] for row in attempted)
    good = outcomes["success"]
    return {
        "scheduled": expected, "attempted": len(attempted), "success": good,
        "failed": len(attempted) - good, "unattempted": expected - len(attempted),
        "generator_outcomes": dict(Counter(row["outcome"] for row in rows if not row["attempted"])),
        "failure_types": {key: count for key, count in outcomes.items() if key != "success"},
        "status_counts": dict(Counter(str(row["http_status"]) for row in attempted)),
        "backends_for_success": dict(Counter(row["backend"] for row in attempted
                                             if row["outcome"] == "success")),
        "success_pct": round(100 * good / len(attempted), 6) if attempted else None,
        "allowed_failures": expected - ((TARGET_PERCENT * expected + 99) // 100),
    }


def observe(curl, port, paths, notice_id, start_mono, start_utc, output, samples):
    with ThreadPoolExecutor(max_workers=2) as pool:
        for slot in range(1, SAMPLES + 1):
            offset = (slot - 1) * INTERVAL
            due = start_mono + offset
            time.sleep(max(0, due - time.monotonic()))
            scheduled = iso(start_utc + timedelta(seconds=offset))
            if time.monotonic() - due > MAX_START_DELAY:
                pair = [
                    {"route": route, "path": path, "slot": slot, "scheduled_at_utc": scheduled,
                     "attempted": False, "outcome": "schedule_missed"}
                    for route, path in paths.items()
                ]
            else:
                futures = [pool.submit(probe, curl, port, route, path, notice_id,
                                       slot=slot, scheduled=scheduled)
                           for route, path in paths.items()]
                pair = [future.result() for future in futures]
            for row in pair:
                samples.append(row)
                output.write(json.dumps(row) + "\n")
            output.flush()
            if slot % 12 == 0:
                print(f"Slots recorded: {slot}/{SAMPLES} per route", flush=True)
        time.sleep(max(0, start_mono + WINDOW - time.monotonic()))


def main():
    curl = shutil.which("curl.exe")
    if not curl:
        raise RuntimeError("Windows curl.exe is required.")
    fixture = json.loads((ROOT / FIXTURE_SOURCE).read_text(encoding="utf-8"))
    notice_id = fixture["notice_id"]
    if type(notice_id) is not int or notice_id <= 0 or fixture["verified"] is not True:
        raise RuntimeError("The prior failover evidence does not identify a verified lab notice.")
    paths = {"list": LIST, "detail": f"/notices/{notice_id}"}
    start_checks = utc()
    lab = nodes()
    port, tunnel, version = choose_tunnel(curl, lab)
    samples = []
    try:
        checks = {"ready": "/health/ready", **paths}
        before = [version] + [probe(curl, port, route, path, notice_id) for route, path in checks.items()]
        if not all(row["outcome"] == "success" and row["backend"] in BACKENDS for row in before):
            raise RuntimeError("Lab readiness or known notice read did not pass preflight.")
        run_id = start_checks.strftime("%Y%m%dT%H%M%S%fZ")
        evidence = ROOT / "evidence" / "notice-service-vm" / "read-availability" / run_id
        evidence.mkdir(parents=True)
        start_mono = time.monotonic() + 2
        start_utc = utc() + timedelta(seconds=2)
        report = {
            "plan": {
                "window_start_utc": iso(start_utc),
                "window_end_utc": iso(start_utc + timedelta(seconds=WINDOW)),
                "window_s": WINDOW, "interval_s": INTERVAL, "per_route": SAMPLES,
                "max_concurrent": 2, "request_timeout_s": TIMEOUT,
                "max_schedule_delay_s": MAX_START_DELAY, "target_success_pct_per_route": TARGET_PERCENT,
                "fixture_source": FIXTURE_SOURCE, "notice_id": notice_id, "routes": paths,
                "local_port": port, "tunnel": "reused_verified" if tunnel is None else "temporary_verified",
                "identity_evidence": "version_request_id_matched_to_lab_api_vm_log",
            },
            "before": before,
        }
        write_json(evidence / "plan.json", report)
        print(json.dumps(report["plan"]), flush=True)
        print(evidence.relative_to(ROOT), flush=True)
        reason = None
        try:
            with (evidence / "samples.jsonl").open("x", encoding="utf-8") as output:
                observe(curl, port, paths, notice_id, start_mono, start_utc, output, samples)
        except KeyboardInterrupt:
            reason = "interrupted"
        except (OSError, RuntimeError) as error:
            reason = type(error).__name__
        report["window_collection_ended_at_utc"] = iso(utc())
        report["after"] = [probe(curl, port, route, path, notice_id) for route, path in checks.items()]
        if tunnel is not None:
            report["temporary_ssh_alive_after_window"] = tunnel.poll() is None
        report["local_listener_reachable_after_window"] = listener_exists(port)
        report["per_route"] = {
            route: route_summary([row for row in samples if row["route"] == route], SAMPLES)
            for route in paths
        }
        report["aggregate"] = route_summary(samples, 2 * SAMPLES)
        report["incomplete_reason"] = reason or (
            "missing_attempts" if report["aggregate"]["unattempted"] else None
        )
        for result in report["per_route"].values():
            result["slo"] = (
                "incomplete" if report["incomplete_reason"]
                else "met" if result["failed"] <= result["allowed_failures"] else "missed"
            )
        write_json(evidence / "summary.json", report)
        print(json.dumps(report["per_route"]), flush=True)
        print((evidence / "summary.json").relative_to(ROOT), flush=True)
        return 2 if report["incomplete_reason"] else (
            3 if any(row["slo"] == "missed" for row in report["per_route"].values()) else 0
        )
    finally:
        if tunnel is not None:
            close_tunnel(tunnel)


if __name__ == "__main__":
    raise SystemExit(main())
