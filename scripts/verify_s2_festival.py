"""Recompute the festival S2 submitted evidence. No network access required."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from math import ceil
from pathlib import Path

KST = timezone(timedelta(hours=9))
TARGETS = [2, 5, 10, 20, 2, 2, 5, 10, 20, 40, 2]


def check(valid, label):
    if not valid:
        raise ValueError(label)


def p95(data):
    return sorted(data)[ceil(len(data) * .95) - 1] if data else None


def comparison(a, b):
    """Mirror growth.js compareRows for the completed 20 RPS pair only."""
    valid = all(not r["stop"] and r["visitors"] == 100 and r["actual"] >= 19
                and r["sent"] > 0 and r["ok"] / r["sent"] >= .99
                and r["ok"] == r["matched"] and r["db_sessions"] is not None
                and r["vm_p95"] is not None for r in (a, b))
    if not valid:
        return dict(target_met=False, p95_drop_pct=None, session_drop_pct=None)
    before = a["db_sessions"] / a["ok"]
    after = b["db_sessions"] / b["ok"]
    return dict(target_met=b["vm_p95"] < a["vm_p95"] and after < before,
                p95_drop_pct=round(100 * (1 - b["vm_p95"] / a["vm_p95"]), 2) if a["vm_p95"] else None,
                session_drop_pct=round(100 * (1 - after / before), 2) if before else None)


def verify(directory):
    def read(name):
        return json.loads((directory / name).read_text(encoding="utf-8"))

    api = read("public-result.json")
    proof = read("evidence.json")
    runs = read("measurement.json")["runs"]
    check(api["phase"] == proof["phase"] == "complete" and api["cleaned"], "incomplete")
    check(api["id"] == proof["run_id"] and api["targets"] == TARGETS, "run or profile")
    check(len(runs) == 2 and len(api["stages"]) == len(proof["stages"]) == 11, "missing stage")
    rows, ids, sizes = [], set(), set()
    for size, run, profile in zip([0,4], runs, [TARGETS[:5], TARGETS[5:]], strict=True):
        check(1 <= api.get("notice_count", 6) <= 100 and run["conditions"]["notice_count"] == api.get("notice_count", 6) and run["conditions"]["visitor_period_s"] == 5, "fixture")
        for key in ("version_before", "version_after"):
            check(run[key]["db_pool_size"] == size and run[key]["version"] == runs[0]["version_before"]["version"], key)
        for response in [*run["final_health"].values(), run["final_list"]]:
            check(response["status"] == 200 and response["error"] is None, "final check")
        for stage, rate in zip(run["stages"], profile, strict=True):
            i = len(rows)
            public = api["stages"][i]
            evidence = proof["stages"][i]
            check(all(evidence[key] == value for key,value in public.items()), "public summary")
            check(public["pool_size"] == size and public["target"] == rate == stage["target_rps"], "wrong test")
            check(public["stop"] == stage["stop_reason"], "stop mismatch")
            visits, vm, client, slots = Counter(), [], [], set()
            for sample, published in zip(stage["samples"], evidence["samples"], strict=True):
                slot = sample["slot"]
                check(0 <= slot < 15*rate and slot not in slots and sample["visitor"] == 1+slot%(5*rate), "visitor")
                slots.add(slot)
                visits[sample["visitor"]] += 1
                for key in ("request_id","status","client_ms","visitor","response_bytes","slot"):
                    check(sample.get(key) == published[key], key)
                if sample["status"] == 200 and sample["error"] is None:
                    rid = sample["request_id"]
                    log = sample["vm_log"]
                    check(rid and rid not in ids and log and log["request_id"] == rid and log["status_code"] == 200
                          and log["path"] == "/notices" and published["vm_log"]["request_id"] == rid
                          and published["vm_log"]["duration_ms"] == log["duration_ms"], "log mismatch")
                    ids.add(rid)
                    sizes.add(sample["response_bytes"])
                    vm.append(log["duration_ms"])
                    client.append(sample["client_ms"])
            before, after = stage["db_before"], stage["db_after"]
            check(before["stats_reset"] == after["stats_reset"], "db reset")
            check(len(slots)+stage["skipped_capacity"]+stage["missed_schedule"] == 15*rate,"missing slots")
            metrics = dict(visitors=len(visits), sent=len(slots), ok=len(vm), matched=len(vm),
                           actual=round(len(slots)/stage["window_s"],3), vm_p95=p95(vm), pc_p95=p95(client),
                           db_sessions=after["sessions"]-before["sessions"])
            check(all(public[k] == v for k,v in metrics.items()), "metrics")
            rows.append(dict(public, kst=datetime.fromisoformat(stage["started_at_utc"]).astimezone(KST).isoformat(),
                             full_visits=sum(n==3 for n in visits.values()), missed=15*rate-len(slots),
                             sessions_per_100=round(100*public["db_sessions"]/len(vm),3) if vm else None))
    a,b = rows[3], rows[8]
    check(len(sizes)==1,"payload differs")
    return dict(id=api["id"], version=runs[0]["version_before"]["version"], response_bytes=sizes.pop(),
                unique_matches=len(ids), sent=sum(row["sent"] for row in rows),
                **comparison(a,b),
                stages=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    print(json.dumps(verify(parser.parse_args().directory),indent=2))
