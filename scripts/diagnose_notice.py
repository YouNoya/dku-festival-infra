"""Explain a historical Notice API diagnosis from a saved measurement JSON file."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from math import ceil
from pathlib import Path


ROUTES = {"live": "/health/live", "ready": "/health/ready", "list": "/notices"}
RECENT = timedelta(seconds=5)
DB_STATE_MAX_AGE = timedelta(seconds=30)
CONSECUTIVE = 3
DB_EVENTS = {
    "db_stop_requested": "stopping",
    "db_stopped": "exited",
    "stop_unexpected": "unknown",
    "db_start_requested": "start_requested",
    "db_start_returned": "start_returned",
}
MESSAGES = {
    "healthy": "최근 live, ready, 목록 요청이 모두 HTTP 200입니다.",
    "latency_increase": "요청률이 높은 측정 구간에서 PC 응답시간 p95가 증가했습니다.",
    "db_dependency_suspected": "API는 응답하며 DB 의존 요청에서 503이 반복됐습니다. DB 상태를 조사하세요.",
    "db_stopped": "DB 종료 이벤트와 DB 의존 요청의 연속 503이 확인됐습니다.",
    "recovery_in_progress": "DB 시작 요청이 기록됐습니다. ready와 목록의 연속 성공을 확인하는 중입니다.",
    "recovered": "DB 시작 이후 ready와 목록이 각각 연속 세 번 HTTP 200을 반환했습니다.",
    "http_issue": "최근 HTTP 응답 또는 연결에서 오류가 관측됐습니다.",
    "insufficient_evidence": "최근 판단에 필요한 HTTP 관측값이 부족합니다.",
}


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("시각에는 Z 또는 +09:00처럼 시간대가 필요합니다.")
    return parsed.astimezone(timezone.utc)


def utc(value):
    return value.isoformat(timespec="milliseconds") if value is not None else None


def probe(name, row, clock, index):
    log = row.get("vm_log") or {}
    status = row.get("status")
    request_id = row.get("request_id")
    if (not request_id or log.get("request_id") != request_id or log.get("status_code") != status
            or log.get("method") != "GET" or log.get("path") != ROUTES[name]
            or log.get("timestamp") is None or log.get("duration_ms") is None):
        log = None

    if clock == "vm":
        observed = (
            instant(log["timestamp"]) + timedelta(milliseconds=log["duration_ms"]) if log else None
        )
    elif row.get("finished_at_utc"):
        observed = instant(row["finished_at_utc"])
    elif row.get("started_at_utc") and row.get("client_ms") is not None:
        observed = instant(row["started_at_utc"]) + timedelta(milliseconds=row["client_ms"])
    else:
        observed = None

    evidence = {"observed_at": utc(observed), "status": status, "error": row.get("error"),
                "request_id": request_id}
    log_fields = ("timestamp", "request_id", "method", "path", "status_code", "duration_ms")
    evidence["vm_log"] = {key: log[key] for key in log_fields if key in log} if log else None
    return observed, index, evidence


def add(probes, name, row, clock):
    if row is not None:
        lane = probes[name]
        lane.append(probe(name, row, clock, len(lane)))


def add_health(probes, health):
    for name in ("live", "ready"):
        add(probes, name, health.get(name), "pc")


def normalize(report):
    probes = {name: [] for name in ROUTES}
    db = []
    windows = []
    if isinstance(report.get("probes"), dict):
        for name in ROUTES:
            for row in report["probes"].get(name, []):
                add(probes, name, row, "vm")
        for event, value in report.get("vm_events", {}).items():
            if event in DB_EVENTS:
                db.append((instant(value), DB_EVENTS[event], event))
        return "vm", probes, db, windows

    if "rounds" not in report and "stages" not in report:
        raise ValueError("지원하는 측정 기록에는 probes, rounds, stages 중 하나가 필요합니다.")

    add_health(probes, report.get("initial_health", {}))
    for batch in report.get("stages", report.get("rounds", [])):
        add_health(probes, batch.get("health_before", {}))
        samples = batch.get("samples", [])
        for row in samples:
            add(probes, "list", row, "pc")
        for resource in batch.get("resources", []):
            add(probes, "ready", resource.get("ready"), "pc")
        after = batch.get("health_after", {})
        add_health(probes, after)

        # The load recorder finishes resource collection before health_after.
        if not all(name in after for name in ("live", "ready")):
            continue
        completed = [probe(name, after[name], "pc", 0)[0] for name in ("live", "ready")]
        if any(value is None for value in completed):
            continue
        boundary = max(completed)
        for resource in reversed(batch.get("resources", [])):
            state = resource.get("services", {}).get("db", {}).get("state")
            if state:
                db.append((boundary, state, "db_resource_sample"))
                break
        seconds = batch.get("window_s", 0)
        if seconds > 0 and samples and all(row.get("status") == 200 and not row.get("error")
                                           and row.get("client_ms") is not None for row in samples):
            times = sorted(row["client_ms"] for row in samples)
            windows.append((boundary, {"rps": round(len(samples) / seconds, 3), "total": len(samples),
                                      "p95_ms": times[ceil(len(times) * 0.95) - 1]}))

    add_health(probes, report.get("final_health", {}))
    add(probes, "list", report.get("final_list"), "pc")
    return "pc", probes, db, windows


def consecutive(rows, code, since=None):
    tail = rows[-CONSECUTIVE:]
    return (
        len(tail) == CONSECUTIVE
        and tail[-1][1] - tail[0][1] == CONSECUTIVE - 1
        and all(row["status"] == code and not row["error"] and (since is None or when >= since)
                for when, _, row in tail)
    )


def diagnose(report, cutoff=None):
    clock, probes, states, windows = normalize(report)
    return diagnose_observations(clock, probes, states, windows, cutoff=cutoff)


def recent_observations(probes, cutoff, window=RECENT):
    return {
        name: sorted(row for row in series if row[0] is not None and cutoff - window <= row[0] <= cutoff)
        for name, series in probes.items()
    }


def live_failure_evidence(probes, cutoff, anchor, freshness):
    # Each route completes requests on its own schedule. Limit its streak span
    # separately, then require fresh latest observations at both decision points.
    candidates = recent_observations(probes, anchor, RECENT + freshness)
    fresh_at_cutoff = recent_observations(probes, cutoff, freshness)
    lanes, problems = {}, {}
    for name, expected in (("live", 200), ("ready", 503), ("list", 503)):
        series = candidates[name]
        latest = series[-1] if series else None
        current = fresh_at_cutoff[name]
        if name == "live":
            retained = series[-1:]
        else:
            retained = [row for row in series if row[0] >= latest[0] - RECENT][-CONSECUTIVE:] if latest else []
        lanes[name] = [row for _, _, row in retained]
        if not latest or anchor - latest[0] > freshness or not current:
            problems[name] = "latest_probe_missing_or_stale"
        elif current[-1][2]["status"] != expected or current[-1][2]["error"]:
            problems[name] = "latest_probe_unexpected"
        elif name == "live" and (latest[2]["status"] != expected or latest[2]["error"]):
            problems[name] = "live_not_responding_at_ssh_anchor"
        elif name != "live" and not consecutive(retained, expected):
            problems[name] = "no_three_consecutive_503_within_lane_span"
    return {
        "checked_at": utc(anchor), "latest_max_age_s": freshness.total_seconds(),
        "streak_max_span_s": RECENT.total_seconds(), "probes": lanes, "blocked_routes": problems,
    }


def diagnose_observations(clock, probes, states=(), windows=(), *, cutoff=None, recovery_since=None,
                          failure_as_of=None, failure_freshness=None):
    unplaced = {}
    if cutoff is None:
        # The source lane is chronological. An unplaced final probe cannot be
        # silently replaced by an older response when diagnosing the record end.
        unplaced = {name: items[-1][2] for name, items in probes.items() if items and items[-1][0] is None}
        times = [when for series in probes.values() for when, _, _ in series if when is not None]
        cutoff = max(times + [when for when, _, _ in states], default=None)
        if cutoff is None:
            raise ValueError("판단 시각을 정할 수 있는 관측값이 없습니다. --at을 지정하세요.")

    recent = recent_observations(probes, cutoff)
    observed = {name: items[-1][2] if items and name not in unplaced else None for name, items in recent.items()}
    for name in unplaced:
        recent[name] = []
    latest = max((entry for entry in states if entry[0] <= cutoff), key=lambda entry: entry[0], default=None)
    state = {"state": "unknown", "observed_at": None, "event": None}
    if latest:
        when, value, event = latest
        state.update(state=value if cutoff - when <= DB_STATE_MAX_AGE else "unknown",
                     observed_at=utc(when), event=event)

    past_windows = [window for when, window in sorted(windows, key=lambda row: row[0]) if when <= cutoff]
    reference = past_windows[0] if past_windows else None
    for window in past_windows:
        window["p95_increased_at_higher_rate"] = (
            window["rps"] > reference["rps"] and window["p95_ms"] > reference["p95_ms"]
        )

    ok = {name: row is not None and row["status"] == 200 and not row["error"]
          for name, row in observed.items()}
    failure_routes = ("ready", "list")
    anchor = cutoff
    if failure_as_of is not None and timedelta(0) <= cutoff - failure_as_of <= RECENT:
        anchor = failure_as_of
    failures = recent if anchor == cutoff else recent_observations(probes, anchor)
    lane_evidence = None
    if failure_freshness is not None:
        lane_evidence = live_failure_evidence(probes, cutoff, anchor, failure_freshness)
        backed_by_failure = not lane_evidence["blocked_routes"] and not unplaced
    else:
        backed_by_failure = all(observed[name] is not None and observed[name]["status"] == 503
                                and not observed[name]["error"] and consecutive(failures[name], 503)
                                for name in failure_routes)
    proposal = None
    start_observed = state["state"] in {"start_requested", "start_returned"}
    if start_observed:
        recovery_since = max((when for when, _, event in states
                              if when <= cutoff and event == "db_start_requested"), default=latest[0])
    recovered = recovery_since is not None and ok["live"] and all(
        consecutive(recent[name], 200, recovery_since) for name in ("ready", "list")
    )
    if recovered:
        diagnosis = "recovered"
    elif start_observed:
        diagnosis = "recovery_in_progress"
    elif ok["live"] and backed_by_failure:
        diagnosis = "db_dependency_suspected"
        if state["state"] == "exited":
            when, _, source = latest
            recent_failures = [recent[name][-1][0] for name in failure_routes]
            recorded_stop = source == "db_stopped" and all(failure >= when for failure in recent_failures)
            live_inspection = source == "db_inspected" and cutoff - when <= RECENT and all(
                abs(failure - when) <= RECENT for failure in recent_failures
            )
            if recorded_stop or live_inspection:
                diagnosis = "db_stopped"
                proposal = {"action": "start_postgresql", "requires_operator_approval": True}
    elif all(ok.values()):
        diagnosis = "latency_increase" if past_windows and past_windows[-1]["p95_increased_at_higher_rate"] else "healthy"
    elif any(observed[name] is not None and not passed for name, passed in ok.items()):
        diagnosis = "http_issue"
    else:
        diagnosis = "insufficient_evidence"

    decision = {"as_of_utc": utc(cutoff), "clock": clock, "diagnosis": diagnosis, "message": MESSAGES[diagnosis],
                "proposal": proposal, "observed": observed, "db": state, "load_windows": past_windows,
                "recent_probes": {name: [row for _, _, row in items[-CONSECUTIVE:]] for name, items in recent.items()},
                "unplaced_latest_probes": unplaced}
    if lane_evidence is not None:
        decision["failure_evidence"] = lane_evidence
    elif proposal and failures is not recent:
        decision["failure_evidence"] = {
            "checked_at": utc(failure_as_of),
            "probes": {name: [row for _, _, row in failures[name][-CONSECUTIVE:]] for name in failure_routes},
        }
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="path to a measurement.json file")
    parser.add_argument("--at", help="ISO 8601 timestamp with a timezone; defaults to the last observation")
    args = parser.parse_args()
    try:
        data = json.loads(args.evidence.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("측정 파일의 최상위 값은 JSON 객체여야 합니다.")
        result = diagnose(data, instant(args.at) if args.at else None)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(2, f"측정 기록을 읽을 수 없습니다. {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

