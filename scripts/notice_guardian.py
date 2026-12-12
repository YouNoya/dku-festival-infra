"""Local-only guard for the fixed infra-notices Compose pair. No inbound listener."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
from http.client import HTTPConnection, HTTPSConnection
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
from threading import Thread
import time
from uuid import uuid4

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import notice_guardian_slack as gate
from diagnose_notice import CONSECUTIVE, RECENT, consecutive

HOST = "infra-notices-vm"
STATE = Path("/var/lib/notice-guardian")
CONFIG = Path("/etc/notice-guardian")
ARM = Path("/run/notice-guardian-drill.json")
LOCK = "/run/lock/infra-notices-db-start.lock"
ROUTES = {"live": "/health/live", "ready": "/health/ready", "list": "/notices?page=1&page_size=20"}
PROJECT = "infra-notices"
PORT = 18080
COOLDOWN = 3600
EXIT_WINDOW = 45
HEALTH_INTERVAL = 15
LIMIT = 2**20
WEBHOOK = re.compile(r"https://hooks\.slack\.com(/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)")
LABELS = {
    "slack_requested": "Slack 승인 요청", "slack_approved": "본인 승인 확인",
    "slack_rejected": "복구 거절", "slack_closed": "승인 실행 보류",
    "incident": "장애 감지", "review": "운영자 확인 필요", "dispatch": "DB 시작 요청",
    "started": "시작 명령 성공", "unknown": "시작 결과 미확인", "recovered": "서비스 회복 확인",
    "unverified": "회복 검증 실패", "monitor_error": "감시 오류", "monitor_ok": "감시 재개",
    "slack_test": "알림 연결 확인", "paused": "자동 시작 일시 정지", "enabled": "자동 시작 허용",
    "fallback": "시험 보조 타이머 시작", "fallback_done": "시험 보조 타이머 반환",
}


def stamp(t=None):
    return datetime.fromtimestamp(t if t is not None else time.time(), timezone.utc).isoformat(timespec="milliseconds")


def epoch(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def fetch(path):
    client = HTTPConnection("127.0.0.1", PORT, timeout=4)
    try:
        client.request("GET", path, headers={"Accept": "application/json"})
        r = client.getresponse()
        data = r.read(LIMIT + 1)
        rid = r.getheader("X-Request-ID") or ""
        row = {"status": r.status, "request_id": rid if re.fullmatch(r"[0-9a-f-]{36}", rid) else None,
               "error": None, "at": stamp()}
        return row, json.loads(data) if r.status == 200 and len(data) <= LIMIT else None
    except Exception as exc:
        return {"status": None, "error": type(exc).__name__, "at": stamp()}, None
    finally:
        client.close()


def probe():
    rows = {}
    # PostgreSQL pool waits 2 s. Sequential reads would miss the 5 s evidence window.
    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(fetch, ROUTES.values()))
    for name, (row, body) in zip(ROUTES, replies):
        if row["status"] == 200 and (not isinstance(body, dict) or
                (name == "list" and not isinstance(body.get("items"), list))):
            row["error"] = "invalid_response"
        rows[name] = row
    return rows


def customer_check():
    # No notice text or hashes leave this process.
    row, listing = fetch(ROUTES["list"])
    if row["status"] != 200 or not listing:
        return None
    for item in listing["items"]:
        if item["title"].startswith("Solid Cloud 배포 검증"):
            rid = int(item["id"])
            detail, match = fetch(f"/notices/{rid}")
            if detail["status"] == 200 and item == match:
                return rid, hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
    return None


def docker(*args):
    return subprocess.run(["/usr/bin/docker", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, check=True, timeout=6).stdout.strip()


# Select individual fields: never retrieve container environment or health log bodies.
FIELDS = '|'.join(['{{.Id}}', '{{.State.Status}}', '{{if .State.Health}}{{.State.Health.Status}}{{end}}',
                   '{{.State.ExitCode}}', '{{.State.OOMKilled}}', '{{.State.StartedAt}}',
                   '{{.State.FinishedAt}}', '{{index .Config.Labels "com.docker.compose.project"}}',
                   '{{index .Config.Labels "com.docker.compose.service"}}',
                   '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}',
                   '{{if .State.Error}}error{{end}}'])


def inspect():
    lines = docker("inspect", "--type", "container", "--format", FIELDS,
                   PROJECT+"-db-1", PROJECT+"-api-1").splitlines()
    db, api = [line.split("|") for line in lines]
    if (db[7:10] != [PROJECT, "db", PROJECT+"_notices_data"] or
            api[7:9] != [PROJECT, "api"] or not re.fullmatch("[0-9a-f]{64}", db[0])):
        raise ValueError("Unexpected service identity")
    return dict(id=db[0], state=db[1], health=db[2], code=int(db[3]), oom=db[4] != "false",
                started=db[5], finished=db[6], error=bool(db[10]), api_id=api[0],
                api=api[1:3] == ["running", "healthy"])


def replication(s):
    sql = ("SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off' "
           "AND count(*)=1 AND bool_and(state='streaming') FROM pg_stat_replication "
           "WHERE usename='festival_public_repl'")
    return docker("exec", s["id"], "psql", "-XAtq", "-U", "notices", "-d", "notices", "-c", sql) == "t"


def healthy(rows):
    return all(rows[k]["status"] == 200 and not rows[k]["error"] for k in ROUTES)


def streak(history, code, now):
    tail = history[-CONSECUTIVE:]
    if len(tail) != CONSECUTIVE:
        return False
    for key in ROUTES:
        series = [(epoch(row[key]["at"]), i, row[key]) for i, row in enumerate(tail)]
        if not consecutive(series, 200 if key == "live" else code):
            return False
        if not 0 <= now - series[-1][0] <= 3 or not 0 <= series[-1][0] - series[0][0] <= RECENT.total_seconds():
            return False
    return True


def same_pair(a, b):
    return a and a["id"] == b["id"] and a["api_id"] == b["api_id"]


def permit(s, history, good, now, *, maintenance, recent_start, drill=False, approval=None):
    if maintenance:
        return "maintenance"
    if recent_start:
        return "cooldown"
    if not streak(history, 503, now):
        return "not_db_pattern"
    if s["state"] != "exited" or s["oom"] or s["error"] or not s["api"]:
        return "unsafe_container"
    if not good or not same_pair(good, s) or good["started"] != s["started"]:
        return "no_trusted_baseline"
    end = epoch(s["finished"])
    if approval:
        if (drill != bool(approval.get("trial")) or (drill and not gate.isolated(sys.modules[__name__]))
                or approval["deadline"] <= now or approval["deadline"] > now + 90
                or gate.fingerprint(s) != approval["identity"] or now-end > 90+EXIT_WINDOW):
            return "state_changed"
    if not good["at"] <= end <= now or (end if approval else now) - good["at"] > EXIT_WINDOW:
        return "stale_exit"
    if s["code"] not in ((0,) if drill else (1, 2)):
        return "exit_requires_review"
    return None


def open_db(path=None):
    c = sqlite3.connect(path or STATE / "guard.sqlite3", timeout=5, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS events(
      seq INTEGER PRIMARY KEY, at TEXT NOT NULL, incident TEXT, kind TEXT, payload TEXT,
      delivery TEXT, tries INTEGER DEFAULT 0, retry REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS starts(exit_key TEXT PRIMARY KEY, incident TEXT UNIQUE, claimed REAL);
    CREATE TABLE IF NOT EXISTS current(singleton INTEGER PRIMARY KEY CHECK(singleton=1), body TEXT);
    """)
    return c


def emit(c, key, kind, **data):
    event = dict(at=stamp(), incident=key, kind=kind, label=LABELS[kind], **data)
    if kind == "recovered":
        start = c.execute("SELECT at FROM events WHERE incident=? AND kind='incident' ORDER BY seq LIMIT 1",
                          (key,)).fetchone()
        if start and epoch(event["at"]) >= epoch(start[0]):
            event["detection_to_recovery_s"] = round(epoch(event["at"]) - epoch(start[0]), 3)
    payload = json.dumps(event, ensure_ascii=False)
    state = "queued" if (CONFIG / "slack").is_file() else "local"
    c.execute("INSERT INTO events(at,incident,kind,payload,delivery) VALUES(?,?,?,?,?)",
              (event["at"], key, kind, payload, state))
    print(payload, flush=True)


def claim(c, key, s, now, *, approved=False):
    exit_key = s["id"] + "/" + s["finished"]
    if approved:
        return c.execute("""INSERT OR IGNORE INTO starts SELECT ?,?,?
            WHERE EXISTS(SELECT 1 FROM events WHERE incident=? AND kind='slack_approved')
            AND NOT EXISTS(SELECT 1 FROM starts WHERE claimed>? AND incident IN
                (SELECT incident FROM events WHERE kind='slack_approved'))""",
            (exit_key,key,now,key,now-COOLDOWN)).rowcount==1
    # Atomic reservation also survives death between Docker dispatch and result recording.
    return c.execute("""INSERT OR IGNORE INTO starts SELECT ?,?,?
      WHERE NOT EXISTS(SELECT 1 FROM starts WHERE claimed>?)""",
                     (exit_key, key, now, now - COOLDOWN)).rowcount == 1


# Only predefined labels, validated status codes and a short correlation ID go to Slack.
ALERT_STYLE = {
    "slack_requested": ("🟡", "최근 1시간 내 시작 이력이 있습니다. 승인 카드가 도착하면 결정하세요."),
    "slack_approved": ("🔵", "운영자 승인을 기록했습니다. 실행 전 안전 조건을 다시 확인합니다."),
    "slack_rejected": ("🟠", "운영자가 시작을 거절했습니다. DB를 시작하지 않습니다."),
    "slack_closed": ("🟡", "승인 절차가 종료됐습니다. VPN에서 현재 상태를 확인하세요."),
    "incident": ("🔴", "연속 3회 이상 응답을 감지했습니다. 자동 복구 조건을 확인합니다."),
    "dispatch": ("🟠", "DB 종료를 재확인했습니다. 같은 컨테이너에 시작 명령을 보냅니다."),
    "started": ("🔵", "시작 명령이 성공했습니다. 공지 조회와 DB 복제를 확인 중입니다."),
    "recovered": ("🟢", "3회 연속 정상 응답 · 기존 공지 상세 일치 · WAL 스트리밍 확인"),
    "review": ("🟡", "자동 처리를 보류했습니다."),
    "unknown": ("🟡", "명령 적용 여부를 확인할 수 없습니다. 다시 실행하지 마세요."),
    "unverified": ("🟡", "기준 시점에서 35초 안에 회복을 확인하지 못했습니다."),
    "monitor_error": ("🟡", "감시 상태를 확인할 수 없습니다."),
    "monitor_ok": ("🟢", "감시 주기를 다시 수행했습니다."),
    "slack_test": ("🔔", "Slack 연결 확인용 메시지입니다."),
    "paused": ("⏸️", "점검 중에도 감시는 계속됩니다."),
    "enabled": ("▶️", "안전 조건을 충족한 경우에만 DB를 시작합니다."),
}
REASONS = {
    "delivery_failed": "승인 카드 전송을 확인하지 못해 요청을 종료했습니다. DB 시작을 보류합니다.",
    "expired": "90초 승인 시간이 지났습니다.",
    "cooldown": "최근 1시간 안에 자동 시작을 시도했습니다.",
    "maintenance": "점검 모드입니다.",
    "not_db_pattern": "DB 중단으로 판단할 응답 패턴이 부족합니다.",
    "unsafe_container": "DB 종료 또는 API 정상 상태를 확인하지 못했습니다.",
    "no_trusted_baseline": "같은 컨테이너의 직전 정상 기록이 없습니다.",
    "stale_exit": "최근 종료 시점을 확인하지 못했습니다.",
    "exit_requires_review": "자동 시작 대상 종료 코드가 아닙니다.",
    "ambiguous_or_unsafe_exit": "종료 원인 또는 DB 로그 확인이 필요합니다.",
    "state_changed": "재확인 중 상태가 바뀌었습니다.",
    "disk_pressure": "여유 디스크가 부족합니다.",
    "already_claimed": "기존 시작 시도 기록이 있습니다.",
    "final_check_failed": "실행 직전 점검을 통과하지 못했습니다.",
    "command_uncertain": "시작 명령 결과가 불분명합니다.",
}


def slack_payload(event):
    kind = event["kind"]
    icon, note = ALERT_STYLE.get(kind, ("ℹ️", LABELS[kind]))
    key = event.get("incident") or ""
    tag = "사건 " + key[:8] if re.fullmatch("[a-f0-9]{32}", key) else "시스템"
    source = "통제 시험" if event.get("drill") else "기본 서비스"
    when = datetime.fromtimestamp(epoch(event["at"]), timezone(timedelta(hours=9)))
    title = f"{icon} 축제 공지 · {LABELS[kind]}"
    if kind=="slack_requested" and event.get("drill"):
        note="격리 시험 DB의 승인 카드가 도착하면 사건 번호를 확인하세요."
    if kind == "slack_closed":
        note += " " + REASONS.get(event.get("reason"), "상태 변경 또는 연결 실패로 실행을 보류했습니다.")
    if kind == "review":
        note += " " + REASONS.get(event.get("reason"), "VM에서 상세 사유를 확인하세요.")
    if kind in ("review", "unknown", "unverified", "monitor_error"):
        note += "\nVPN에서 감시 기록과 실제 상태를 확인하세요. Slack에서는 승인할 수 없습니다."
    rows = event.get("samples") or [event.get("evidence") or {}]
    observation = []
    for route, label in zip(ROUTES, ["앱 응답", "준비 상태", "공지 목록"]):
        r = rows[-1].get(route)
        if r:
            code = r.get("status")
            value = str(code) if type(code) is int and 100 <= code <= 599 else "응답 없음"
            if r.get("error") and value != "응답 없음":
                value += " (검증 실패)"
            observation.append(label + " " + value)
    db = event.get("db") or {}
    if db.get("state") == "exited":
        observation.append("DB 종료")
    elif db.get("state") == "running" and db.get("health") == "healthy":
        observation.append("DB 정상")
    duration = event.get("detection_to_recovery_s")
    if kind == "recovered" and isinstance(duration, (int, float)) and duration >= 0:
        note += f"\n감지 → 회복 확인  {duration:.3f}초"
    meta = f"{source}  ·  {when:%m.%d %H:%M:%S} KST  ·  {tag}"
    lines = [note, "   |   ".join(observation)]
    def plain(value):
        return {"type": "plain_text", "text": value, "emoji": True}
    blocks = [{"type": "header", "text": plain(title + " · " + source)}]
    blocks.extend({"type": "section", "text": plain(line)} for line in lines if line)
    blocks.append({"type": "context", "elements": [plain(meta)]})
    return {"text": "\n".join(filter(None, [title, meta, *lines])), "blocks": blocks}


def send_slack(hook, event):
    match = WEBHOOK.fullmatch(hook)
    if not match:
        raise ValueError("Invalid Slack webhook")
    client = HTTPSConnection("hooks.slack.com", timeout=5)
    try:
        client.request("POST", match[1], json.dumps(slack_payload(event), ensure_ascii=False).encode(),
                       {"Content-Type": "application/json"})
        result = client.getresponse()
        return result.status == 200 and result.read(32).strip() == b"ok"
    finally:
        client.close()


def deliver(c):
    r = c.execute("SELECT * FROM events WHERE delivery='queued' AND retry<=? ORDER BY seq LIMIT 1",
                  (time.time(),)).fetchone()
    if not r:
        return
    try:
        ok = send_slack((CONFIG / "slack").read_text().strip(), json.loads(r["payload"]))
    except Exception:
        ok = False
    n = r["tries"] + 1
    c.execute("UPDATE events SET delivery=?,tries=?,retry=? WHERE seq=?",
              ("sent" if ok else ("failed" if n >= 5 else "queued"), n, time.time() + 5 * 2**n, r["seq"]))


def notifier():
    while True:
        try:
            with open_db() as c:
                deliver(c)
            c.close()
        except Exception:
            pass
        time.sleep(3)


def held():
    return (CONFIG / "maintenance").exists()


def state(c, name):
    row = c.execute("SELECT body FROM current WHERE singleton=1").fetchone()
    return json.loads(row[0]).get(name) if row else None


def marker(s):
    if not ARM.is_file():
        return None
    arm = json.loads(ARM.read_text())
    if (arm["id"] == s["id"] and arm["started"] == s["started"] and arm["finished"] == s["finished"]
            and 0 <= time.time() - epoch(s["finished"]) <= (
                EXIT_WINDOW+90 if gate.isolated(sys.modules[__name__]) else EXIT_WINDOW)):
        return arm["run"]
    return None


def public_state(s):
    return {k: s[k] for k in ("state", "health", "code", "oom", "api")}


def disk_safe():
    stat = shutil.disk_usage("/var/lib")
    return stat.free > max(1024**3, stat.total * .10)


def health(s):
    return s["state"] == "running" and s["health"] == "healthy" and s["api"]


def finish_check(s, expected):
    return bool(health(s) and expected and customer_check() == expected and replication(s))


def exit_risk(s):
    # Check explicit stop/kill events and urgent DB diagnostics before any unscheduled start.
    end = epoch(s["finished"])
    events = docker("events", "--since", str(int(end)-60), "--until", str(int(time.time())),
                    "--filter", "container="+s["id"], "--format", "{{.Action}}")
    if "die" not in events.splitlines() or any(x.split(":")[0] in
            ("kill", "stop", "oom", "destroy", "restart") for x in events.splitlines()):
        return True
    result = subprocess.run(["/usr/bin/docker", "logs", "--tail", "100", "--since", str(int(end)-60),
                             s["id"]], capture_output=True, timeout=4, check=True)
    return bool(re.search(rb"PANIC|FATAL|corrupt|I/O error|no space left|read-only file system|out of memory",
                          result.stdout+result.stderr, re.I))


def dispatch(c, key, before, history, good, run, *, approval=None):
    import fcntl
    if PROJECT.startswith("notice-approve-") and (not approval or not approval.get("trial")
            or not gate.isolated(sys.modules[__name__]) or run!=PROJECT):
        return "trial_requires_approval"
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        extra = probe()
        actual = inspect()
        now = time.time()
        if before != actual or marker(actual) != run:
            return "state_changed"
        if not disk_safe():
            return "disk_pressure"
        reason = permit(actual, history + [extra], good, now, maintenance=held(),
                        recent_start=False, drill=bool(run), approval=approval)
        if reason:
            return reason
        if not run and exit_risk(actual):
            return "ambiguous_or_unsafe_exit"
        if inspect() != actual or held() or not streak(history + [extra], 503, time.time()):
            return "final_check_failed"
        if approval and (time.time() >= approval["deadline"] or not disk_safe() or marker(actual)!=run):
            return "final_check_failed"
        if not claim(c, key, actual, time.time(), approved=bool(approval)):
            return "already_claimed"
        emit(c, key, "dispatch", drill=run, evidence=extra)
        try:
            docker("start", actual["id"])
        except Exception:
            emit(c, key, "unknown", drill=run)
            return "command_uncertain"
        emit(c, key, "started", drill=run)
        return None


class Guard:
    def __init__(self, c):
        self.c = c
        self.history = []
        self.good = None
        self.expected = None
        self.issue = state(c, "incident")
        self.bad = 0
        self.paused = held()
        self.monitor_error = False

    def save(self, rows):
        snapshot = dict(at=stamp(), incident=self.issue, paused=held(), sample=rows,
                        trusted_at=stamp(self.good["at"]) if self.good else None)
        self.c.execute("INSERT OR REPLACE INTO current VALUES(1,?)", (json.dumps(snapshot),))

    def tick(self):
        rows = probe()
        self.history = (self.history + [rows])[-CONSECUTIVE:]
        if self.paused != held():
            self.paused = held()
            self.good = None
            emit(self.c, "-", "paused" if self.paused else "enabled")
        self.bad = 0 if healthy(rows) else self.bad + 1
        if not self.issue and not self.bad:
            s = inspect()
            if not health(s) or not replication(s) or not disk_safe():
                self.good = None
                raise RuntimeError("baseline_unavailable")
            if not self.expected:
                self.expected = customer_check()
                if not self.expected:
                    raise RuntimeError("notice_check_failed")
            self.good = dict(s, at=time.time())
            self.save(rows)
            return HEALTH_INTERVAL
        if not self.issue and self.bad >= CONSECUTIVE:
            key = uuid4().hex
            self.issue = dict(key=key, at=stamp(), run=None, escalated=False)
            self.save(rows)
            try:
                s = inspect()
                run = marker(s)
                self.issue["run"] = run
            except Exception as exc:
                emit(self.c, key, "incident", samples=self.history)
                self.issue["escalated"] = True
                emit(self.c, key, "review", reason="guard_" + type(exc).__name__)
                self.save(rows)
                return 1
            emit(self.c, key, "incident", samples=self.history, drill=run, db=public_state(s))
            try:
                recent = self.c.execute("SELECT 1 FROM starts WHERE claimed>?",
                                        (time.time() - COOLDOWN,)).fetchone()
                reason = permit(s, self.history, self.good, time.time(), maintenance=held(),
                                recent_start=bool(recent), drill=bool(run))
                if not reason and PROJECT.startswith("notice-approve-"):
                    reason = "trial_requires_approval"
                if not reason:
                    reason = dispatch(self.c, key, s, self.history, self.good, run)
                info = public_state(s)
            except Exception as exc:
                reason, info = "guard_" + type(exc).__name__, {}
            if reason:
                self.issue["escalated"] = True
                try:
                    requested = reason in ("cooldown","trial_requires_approval") and gate.offer(sys.modules[__name__],self,s)
                except Exception:
                    requested = False
                emit(self.c, key, "slack_requested" if requested else "review",
                     reason=reason, db=info, drill=self.issue["run"])
            self.save(rows)
        if self.issue:
            key, run = self.issue["key"], self.issue["run"]
            if self.issue.get("gate"):
                gate.poll(sys.modules[__name__],self)
            if not self.issue["escalated"] and time.time() - epoch(self.issue.get("approval_started",self.issue["at"])) > 35:
                emit(self.c, key, "unverified", drill=run)
                self.issue["escalated"] = True
            if streak(self.history, 200, time.time()):
                s = inspect()
                if not self.expected:
                    self.expected = customer_check()
                if finish_check(s, self.expected):
                    emit(self.c, key, "recovered", samples=self.history, db=public_state(s),
                         drill=run, notice_id=self.expected[0], detail_matches=True, streaming=True)
                    self.issue = None
                    self.good = dict(s, at=time.time())
        self.save(rows)
        return 1 if not self.issue or time.time() - epoch(self.issue["at"]) < 90 else 2


def monitor(c):
    guard = Guard(c)
    Thread(target=notifier, daemon=True).start()
    while True:
        signal.alarm(60)
        began = time.monotonic()
        try:
            wait = guard.tick()
            if guard.monitor_error:
                emit(c, "-", "monitor_ok")
                guard.monitor_error = False
        except Exception as exc:
            guard.good = None
            if not guard.monitor_error:
                emit(c, "-", "monitor_error", reason=type(exc).__name__)
                guard.monitor_error = True
            wait = 5
        # Start-to-start interval. No overlapping rounds or catch-up bursts.
        time.sleep(max(.02, wait - (time.monotonic() - began)))


def preflight(c):
    s = inspect()
    good = state(c, "trusted_at")
    if (not good or not 0 <= time.time() - epoch(good) < 24 or held() or state(c, "incident")
            or c.execute("SELECT 1 FROM starts WHERE claimed>?", (time.time() - COOLDOWN,)).fetchone()
            or not disk_safe() or not healthy(probe()) or not health(s) or not replication(s)
            or not customer_check() or fetch("/version")[1] != {"version": "0.2.0", "db_pool_size": 4}):
        raise RuntimeError("Not ready for a drill")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["monitor", "status", "alerts", "check", "pause", "enable",
                                           "slack", "arm", "remove-slack"])
    parser.add_argument("--run")
    args = parser.parse_args()
    if socket.gethostname().split(".")[0] != HOST or os.geteuid() != 0:
        raise RuntimeError("Wrong target")
    os.umask(0o077)
    c = open_db()
    if args.action == "monitor":
        monitor(c)
    elif args.action == "check":
        preflight(c)
        print("ready")
    elif args.action == "arm":
        # Only a completed, explicitly scheduled, clean drill stop can be selected.
        s = inspect()
        if (not re.fullmatch("notice-unattended-[a-f0-9]{12}", args.run or "") or
                s["state"] != "exited" or s["code"] or not 0 <= time.time()-epoch(s["finished"]) < 10):
            raise RuntimeError("Wrong trial state")
        subprocess.run(["systemctl", "is-active", "--quiet", args.run+"-fallback.timer"], check=True)
        with ARM.open("x") as f:
            json.dump(dict(run=args.run, id=s["id"], started=s["started"], finished=s["finished"]), f)
    elif args.action == "alerts":
        rows = c.execute("SELECT payload,delivery FROM events ORDER BY seq DESC LIMIT 30").fetchall()
        print(json.dumps([dict(json.loads(r[0]), slack=r[1]) for r in reversed(rows)], ensure_ascii=False))
    elif args.action in ("pause", "enable"):
        import fcntl
        with open(LOCK, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            flag = CONFIG / "maintenance"
            if args.action == "pause":
                flag.touch()
            else:
                flag.unlink(missing_ok=True)
            print(json.dumps({"maintenance": held()}))
    elif args.action == "slack":
        hook = sys.stdin.readline(512).strip()
        if not WEBHOOK.fullmatch(hook):
            raise ValueError("Expected a Slack incoming webhook")
        tmp = CONFIG / "new-slack"
        tmp.write_text(hook)
        tmp.replace(CONFIG / "slack")
        emit(c, "-", "slack_test")
    elif args.action == "remove-slack":
        (CONFIG / "slack").unlink(missing_ok=True)
        c.execute("UPDATE events SET delivery='cancelled' WHERE delivery='queued'")
    else:
        s = inspect()
        print(json.dumps({"at": stamp(), "db": public_state(s), "trusted_at": state(c, "trusted_at"),
                          "maintenance": held(), "incident": state(c, "incident"),
                          "slack_configured": (CONFIG / "slack").is_file(), "sample": state(c, "sample"),
                          "observed": state(c, "at"), "streaming": health(s) and replication(s)}))


if __name__ == "__main__":
    main()
