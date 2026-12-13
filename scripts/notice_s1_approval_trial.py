"""Run the approval workflow against a dedicated, disposable Compose project."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
from time import monotonic, sleep

from deploy_notice_vm import request
from diagnose_notice import CONSECUTIVE, utc
import execute_notice_recovery as recovery
from measure_notice_baseline import get
from notice_approvals import ApprovalStore
from notice_recovery_graph import APPROVALS, run_checkpoint
from notice_festival_relay import trial_tunnel
from notice_s1_worker import ORIGIN as PUBLIC, call, published_notices
from watch_notice import TARGETS, evaluate, now

TARGET = "infra-notices-fo-gateway"
PORT = 28112
ORIGIN = f"http://127.0.0.1:{PORT}"
FALLBACK = 140


def run(args, timeout=25):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Trial command exited {result.returncode}.")
    return result.stdout.strip()


class Trial:
    def __init__(self, root, run_id, *, growth=False):
        if not re.fullmatch(r"[0-9a-f]{16}", run_id) or run(["hostname", "-s"]) != TARGET:
            raise ValueError("Wrong trial target.")
        self.project = ("s2e" if growth else "s1e") + run_id
        self.directory = root / ("growth-runs" if growth else "approval-runs") / run_id
        self.growth = growth
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=False)
        settings = self.directory / "compose.env"
        settings.write_text(f"NOTICES_PORT={PORT}\nNOTICES_DB_PASSWORD={secrets.token_hex(24)}\n", encoding="ascii")
        self.container = None
        self.api = None
        self.notice = None
        self.start_calls = 0
        self.db_requested_at = None
        self.db_started_at = None
        self.on_start = None
        self.base = ["sudo", "-n", "docker", "compose", "--project-name", self.project,
                     "--env-file", str(settings), "-f", str(root / "approval-compose" / "compose.yaml")]
        self.backup = self.project + "-recover"
        self.cleanup = self.project + "-clean"
        self.lock = f"/run/lock/{self.project}.lock"

    def seed_public(self, items):
        # Only a new, empty trial database may receive this public snapshot.
        if (not re.fullmatch(r"s[12]e[0-9a-f]{16}", self.project)
                or not 1 <= len(items) <= 100 or self.inspect()["state"] != "running"
                or self.container != self.service_id("db")):
            raise ValueError("Unexpected visitor trial DB.")
        encoded = b64encode(json.dumps(items, ensure_ascii=False).encode()).decode("ascii")
        sql = f"""
BEGIN;
LOCK TABLE notices IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN IF EXISTS (SELECT FROM notices) THEN RAISE EXCEPTION 'not empty'; END IF; END $$;
INSERT INTO notices (id, title, body, created_at) OVERRIDING SYSTEM VALUE
SELECT id, title, body, created_at
FROM jsonb_to_recordset(convert_from(decode('{encoded}', 'base64'), 'UTF8')::jsonb)
AS records(id bigint, title text, body text, created_at timestamptz);
COMMIT;
"""
        subprocess.run(["sudo", "-n", "docker", "exec", "-i", self.container, "psql",
                        "-Xq", "-U", "notices", "-d", "notices", "-v", "ON_ERROR_STOP=1"],
                       input=sql.encode(), capture_output=True, check=True, timeout=12)
        code, _, page = request(ORIGIN, "/notices?page=1&page_size=100")
        if code != 200 or page["has_next"] or page["items"] != items:
            raise RuntimeError("Trial copy differs from published notices.")
        self.notice = items[0]

    def prepare(self, *, festival=None, published=None):
        # Both timers and every Docker operation name only this per-run project.
        self.schedule(self.cleanup, 350, ["/usr/bin/docker", *self.base[3:], "down", "--volumes"])
        for service in ("db", "api"):
            run(self.base + ["up", "-d", "--no-build", "--wait", "--wait-timeout", "35", service], timeout=50)
        self.container = self.service_id("db")
        self.api = self.service_id("api")
        if festival is not None and (not self.growth or len(festival) != 6):
            raise ValueError("Wrong dataset for trial.")
        if published is not None:
            self.seed_public(published)
        elif festival:
            for notice in festival:
                code, _, self.notice = request(ORIGIN, "/notices", notice)
                if code != 201 or any(self.notice.get(k) != notice[k] for k in ("title", "body")):
                    raise RuntimeError("Trial fixture mismatch.")
        else:
            raise ValueError("Missing trial dataset.")
        if any(get(PORT, route)["status"] != 200 for route, _ in TARGETS.values()):
            raise RuntimeError("Trial is not ready.")
        status, _, prior = request(ORIGIN, f"/notices/{self.notice['id']}")
        if status != 200 or prior != self.notice:
            raise RuntimeError("Trial detail could not be read before the outage.")

    def service_id(self, name):
        container = run(self.base + ["ps", "-q", name])
        if not re.fullmatch(r"[a-f0-9]{12,64}", container):
            raise ValueError("A unique trial container was not found.")
        full_id = run(["sudo", "-n", "docker", "inspect", "--format", "{{.Id}}", container])
        if not re.fullmatch(r"[a-f0-9]{64}", full_id):
            raise ValueError("The trial container identifier could not be verified.")
        return full_id

    def inspect(self):
        label = run(["sudo", "-n", "docker", "inspect", "--format",
                     '{{index .Config.Labels "com.docker.compose.project"}}', self.container])
        if label != self.project:
            raise ValueError("Unexpected Compose project.")
        return json.loads(run(["sudo", "-n", "docker", "inspect", "--format",
                               recovery.DOCKER_FIELDS, self.container]))

    def schedule(self, unit, seconds, command):
        run(["sudo", "-n", "systemd-run", "--quiet", f"--unit={unit}", f"--on-active={seconds}s",
             "--timer-property=AccuracySec=1s", *command])
        run(["systemctl", "is-active", "--quiet", unit + ".timer"])

    def start_command(self, expected_finished=None):
        container = shlex.quote(self.container)
        checks = f'test "$(docker inspect --format "{{{{.State.Status}}}}" {container})" = exited'
        if expected_finished is not None:
            checks += (f' && test "$(docker inspect --format "{{{{.State.FinishedAt}}}}" {container})"'
                       f" = {shlex.quote(expected_finished)}")
        script = f'if {checks}; then docker start {container} >/dev/null && printf started; else printf guard_skipped; fi'
        return ["/usr/bin/flock", self.lock, "/bin/sh", "-ec", script]

    def arm_backup(self):
        self.schedule(self.backup, FALLBACK, self.start_command())

    def stop_db(self):
        if self.inspect()["state"] != "running":
            raise ValueError("The test DB must be running before its stop.")
        run(["sudo", "-n", "docker", "stop", "--time", "5", self.container], timeout=16)

    def start(self, before, execution_id):
        if before["id"] != self.container:
            raise ValueError("Cannot start a different DB.")
        command = self.start_command(before["finished_at"])
        self.db_requested_at = utc(now())
        result = run(["sudo", "-n", *command])
        if result == "started":
            self.start_calls += 1
            self.db_started_at = utc(now())
            if self.on_start:
                try:
                    self.on_start(execution_id, self.db_started_at)
                except (OSError, RuntimeError, ValueError):
                    # The completed report still carries the start time if the progress update is unavailable.
                    print("Could not publish the S1 start progress yet.", flush=True)
        return result

    def sample(self, rows, pool):
        def read(path):
            return {**get(PORT, path), "finished_at_utc": utc(now())}

        results = {name: pool.submit(read, route) for name, (route, _) in TARGETS.items()}
        for name, task in results.items():
            rows[name].append(task.result())
            rows[name][:] = rows[name][-8:]

    def detect(self):
        rows = {name: [] for name in TARGETS}
        until = monotonic() + 23
        with ThreadPoolExecutor(max_workers=3) as pool:
            while monotonic() < until:
                self.sample(rows, pool)
                db = self.inspect()
                at = utc(now())
                inspection = {**db, "db_sampled_at_vm_utc": at, "ssh_received_at_pc_utc": at}
                if db["state"] == "exited":
                    raw = run(["sudo", "-n", "docker", "logs", "--tail", "100", self.api])
                    logs = {}
                    for line in raw.splitlines():
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(entry, dict) and entry.get("request_id"):
                            logs[entry["request_id"]] = entry
                    decision = evaluate(rows, now(), inspection=inspection, logs=logs)
                    if decision["diagnosis"] == "db_stopped":
                        return {"kind": "db_stopped", "decision": decision, "inspection": inspection}, rows
                sleep(0.25)
        (self.directory / "observed-failure.json").write_text(json.dumps({
            name: [{"at": row["finished_at_utc"], "status": row["status"], "error": row["error"]} for row in stream]
            for name, stream in rows.items()
        }, indent=2) + "\n", encoding="utf-8")
        raise RuntimeError("The actual outage did not match the expected observation.")

    def verify(self, before):
        until = monotonic() + 27
        consecutive = 0
        last = {}
        while monotonic() < until:
            last = {name: get(PORT, route)["status"] for name, (route, _) in TARGETS.items()}
            if all(code == 200 for code in last.values()) and self.inspect()["health"] == "healthy":
                consecutive += 1
                if consecutive >= CONSECUTIVE:
                    break
            else:
                consecutive = 0
            sleep(0.7)
        if consecutive < CONSECUTIVE:
            return {"verified": False}
        code, _, detail = request(ORIGIN, f"/notices/{self.notice['id']}")
        db = self.inspect()
        return {**last, "consecutive": consecutive, "detail": code, "verified": code == 200 and detail == self.notice
                and db["id"] == before["id"] and db["state"] == "running" and db["health"] == "healthy"}

    def clean(self):
        # The backup and cleanup timers remain armed if immediate cleanup fails.
        run(self.base + ["down", "--volumes", "--timeout", "4"], timeout=38)
        remaining = [
            run(["sudo", "-n", "docker", kind, "ls", "-q", "--filter", f"label=com.docker.compose.project={self.project}"])
            for kind in ("volume", "network")
        ]
        if any(remaining):
            raise RuntimeError("Trial resources still exist.")
        for unit in (self.backup, self.cleanup):
            subprocess.run(["sudo", "-n", "systemctl", "stop", unit + ".timer"], capture_output=True, timeout=8)
        (self.directory / "compose.env").unlink()
        return True


def check_public(run_id, items):
    for path, expected in [("/notices?page=1&page_size=20", items[:20]),
                           (f"/notices/{items[0]['id']}", items[0])]:
        status, headers, payload = request(PUBLIC, path)
        if (status != 200 or headers.get("X-Notice-S1") != run_id
                or headers.get("X-Notice-Source") != "solid-cloud-trial"
                or payload.get("items", payload) != expected):
            raise RuntimeError("Unconfirmed public S1 read path.")


def run_trial(root, run_id):
    token = (root / "token").read_text(encoding="ascii").strip()
    def control(op, **fields):
        return call(token, "/api/s1-control", "POST", {"op": op, "id": run_id, **fields})

    trial = None
    tunnel = ExitStack()
    switching = False
    result = {"phase": "failed"}
    try:
        trial = Trial(root, run_id)
        trial.on_start = lambda key, at: control("approval-progress", execution_id=key,
                                                db_requested_at=trial.db_requested_at, db_started_at=at)
        items = published_notices()
        trial.prepare(published=items)
        host = tunnel.enter_context(trial_tunnel(root / "localhost-run.known_hosts", token, run_id, PORT))
        switching = True
        for attempt in range(4):
            try:
                control("approval-on", host=host, notice_id=trial.notice["id"])
                check_public(run_id, items)
                break
            except (OSError, RuntimeError):
                if attempt == 3:
                    raise
                sleep(2)
        sleep(5)
        trial.arm_backup()
        control("approval-fault")
        trial.stop_db()
        event, rows = trial.detect()
        store = ApprovalStore(trial.directory / APPROVALS, vm=TARGET)
        proposal_id = store.record_watch_event(event)["proposal_id"]

        def dispatch(key):
            return recovery._execute_approved(store, key, connect=lambda: trial)

        waiting = run_checkpoint(store, trial.directory, "begin", proposal_id, dispatch)
        if waiting["phase"] != "waiting_for_approval" or waiting["execution"] is not None:
            raise RuntimeError("The graph did not pause before recovery.")
        proposal = waiting["proposal"]
        evidence = {
            "proposal_id": proposal_id, "at": proposal["confirmed_at"], "db": "exited",
            "first_503_at": min((row["finished_at_utc"] for name in ("ready", "list") for row in rows[name]
                                 if row["status"] == 503), default=None),
            "proposal_at": utc(now()),
            "routes": {name: [row["status"] for row in rows[name][-(1 if name == "live" else CONSECUTIVE):]]
                       for name in TARGETS},
            "matched": [name for name in TARGETS if proposal["evidence"][name]["vm_log"]],
        }
        approval_deadline = monotonic() + 87
        control("approval-evidence", evidence=evidence)
        while monotonic() < approval_deadline:
            decision = control("approval-state")
            if decision.get("rejected") and decision["proposal_id"] == proposal_id:
                store.decide(proposal_id, "rejected", "Slack 관리자 (격리 시험)")
                result = {"phase": "rejected"}
                return
            if decision["approved"] and decision["proposal_id"] == proposal_id:
                break
            sleep(1.5)
        else:
            result = {"phase": "expired"}
            return
        operator = "Slack 관리자" if decision.get("channel") == "slack" else "웹 평가자"
        store.decide(proposal_id, "approved", operator + " (격리 시험)")
        resumed = run_checkpoint(store, trial.directory, "resume", proposal_id, dispatch)
        execution = resumed["execution"]
        repeated = run_checkpoint(store, trial.directory, "resume", proposal_id, dispatch)
        if (resumed["phase"] != "completed" or not execution or repeated["execution"] != execution
                or execution["command_status"] != "succeeded" or execution["verification_status"] != "verified"
                or trial.start_calls != 1):
            raise RuntimeError("The graph did not verify exactly one approved recovery.")
        checks = execution["verification"]
        result = {"phase": "complete", "execution_id": execution["execution_id"], "starts": trial.start_calls,
                  "consecutive": checks["consecutive"], "db_started_at": trial.db_started_at,
                  "verified_at": execution["verified_at"], "duplicate_starts": 0,
                  **{name: checks[name] for name in ("live", "ready", "list", "detail")}}
        # Keep serving the recovered DB long enough for visible tabs to observe it.
        result["visitor_verified"] = False
        try:
            check_public(run_id, items)
            result["visitor_verified"] = True
            sleep(7)
        except (OSError, RuntimeError, ValueError):
            print("Public recovery read could not be confirmed.", flush=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Isolated approval trial issue: {type(error).__name__}: {str(error) if type(error) is RuntimeError else 'trial operation failed'}", flush=True)
    finally:
        if switching:
            for attempt in range(3):
                try:
                    control("approval-off")
                    break
                except (OSError, RuntimeError, ValueError):
                    sleep(0.5)
        try:
            tunnel.close()
        except (OSError, subprocess.SubprocessError):
            print("Trial connection cleanup incomplete.", flush=True)
        try:
            result["cleaned"] = trial.clean() if trial else True
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            result["cleaned"] = False
        if trial:
            if trial.db_requested_at:
                result["db_requested_at"] = trial.db_requested_at
            (trial.directory / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        control("approval-finish", result=result)


if __name__ == "__main__":
    os.umask(0o077)
    run_trial(Path(sys.argv[1]).resolve(), sys.argv[2])
