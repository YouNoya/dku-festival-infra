"""Recompute S2 cache counters from response metadata, SQL snapshots and request logs."""
import argparse
from collections import Counter
from datetime import datetime
import json
from math import ceil
from pathlib import Path
from uuid import UUID


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def p95(values):
    return sorted(values)[ceil(len(values)*0.95)-1]


def aggregate(rows, count, seconds):
    hits = Counter(r["cache"] for r in rows)
    ok = sum(r["valid"] and r["status"] == 200 and not r["error"] for r in rows)
    return dict(sent=len(rows), ok=ok, rps=round(len(rows)/seconds,3),
                hit=hits["HIT"], miss=hits["MISS"], bypass=hits["BYPASS"],
                hit_pct=round(hits["HIT"]*100/len(rows),2), sql=count,
                app_p95_ms=p95([r["log"]["duration_ms"] for r in rows]),
                client_p95_ms=p95([r["client_ms"] for r in rows]),
                body_bytes=sum(r["bytes"] for r in rows))


def verify(report):
    check(report["complete"] and report["cleaned"], "incomplete or cleanup pending")
    check((report["rate"], report["pool"], report["notices"], report["path"]) ==
          (20, 4, 6, "/notices?page=1&page_size=20"), "conditions")
    stages = report["stages"]
    duration = report["seconds"]
    smoke = duration == 3
    check(smoke or duration == 60,"duration")
    order = [0,2] if smoke else [0,2,2,0,0,2]
    check(report["order"] == order == [s["ttl"] for s in stages], "stages")
    seen = set()
    sizes = set()
    results = []
    for s in stages:
        rows=s["samples"]
        check(s["ready"]=="ready" and s["window_s"]>=duration, "window or readiness")
        check([r["slot"] for r in rows]==list(range(20*duration)), "sample schedule")
        start = datetime.fromisoformat(s["start"])
        for r in rows:
            delta = (datetime.fromisoformat(r["at"])-start).total_seconds() - r["slot"]/20
            check(abs(delta)<.25, "timing")
            log = r["log"]
            check(str(UUID(r["id"]))==r["id"]==log["request_id"] and r["id"] not in seen,"log matching")
            seen.add(r["id"])
            sizes.add(r["bytes"])
            check(r["status"]==log["status_code"]==200 and r["valid"] and not r["error"],"response")
            check(r["cache"] == log["list_cache"] and r["cache"] in
                  (("HIT","MISS") if s["ttl"] else ("BYPASS",)), "cache trace")
        count=s["sql_after"]-s["sql_before"]
        check(count==sum(r["cache"]!="HIT" for r in rows), "SQL count")
        results.append(dict(ttl=s["ttl"],**aggregate(rows,count,s["window_s"])))
    check(len(sizes)==1, "response size")
    combined = []
    for ttl in [0,2]:
        selected = [s for s in stages if s["ttl"]==ttl]
        combined.append(aggregate([r for s in selected for r in s["samples"]],
                                  sum(s["sql_after"]-s["sql_before"] for s in selected),
                                  sum(s["window_s"] for s in selected)))
    before,after=combined
    check(before["sent"]==after["sent"],"pair size")
    inv = report["invalidation"]
    check(inv["sequence"]==["MISS","HIT","POST 201","MISS","HIT"] and inv["cycle_ms"]<2000
          and inv["detail_matches"] and inv["other_pages_bypass"],"invalidation")
    return dict(location=report["location"],smoke=smoke, unique_ids=len(seen), bytes_per_response=sizes.pop(),
                stages=results,off=before,on=after,invalidation=inv,
                target_met=not smoke and all(s["rps"]>=19 and s["ok"]/s["sent"]>=.99 for s in results)
                and after["sql"]<before["sql"],
                **{key+"_reduction_pct":round((1-after[key]/before[key])*100,2)
                   for key in ("sql","app_p95_ms","client_p95_ms")})


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args=parser.parse_args()
    print(json.dumps(verify(json.loads((args.directory/"measurement.json").read_text(encoding="utf-8"))),
                     indent=2))
