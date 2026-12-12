"""Measure bounded S2 lookup traffic on an isolated Compose service."""
from collections import Counter
import json
from deploy_notice_vm import request
import os
from pathlib import Path
import subprocess
import sys

from measure_notice_baseline import get, succeeded
from measure_notice_growth import DURATION, PROFILE as BASE_PROFILE, WORKERS, summarize
from measure_notice_load import SNAPSHOT, collect
from notice_s1_approval_trial import ORIGIN, PORT, Trial, run
from notice_s1_worker import call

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


def measure_pair(trial, control, result, evidence):
    festival = json.loads(Path(__file__).with_name("festival-notices.json").read_text(encoding="utf-8"))
    settings = trial.directory / "compose.env"
    with settings.open("a", encoding="ascii") as fp:
        fp.write("NOTICES_DB_POOL_SIZE=0\n")
    trial.prepare(festival=festival)
    reports = []
    previous = None
    for size, profile, offset in [(0, BASE_PROFILE, 0), (4, PROFILE, len(BASE_PROFILE))]:
        if size:
            run(["sudo", "-n", "env", "NOTICES_DB_POOL_SIZE=4", *trial.base[2:],
                 "up", "-d", "--no-build", "--no-deps", "--wait", "--wait-timeout", "35", "api"], timeout=50)
            trial.api = trial.service_id("api")
        if trial.service_id("db") != trial.container:
            raise RuntimeError("Trial database changed.")
        code, _, page = request(ORIGIN, "/notices?page=1&page_size=20")
        if (code != 200 or page["has_next"] or len(page["items"]) != 6
                or (previous is not None and previous != page)):
            raise RuntimeError("Trial dataset changed.")
        previous = page
        indexes = {name: i for i, (name, _) in enumerate(profile)}
        if get(PORT, "/version", read_version=True).get("db_pool_size") != size:
            raise RuntimeError("Unexpected pool size.")

        def snapshotter(_connection):
            code = SNAPSHOT.replace("project=infra-notices", f"project={trial.project}")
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
                fields = {"profile": "festival-pair"} if index == 0 else {}
                control("growth-stage", index=index, **fields)

        report = collect(None, PORT, False, DURATION, profile=profile, workers=WORKERS, db_snapshot=pg,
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
        report["conditions"].update(visitor_period_s=5, notice_count=6, pool_size=size)
        reports.append(report)
        (trial.directory / "measurement.json").write_text(json.dumps({"runs": reports}, indent=2) + "\n", encoding="utf-8")
        evidence.extend(public_evidence(report, indexes, offset))
        if (len(report["stages"]) != len(profile) or any(row["stop_reason"] for row in report["stages"])
                or not succeeded(report["final_list"]) or not all(map(succeeded, report["final_health"].values()))):
            return "partial"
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
        result["phase"] = measure_pair(trial, control, result, evidence)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Isolated growth trial issue: {type(error).__name__}", flush=True)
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
