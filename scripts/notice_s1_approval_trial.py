"""Run the approval workflow against a dedicated, disposable Compose project."""
from concurrent.futures import ThreadPoolExecutor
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
from notice_s1_worker import call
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
        self.db_started_at = None
        self.on_start = None
        self.base = ["sudo", "-n", "docker", "compose", "--project-name", self.project,
                     "--env-file", str(settings), "-f", str(root / "approval-compose" / "compose.yaml")]
        self.backup = self.project + "-recover"
        self.cleanup = self.project + "-clean"
        self.lock = f"/run/lock/{self.project}.lock"

    def prepare(self, *, festival=None):
        # Both timers and every Docker operation name only this per-run project.
        self.schedule(self.cleanup, 350, ["/usr/bin/docker", *self.base[3:], "down", "--volumes"])
        for service in ("db", "api"):
            run(self.base + ["up", "-d", "--no-build", "--wait", "--wait-timeout", "35", service], timeout=50)
        self.container = self.service_id("db")
        self.api = self.service_id("api")
        if festival is not None and (not self.growth or len(festival) != 6):
            raise ValueError("Wrong dataset for trial.")
        for notice in festival or [{
            "title": "S1 검증 공지", "body": "격리 시험의 조회 결과를 확인하기 위한 시연 공지입니다.",
        }]:
            code, _, self.notice = request(ORIGIN, "/notices", notice)
            if code != 201 or any(self.notice.get(k) != notice[k] for k in ("title", "body")):
                raise RuntimeError("Trial fixture mismatch.")
        if code != 201 or any(get(PORT, route)["status"] != 200 for route, _ in TARGETS.values()):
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
        result = run(["sudo", "-n", *self.start_command(before["finished_at"])])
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
        return {**last, "detail": code, "verified": code == 200 and detail == self.notice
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


def run_trial(root, run_id):
    token = (root / "token").read_text(encoding="ascii").strip()
    def control(op, **fields):
        return call(token, "/api/s1-control", "POST", {"op": op, "id": run_id, **fields})

    trial = None
    result = {"phase": "failed"}
    try:
        trial = Trial(root, run_id)
        trial.on_start = lambda key, at: control("approval-progress", execution_id=key, db_started_at=at)
        trial.prepare()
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
            if decision["approved"] and decision["proposal_id"] == proposal_id:
                break
            sleep(1.5)
        else:
            result = {"phase": "expired"}
            return
        store.decide(proposal_id, "approved", "평가자 (격리 시험)")
        resumed = run_checkpoint(store, trial.directory, "resume", proposal_id, dispatch)
        execution = resumed["execution"]
        repeated = run_checkpoint(store, trial.directory, "resume", proposal_id, dispatch)
        if (resumed["phase"] != "completed" or not execution or repeated["execution"] != execution
                or execution["command_status"] != "succeeded" or execution["verification_status"] != "verified"
                or trial.start_calls != 1):
            raise RuntimeError("The graph did not verify exactly one approved recovery.")
        checks = execution["verification"]
        result = {"phase": "complete", "execution_id": execution["execution_id"], "starts": trial.start_calls,
                  "db_started_at": trial.db_started_at, "verified_at": execution["verified_at"], "duplicate_starts": 0,
                  **{name: checks[name] for name in ("live", "ready", "list", "detail")}}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Isolated approval trial issue: {type(error).__name__}: {str(error) if type(error) is RuntimeError else 'trial operation failed'}", flush=True)
    finally:
        try:
            result["cleaned"] = trial.clean() if trial else True
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            result["cleaned"] = False
        if trial:
            (trial.directory / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        control("approval-finish", result=result)


if __name__ == "__main__":
    os.umask(0o077)
    run_trial(Path(sys.argv[1]).resolve(), sys.argv[2])
