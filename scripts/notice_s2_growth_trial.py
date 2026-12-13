"""Measure bounded S2 lookup traffic on an isolated Compose service."""
from collections import Counter
from contextlib import ExitStack
from http.client import HTTPException
from time import sleep
from notice_festival_relay import request_upstream, trial_tunnel
import json
from urllib.request import urlopen
from deploy_notice_vm import request
import os
from pathlib import Path
import subprocess
import sys

from measure_notice_baseline import get, succeeded
from measure_notice_growth import DURATION, PROFILE as BASE_PROFILE, WORKERS, summarize
from measure_notice_load import SNAPSHOT, collect
from notice_s1_approval_trial import PORT, Trial, run
from notice_s1_worker import ORIGIN as PUBLIC, call, published_notices

PROFILE = (*BASE_PROFILE[:-1], ("growth_40", 40), BASE_PROFILE[-1])


def public_evidence(report, indexes, offset):
    """Keep request metadata and corresponding logs out of the rest of the raw report."""
    stages = []
    for stage in report["stages"]:
        samples = []
        for row in stage["samples"]:
            error = row["error"]
            sample = {key: row[key] for key in ("started_at_utc", "status", "request_id", "client_ms")}
            sample.update(slot=row["slot"], visitor=row["visitor"], response_bytes=row.get("response_bytes"))
            sample["error"] = "request_error" if error not in (None, "timeout") else error
            log = row["vm_log"]
            sample["vm_log"] = {key: log[key] for key in
                                ("request_id", "timestamp", "path", "status_code", "duration_ms")} if log else None
            samples.append(sample)
        stages.append({"index": offset + indexes[stage["name"]], "started_at_utc": stage.get("started_at_utc"),
                       "window_s": stage["window_s"], "samples": samples})
    return stages


POOL_PORT = PORT + 1


def pool_policy(row):
    # Compare the actual 15 s observation against a fixed, documented policy.
    return (row["target"] == 20 and not row["stop"] and (row["actual"] or 0) >= 19
            and row["sent"] >= 285 and row["ok"] >= row["sent"] * .99
            and row["matched"] == row["ok"] and row["vm_p95"] is not None
            and row["db_sessions"] is not None and row["db_sessions"] >= .8 * row["ok"])


def add_pool_service(trial):
    # Keep the original API available while the candidate warms up.
    # Include both in the same per-run cleanup timer from the outset.
    override = trial.directory / "pool.json"
    service = {
        "image": "notice-s1-evaluator-api:local",
        "ports": [f"127.0.0.1:{POOL_PORT}:8000"],
        "environment": {"PGHOST": "db", "PGDATABASE": "notices", "PGUSER": "notices",
                        "PGPASSWORD": "${NOTICES_DB_PASSWORD:?Missing trial password}",
                        "NOTICES_LIST_CACHE_SECONDS": "0", "NOTICES_DB_POOL_SIZE": "4"},
        "healthcheck": {"test": ["CMD", "python", "-c",
                                 "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=2).close()"],
                        "interval": "2s", "timeout": "3s", "retries": 8},
    }
    override.write_text(json.dumps({"services": {"pooled": service}}), encoding="ascii")
    trial.base.extend(["-f", str(override)])


def public_read(base, path):
    # Include the outer Vercel round trip as well as the relay's 6.5 s budget.
    with urlopen(base + path, timeout=12) as response:
        return response.status, response.headers, json.load(response)


class VisitorRoute:
    errors = (OSError, RuntimeError, ValueError, HTTPException)

    def __init__(self, root, run_id, token, control, stack):
        self.root, self.run_id, self.token = root, run_id, token
        self.control, self.stack = control, stack
        self.port = PORT
        self.tunnel = None
        self.renewals = 0

    def read(self, path):
        port = self.port
        code, data, _ = request_upstream(port, path)
        return code, data, "s2-4" if port == POOL_PORT else "s2-0"

    def detach(self):
        for _ in range(2):
            try:
                self.control("growth-off")
                break
            except (OSError, RuntimeError, ValueError):
                sleep(1)

    def _connect(self, renewal):
        # Keep the old tunnel until the controller verifies the replacement.
        with ExitStack() as pending:
            host = pending.enter_context(trial_tunnel(self.root / "localhost-run.known_hosts",
                self.token, self.run_id, PORT, reader=self.read))
            fields = dict(host=host, notice_id=self.items[0]["id"], count=len(self.items))
            if renewal:
                fields["pool_size"] = self.size
            for attempt in range(4):
                try:
                    self.control("growth-reconnect" if renewal else "growth-on", **fields)
                    break
                except self.errors:
                    if attempt == 3:
                        raise
                    sleep(2)
            old, self.tunnel = self.tunnel, pending.pop_all()
            if old:
                old.close()

    def close(self):
        try:
            self.detach()
        finally:
            if self.tunnel:
                self.tunnel.close()

    def ensure(self, *, both=False, switch=False):
        # Ordinary service reads keep visitors online, but cannot prove a switch.
        checks = [(f"/notices/{self.items[0]['id']}", self.items[0])]
        if both:
            checks.insert(0, ("/notices?page=1&page_size=20", self.items[:20]))
        for attempt in range(4):
            if attempt == 2:
                if self.renewals >= 2:
                    raise RuntimeError("S2 relay renewal limit reached.")
                self.renewals += 1
                self._connect(True)
            try:
                for path, expected in checks:
                    code, h, data = public_read(PUBLIC, path)
                    if (code != 200 or h.get("X-Notice-S2") != self.run_id or h.get("X-Notice-S2-Route")
                            or h.get("X-Notice-Pool") != str(self.size) or not isinstance(data, dict)
                            or data.get("items", data) != expected):
                        raise RuntimeError("Public growth path mismatch.")
                if switch:
                    self.control("growth-switched", notice_id=self.items[0]["id"], retry=attempt > 0)
                return
            except self.errors as error:
                print(f"S2 public read pool={self.size} attempt={attempt + 1}: {type(error).__name__}", flush=True)
                if attempt == 3:
                    raise
                sleep(1)

    def activate(self, size, items):
        self.size, self.items = size, items
        if size == 0:
            self.stack.callback(self.close)
            try:
                self._connect(False)
            except self.errors:
                self.detach()
                self._connect(False)
        else:
            self.port = POOL_PORT
        self.ensure(both=True, switch=bool(size))


def measure_pair(trial, control, result, evidence, visitor):
    festival = published_notices()
    add_pool_service(trial)
    settings = trial.directory / "compose.env"
    with settings.open("a", encoding="ascii") as fp:
        fp.write("NOTICES_DB_POOL_SIZE=0\n")
    trial.prepare(published=festival)
    reports = []
    previous = None
    for size, profile, offset in [(0, BASE_PROFILE, 0), (4, PROFILE, len(BASE_PROFILE))]:
        port = POOL_PORT if size else PORT
        if size:
            row = next(r for r in result["stages"] if r["target"] == 20)
            triggered = pool_policy(row)
            result["policy_triggered"] = triggered
            control("growth-policy", observation=row, triggered=triggered)
            if not triggered:
                return "partial"
            run(trial.base + ["up", "-d", "--no-build", "--no-deps", "--wait",
                              "--wait-timeout", "20", "pooled"], timeout=32)
            trial.api = trial.service_id("pooled")
        if trial.service_id("db") != trial.container:
            raise RuntimeError("Trial database changed.")
        code, _, page = request(f"http://127.0.0.1:{port}", "/notices?page=1&page_size=100")
        if (code != 200 or page["has_next"] or page["items"] != festival
                or (previous is not None and previous != page)):
            raise RuntimeError("Trial dataset changed.")
        previous = page
        indexes = {name: i for i, (name, _) in enumerate(profile)}
        if get(port, "/version", read_version=True).get("db_pool_size") != size:
            raise RuntimeError("Unexpected pool size.")

        visitor.activate(size, festival)

        def snapshotter(_connection):
            code = SNAPSHOT.replace("project=infra-notices", f"project={trial.project}")
            if size:
                code = code.replace("    if service in ('api', 'db'):", "    if service == 'api': continue\n    if service == 'pooled': service = 'api'\n    if service in ('api', 'db'):")
            return json.loads(run([sys.executable, "-B", "-c", code], timeout=13))

        def logs(_connection, _paths):
            result = {}
            raw = run(["sudo", "-n", "docker", "logs", trial.api], timeout=13)
            for line in raw.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("path") == "/notices" and row.get("request_id"):
                    result[row["request_id"]] = row
            return result

        def pg(_connection):
            query = ("SELECT sessions,xact_commit,COALESCE(stats_reset::text,'') "
                     "FROM pg_stat_database WHERE datname=current_database()")
            raw = run(trial.base + ["exec", "-T", "db", "psql", "-XAt", "-U", "notices", "-d",
                                    "notices", "-v", "ON_ERROR_STOP=1", "-c", query], timeout=10)
            sessions, commits, reset = raw.split("|")
            return {"sessions": int(sessions), "commits": int(commits), "stats_reset": reset or None}

        def progress(event, row):
            if event == "stage_start":
                index = offset + indexes[row["name"]]
                if index != offset:
                    visitor.ensure()
                fields = {"profile": "festival-pair"} if index == 0 else {}
                control("growth-stage", index=index, **fields)

        report = collect(None, port, False, DURATION, profile=profile, workers=WORKERS, db_snapshot=pg,
                         progress=progress, snapshotter=snapshotter, log_reader=logs, visitor_period=5)
        report["scenario"] = "S2_public_isolated"
        report["measurement_path"] = "Solid Cloud isolated VM loopback"
        for stage in report["stages"]:
            summary = stage["summary"]
            if stage["samples"]:
                summarize(stage)
            else:
                summary["db_sessions_delta"] = None
            visits = Counter(row["visitor"] for row in stage["samples"])
            summary.update(virtual_visitors=len(visits), three_requests=sum(n == 3 for n in visits.values()))
            count = Counter("success" if succeeded(row) else "failed" for row in stage["samples"])
            result["stages"].append({
                "index": offset + indexes[stage["name"]], "target": stage["target_rps"], "sent": len(stage["samples"]),
                "ok": count["success"], "matched": summary["matched_success"], "stop": stage["stop_reason"],
                "actual": summary["actual_rps"], "pc_p95": summary.get("client_ms", {}).get("p95"),
                "vm_p95": summary.get("vm_ms", {}).get("p95"), "db_sessions": summary["db_sessions_delta"],
                "visitors": len(visits), "pool_size": size, "notice_count": len(festival),
                "cpu_peak": summary["vm_cpu_pct_peak"], "mem_min": summary["vm_mem_available_mib_min"],
            })
        if any(report[key].get("db_pool_size") != size for key in ("version_before", "version_after")):
            raise RuntimeError("Pool setting changed during measurement.")
        report["conditions"].update(visitor_period_s=5, notice_count=len(festival), pool_size=size)
        reports.append(report)
        (trial.directory / "measurement.json").write_text(json.dumps({"runs": reports}, indent=2) + "\n", encoding="utf-8")
        evidence.extend(public_evidence(report, indexes, offset))
        if (len(report["stages"]) != len(profile) or any(row["stop_reason"] for row in report["stages"])
                or not succeeded(report["final_list"]) or not all(map(succeeded, report["final_health"].values()))):
            return "partial"
        visitor.ensure(both=True)
    return "complete"


def run_trial(root, run_id):
    token = (root / "token").read_text(encoding="ascii").strip()

    def control(op, **fields):
        return call(token, "/api/s1-control", "POST", {"op": op, "id": run_id, **fields})

    trial = None
    evidence = []
    result = {"phase": "failed", "stages": []}
    try:
        trial = Trial(root, run_id, growth=True)
        with ExitStack() as stack:
            visitor = VisitorRoute(root, run_id, token, control, stack)
            result["phase"] = measure_pair(trial, control, result, evidence, visitor)
    except (OSError, ValueError, RuntimeError, HTTPException, subprocess.SubprocessError) as error:
        trace = error.__traceback__
        while trace.tb_next:
            trace = trace.tb_next
        print(f"Isolated growth trial issue: {type(error).__name__} in {trace.tb_frame.f_code.co_name}:{trace.tb_lineno}", flush=True)
    finally:
        try:
            result["cleaned"] = trial.clean() if trial else True
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            result["cleaned"] = False
        if trial:
            (trial.directory / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        published = False
        if evidence:
            try:
                control("growth-finish", result={**result, "evidence": evidence})
                published = True
            except (OSError, RuntimeError, ValueError):
                print("Could not confirm delivery of S2 evidence; sending summary.", flush=True)
        if not published:
            control("growth-finish", result=result)


if __name__ == "__main__":
    os.umask(0o077)
    run_trial(Path(sys.argv[1]).resolve(), sys.argv[2])
