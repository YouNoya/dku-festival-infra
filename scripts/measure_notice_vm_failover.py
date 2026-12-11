"""Observe one API VM stop and restart from the stable gateway entry point."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import subprocess
from threading import Event
import time
from urllib.request import Request, urlopen

import cloud
from measure_notice_baseline import close_tunnel, open_tunnel
from notice_failover import (APP, COMPOSE, HOLD, INTERVAL, LIST, MAX_RECOVERY, MIN_SUCCESS, PORT,
                             ROOT, connection, http, read_cloud_nodes, remote, timestamp, wait_backends)
from notice_failover_cloud import nodes

TARGET = "api-a"
SURVIVOR = "api-b"


def elapsed(a, b):
    return round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds(), 3)


def action(creds, lab, action_name):
    states, original = read_cloud_nodes(creds, lab)
    if any(states[k] != "Running" for k in ("gateway", SURVIVOR)) or original != "Running":
        raise RuntimeError("The gateway, survivor, and existing service must be running.")
    if action_name == "stop" and states[TARGET] == "Running":
        cloud._request(creds, "stopVirtualMachine", id=lab[TARGET]["id"], forced="false")
    elif action_name == "start" and states[TARGET] == "Stopped":
        cloud._request(creds, "startVirtualMachine", id=lab[TARGET]["id"])
    else:
        raise RuntimeError("The lab API VM is not in the expected state for the action.")


def wait_state(creds, lab, want, *, limit=90):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        states, original = read_cloud_nodes(creds, lab)
        if states[TARGET] == want:
            return states, original
        time.sleep(0.65)
    raise RuntimeError(f"The test VM did not reach {want}.")


def sample(path, rows, stop):
    while not stop.is_set():
        start = time.monotonic()
        rows.append(http(path))
        stop.wait(max(0, INTERVAL - (time.monotonic() - start)))


def fixture():
    request = Request(f"http://127.0.0.1:{PORT}/notices", method="POST",
                      data=b'{"title":"API VM failover fixture","body":"Dedicated lab data"}',
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=6) as response:
        body = json.load(response)
        if response.status != 201 or not isinstance(body["id"], int):
            raise RuntimeError("The isolated lab fixture was not created.")
        return body["id"]


def gateway_healthy(lab):
    return remote("gateway", lab, f"systemctl is-active haproxy && {APP} && {COMPOSE} "
                  "exec -T db pg_isready -h 127.0.0.1 -U notices -d notices").startswith("active\n")


def verify_loopback(lab):
    expected = {"gateway": {15432, 18080, 18082, 18083},
                TARGET: {15432, 18080}, SURVIVOR: {15432, 18080}}
    results = {}
    for role, ports in expected.items():
        rows = remote(role, lab, "ss -H -lnt").splitlines()
        listen = [row.split()[3] for row in rows if len(row.split()) >= 5]
        matched = {port: [x for x in listen if x.rpartition(":")[2] == str(port)] for port in ports}
        results[role] = all(addresses == [f"127.0.0.1:{port}"] for port, addresses in matched.items())
    if not all(results.values()):
        raise RuntimeError("The expected lab API, DB, and tunnel listener ports are not loopback-only.")
    return results


def stats(rows):
    codes = Counter(str(x["status"] if x["status"] is not None else x.get("error")) for x in rows)
    return {"sent": len(rows), "status_counts": dict(codes),
            "http_200": codes["200"], "failed": len(rows) - codes["200"],
            "backends_for_200": dict(Counter(x.get("backend") for x in rows if x["status"] == 200))}


def summarize(report):
    markers = report["events_utc"]
    boundary = [("transition", markers["stop_requested"]), ("off", markers["stopped_confirmed"]),
                ("rejoin", markers["start_requested"]), ("rejoined", markers["both_backends_returned"])]
    groups = {phase: [] for phase in ("baseline", "transition", "off", "rejoin", "rejoined")}
    routes = report["probes"]
    for rows in routes.values():
        for row in rows:
            phase = next((name for name, at in reversed(boundary) if row["sent_at"] >= at), "baseline")
            groups[phase].append(row)
    result = {key: stats(value) for key, value in groups.items()}
    total = stats([row for rows in routes.values() for row in rows])
    total["success_rate_pct"] = round(100 * total["http_200"] / total["sent"], 3)
    result["all"] = total
    off_end = markers["start_requested"]
    off_start = markers["stopped_confirmed"]
    for route, rows in routes.items():
        during = [x for x in rows if off_start <= x["sent_at"] < off_end and x["at"] < off_end]
        if len(during) < 3 or any(x["status"] != 200 or x.get("backend") != SURVIVOR for x in during):
            raise RuntimeError(f"Route {route} did not stay available on the survivor while the VM was stopped.")
    flat = sorted((r for rows in routes.values() for r in rows), key=lambda x: x["at"])
    failed = [x for x in flat if markers["stop_requested"] <= x["at"] < off_end and x["status"] != 200]
    result["last_error_before_rejoin_utc"] = failed[-1]["at"] if failed else None
    # Use fresh requests made after we confirmed Stopped when there was no observed failure.
    after = max(off_start, failed[-1]["at"]) if failed else off_start
    triples = {}
    for name, rows in routes.items():
        window = [x for x in rows if after <= x["sent_at"] < off_end]
        triple = next((window[i + 2]["at"] for i in range(len(window) - 2)
                       if all(x["status"] == 200 and x.get("backend") == SURVIVOR for x in window[i:i + 3])), None)
        if triple is None:
            raise RuntimeError("Could not confirm three consecutive successes through the survivor.")
        triples[name] = triple
    complete = max(triples.values())
    result["third_consecutive_200_per_route_utc"] = triples
    result["stable_at_utc"] = complete
    result["stop_request_to_stable_s"] = elapsed(markers["stop_requested"], complete)
    result["stop_confirmation_to_stable_s"] = elapsed(off_start, complete)
    result["target_achieved"] = result["stop_request_to_stable_s"] <= MAX_RECOVERY and total["success_rate_pct"] >= MIN_SUCCESS
    return result


def run(lab, report):
    creds = cloud.credentials()
    states, original = read_cloud_nodes(creds, lab)
    report["cloud_before"] = {"lab": states, "existing_service": original}
    if set(states.values()) != {"Running"} or original != "Running" or not gateway_healthy(lab):
        raise RuntimeError("Initial lab and existing service checks failed.")
    boot = remote(TARGET, lab, "cat /proc/sys/kernel/random/boot_id")
    marks = report["events_utc"]
    stop = Event()
    tunnel = open_tunnel(connection("gateway", lab), PORT)
    requested = False
    started = False
    try:
        report["initial_ready_backends"] = wait_backends(lab, 20)
        report["lab_loopback_listeners_verified"] = verify_loopback(lab)
        notice = fixture()
        report["notice_id"] = notice
        report["probes"] = {"list": [], "detail": []}
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(sample, path, report["probes"][label], stop)
                    for label, path in (("list", LIST), ("detail", f"/notices/{notice}"))]
            try:
                time.sleep(20)
                if any({x.get("backend") for x in lane if x["status"] == 200} != {"api-a", "api-b"}
                       or any(x["status"] != 200 for x in lane) for lane in report["probes"].values()):
                    raise RuntimeError("The baseline did not serve both routes on both healthy API VMs.")
                marks["stop_requested"] = timestamp()
                requested = True
                print("Stopping the dedicated API A VM once.", flush=True)
                action(creds, lab, "stop")
                states, original = wait_state(creds, lab, "Stopped")
                marks["stopped_confirmed"] = timestamp()
                report["cloud_during"] = {"lab": states, "existing_service": original}
                report["gateway_and_db_healthy_during"] = gateway_healthy(lab)
                if not report["gateway_and_db_healthy_during"] or states[SURVIVOR] != "Running":
                    raise RuntimeError("The survivor or the independent gateway/DB was not healthy.")
                print("API A is Stopped; measuring through the same gateway.", flush=True)
                time.sleep(HOLD)
                stop_check, _ = read_cloud_nodes(creds, lab)
                if stop_check[TARGET] != "Stopped":
                    raise RuntimeError("API A did not stay stopped through the hold interval.")
                report["stopped_at_end_of_hold"] = True
                marks["start_requested"] = timestamp()
                action(creds, lab, "start")
                started = True
                states, original = wait_state(creds, lab, "Running")
                report["cloud_after"] = {"lab": states, "existing_service": original}
                report["rejoined_backends"] = wait_backends(lab, 90)
                marks["both_backends_returned"] = timestamp()
                report["boot_id_changed"] = remote(TARGET, lab, "cat /proc/sys/kernel/random/boot_id") != boot
                if not report["boot_id_changed"] or original != "Running":
                    raise RuntimeError("The lab VM did not reboot or the existing service state changed.")
                time.sleep(8)
            finally:
                stop.set()
                for job in jobs:
                    job.result()
        report["metrics"] = summarize(report)
        report["verified"] = True
    finally:
        try:
            if requested and not started:
                states, _ = read_cloud_nodes(creds, lab)
                if states[TARGET] == "Stopping":
                    states, _ = wait_state(creds, lab, "Stopped")
                if states[TARGET] == "Stopped":
                    action(creds, lab, "start")
                    report["finally_restarted"] = True
                    wait_state(creds, lab, "Running")
                    wait_backends(lab, 90)
        finally:
            close_tunnel(tunnel)


def main():
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = ROOT / "evidence" / "notice-service-vm" / "api-vm-failover" / run_id / "measurement.json"
    path.parent.mkdir(parents=True, exist_ok=False)
    report = {"verified": False, "events_utc": {}, "poll_interval_per_route_s": INTERVAL, "hold_s_after_stopped": HOLD,
              "targets": {"overall_http_200_pct": MIN_SUCCESS, "stop_request_to_stable_s": MAX_RECOVERY}}
    try:
        run(nodes(), report)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print("API VM failover drill stopped:", report["error"], file=sys.stderr)
    finally:
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(path.relative_to(ROOT), flush=True)
    if report["verified"]:
        print(json.dumps(report["metrics"], ensure_ascii=False), flush=True)
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

