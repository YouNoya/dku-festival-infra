"""Measure bounded S2 lookup traffic on an isolated Compose service."""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

from measure_notice_baseline import get, succeeded
from measure_notice_growth import DURATION, PROFILE as BASE_PROFILE, WORKERS, summarize, verify_variant
from measure_notice_load import SNAPSHOT, collect
from notice_s1_approval_trial import PORT, Trial, run
from notice_s1_worker import call

PROFILE = (*BASE_PROFILE[:-1], ("growth_40", 40), BASE_PROFILE[-1])
INDEX = {name: i for i, (name, _) in enumerate(PROFILE)}


def public_evidence(report):
    """Keep request metadata and corresponding logs out of the rest of the raw report."""
    stages = []
    for stage in report["stages"]:
        samples = []
        for row in stage["samples"]:
            error = row["error"]
            sample = {key: row[key] for key in ("started_at_utc", "status", "request_id", "client_ms")}
            sample["error"] = "request_error" if error not in (None, "timeout") else error
            log = row["vm_log"]
            sample["vm_log"] = {key: log[key] for key in
                                ("request_id", "timestamp", "path", "status_code", "duration_ms")} if log else None
            samples.append(sample)
        stages.append({"index": INDEX[stage["name"]], "started_at_utc": stage.get("started_at_utc"),
                       "window_s": stage["window_s"], "samples": samples})
    return stages


def run_trial(root, run_id):
    token = (root / "token").read_text(encoding="ascii").strip()

    def control(op, **fields):
        return call(token, "/api/s1-control", "POST", {"op": op, "id": run_id, **fields})

    trial = None
    evidence = []
    result = {"phase": "failed", "stages": []}
    try:
        trial = Trial(root, run_id, growth=True)
        trial.prepare()
        verify_variant(PORT, "after")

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
                index = INDEX[row["name"]]
                fields = {"profile": "extended-40"} if index == 0 else {}
                control("growth-stage", index=index, **fields)

        report = collect(None, PORT, False, DURATION, profile=PROFILE, workers=WORKERS, db_snapshot=pg,
                         progress=progress, snapshotter=snapshotter, log_reader=logs)
        report["scenario"] = "S2_public_isolated"
        report["measurement_path"] = "Solid Cloud isolated VM loopback"
        for stage in report["stages"]:
            summary = stage["summary"]
            if stage["samples"]:
                summarize(stage)
            else:
                summary["db_sessions_delta"] = None
            count = Counter("success" if succeeded(row) else "failed" for row in stage["samples"])
            result["stages"].append({
                "index": INDEX[stage["name"]], "target": stage["target_rps"], "sent": len(stage["samples"]),
                "ok": count["success"], "matched": summary["matched_success"], "stop": stage["stop_reason"],
                "actual": summary["actual_rps"], "pc_p95": summary.get("client_ms", {}).get("p95"),
                "vm_p95": summary.get("vm_ms", {}).get("p95"), "db_sessions": summary["db_sessions_delta"],
                "cpu_peak": summary["vm_cpu_pct_peak"], "mem_min": summary["vm_mem_available_mib_min"],
            })
        (trial.directory / "measurement.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        evidence = public_evidence(report)
        result["phase"] = "complete" if (
            len(report["stages"]) == len(PROFILE) and all(not row["stop_reason"] for row in report["stages"])
            and succeeded(report["final_list"]) and all(map(succeeded, report["final_health"].values()))
        ) else "partial"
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
