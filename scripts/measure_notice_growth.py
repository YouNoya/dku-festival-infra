"""Run the bounded 10x Notice API growth comparison through the same SSH path."""
import argparse
from datetime import datetime, timezone
import json
import subprocess

from deploy_notice_vm import APP_DIR, COMPOSE, ROOT, run_remote, ssh_args
from measure_notice_baseline import close_tunnel, get, open_tunnel, succeeded
from measure_notice_load import collect


PROFILE = (("steady", 2), ("step_5", 5), ("step_10", 10), ("growth_20", 20), ("return_to_low", 2))
PORT = 18090
WORKERS = 8
DURATION = 15


def postgres_counters(connection):
    statement = ("SELECT sessions, xact_commit, COALESCE(stats_reset::text, '') "
                 "FROM pg_stat_database WHERE datname=current_database()")
    try:
        line = run_remote(
            connection, f'{APP_DIR} && {COMPOSE} exec -T db psql -XAt -U notices -d notices '
                        f'-v ON_ERROR_STOP=1 -c "{statement}"', timeout=10, capture=True,
        ).strip()
        sessions, transactions, reset = line.split("|")
        return {"sessions": int(sessions), "commits": int(transactions), "stats_reset": reset or None}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        return {"error": type(error).__name__}


def verify_variant(port, variant):
    observation = get(port, "/version", read_version=True)
    pool_size = observation.get("db_pool_size")
    if (not succeeded(observation)
            or (variant == "before" and pool_size not in (None, 0))
            or (variant == "after" and pool_size != 4)):
        raise RuntimeError(f"The deployed API does not match the requested {variant} configuration.")


def summarize(stage):
    before, after = stage["db_before"], stage["db_after"]
    count = stage["summary"]["status_counts"].get("200", 0)
    sessions = None
    if ("error" not in before and "error" not in after
            and before["stats_reset"] == after["stats_reset"]
            and after["sessions"] >= before["sessions"]):
        sessions = after["sessions"] - before["sessions"]
    sizes = sorted({row["response_bytes"] for row in stage["samples"]
                    if row["status"] == 200 and row.get("error") is None and "response_bytes" in row})
    stage["summary"].update(
        db_sessions_delta=sessions,
        db_sessions_per_100_http_200=round(100 * sessions / count, 2) if sessions is not None and count else None,
        successful_response_sizes_bytes=sizes,
    )


DEMO_STAGE = {
    "steady": "평소 조회",
    "step_5": "부하 증가 1단계",
    "step_10": "부하 증가 2단계",
    "growth_20": "요청량 10배",
    "return_to_low": "평소 요청량으로 복귀",
}
DEMO_VARIANT = {"before": "개선 전 · 연결 재사용 없음", "after": "개선 후 · DB 연결 풀 적용"}
DEMO_STOP = {
    "health_before": "시작 전 상태 확인 실패",
    "health_after": "구간 종료 후 상태 확인 실패",
    "repeated_ready_failure": "준비 상태 연속 실패",
    "timeout_or_5xx_limit": "타임아웃·서버 오류 한도 도달",
}


def demo_progress(event, row):
    if event == "preflight":
        version = row["version_before"]["version"]
        print(f"사전 확인 통과 · 앱 v{version} · 서비스 및 DB 연결 정상", flush=True)
    elif event == "stage_start":
        name = DEMO_STAGE[row["name"]]
        print(f"\n[시작 · {name}] 초당 {row['target_rps']}건으로 {row['duration']}초간 조회 요청을 보냅니다.",
              flush=True)
    elif event == "stage_end":
        print(f"  요청 {len(row['samples'])}건 관측 · 응답시간과 DB 지표는 측정 후 집계합니다.", flush=True)
        if row["stop_reason"]:
            print(f"  중단 사유 · {DEMO_STOP.get(row['stop_reason'], '중단 조건 충족')}", flush=True)


def measured(value, unit, places=0):
    return f"{value:.{places}f}{unit}" if value is not None else "미측정"


def format_demo_stage(stage):
    summary = stage["summary"]
    name = DEMO_STAGE[stage["name"]]
    total = summary.get("total", 0)
    success = summary.get("http_200_complete", 0)
    if total:
        success_pct = measured(success / total * 100, "%", 1)
        outcomes = f"  조회 성공 {success}/{total}건 ({success_pct}) · 실패 {total - success}건"
    else:
        outcomes = "  조회 표본 없음"
    rate = summary["actual_rps"]
    actual = f"초당 {rate:.2f}건" if rate is not None else "미측정"
    server = measured(summary.get("vm_ms", {}).get("p95"), "ms", 2)
    client = measured(summary.get("client_ms", {}).get("p95"), "ms", 2)
    sessions = measured(summary["db_sessions_delta"], "건")
    lines = [
        f"[{name}] 목표 초당 {stage['target_rps']}건 · 실제 {actual}",
        outcomes,
        f"  응답시간 p95 · 서버 {server} / 촬영 PC {client} · 새 DB 연결 {sessions}",
    ]
    unsent = stage["missed_schedule"] + stage["skipped_capacity"]
    if unsent:
        lines.append(f"  예정 요청 중 미발송 {unsent}건")
    if stage["stop_reason"]:
        lines.append(f"  중단 사유 · {DEMO_STOP.get(stage['stop_reason'], '중단 조건 충족')}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("before", "after"), help="label for the measured API configuration")
    parser.add_argument("--runs", default=2, type=int, choices=(1, 2))
    parser.add_argument("--port", default=PORT, type=int)
    parser.add_argument("--demo", action="store_true", help="촬영용 한글 진행 상황과 측정 요약")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    connection = ssh_args()
    tunnel = open_tunnel(connection, args.port)
    try:
        verify_variant(args.port, args.variant)
        for index in range(1, args.runs + 1):
            if args.demo:
                print(f"=== S2 · 공지 조회량 10배 증가 | {DEMO_VARIANT[args.variant]} | {index}/{args.runs} ===",
                      flush=True)
            else:
                print(f"=== {args.variant} {index}/{args.runs} ===", flush=True)
            report = collect(connection, args.port, False, DURATION, profile=PROFILE, workers=WORKERS,
                             db_snapshot=postgres_counters, progress=demo_progress if args.demo else None)
            report.update(scenario="S2", variant=args.variant, repeat_index=index)
            for stage in report["stages"]:
                summarize(stage)
            run_id = datetime.fromisoformat(report["started_at_utc"]).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destination = ROOT / "evidence" / "notice-service-vm" / "s2-growth" / args.variant / run_id / "measurement.json"
            destination.parent.mkdir(parents=True, exist_ok=False)
            destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            if args.demo:
                print("\n=== 구간별 실측 결과 ===", flush=True)
                for stage in report["stages"]:
                    print(format_demo_stage(stage), flush=True)
                print(f"측정 원본 저장 · {destination.relative_to(ROOT).as_posix()}", flush=True)
            else:
                for stage in report["stages"]:
                    print(json.dumps({"stage": stage["name"], **stage["summary"]}), flush=True)
                print(destination.relative_to(ROOT), flush=True)
            if any(stage["stop_reason"] for stage in report["stages"]):
                message = "중단 조건이 발생해 남은 회차를 실행하지 않습니다." if args.demo else (
                    "Stop condition observed; remaining repetitions skipped.")
                print(message, flush=True)
                break
    finally:
        close_tunnel(tunnel)


if __name__ == "__main__":
    main()

