"""Execute one approved PostgreSQL recovery and verify Notice API health."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import time
from uuid import uuid4

from deploy_notice_vm import COMPOSE, request, ssh_args
from diagnose_notice import CONSECUTIVE, instant, utc
from measure_notice_baseline import PATH, close_tunnel, existing_tunnel, get, open_tunnel, succeeded
from notice_approvals import ACTION, SERVICE, VM, ApprovalStore


VM_DIRECTORY = "/home/ubuntu/infra-notices"
START_LOCK = "/run/lock/infra-notices-db-start.lock"
LOG_TAG = "infra-notices-recovery"
DEFAULT_PORT = 18088
REMOTE_ERRORS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)
DOCKER_FIELDS = (
    '{"id":{{json .Id}},"state":{{json .State.Status}},'
    '"finished_at":{{json .State.FinishedAt}},"started_at":{{json .State.StartedAt}},'
    '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}}'
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_executions (
    proposal_id TEXT PRIMARY KEY REFERENCES decisions(proposal_id),
    execution_id TEXT NOT NULL UNIQUE,
    claimed_at TEXT NOT NULL,
    container_id TEXT NOT NULL,
    command_status TEXT NOT NULL CHECK(command_status IN ('dispatching','succeeded','skipped','unknown')),
    command_at TEXT,
    command_detail TEXT,
    verification_status TEXT NOT NULL CHECK(verification_status IN ('pending','verified','failed','not_run')),
    verified_at TEXT,
    verification TEXT
)
"""


def now():
    return utc(datetime.now(timezone.utc))


def init_executions(store):
    with store.connection() as db, db:
        db.execute(SCHEMA)


def execution_row(db, proposal_id):
    row = db.execute("SELECT * FROM recovery_executions WHERE proposal_id=?", (proposal_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    if result["verification"]:
        result["verification"] = json.loads(result["verification"])
    return result


def status(store, proposal_id):
    init_executions(store)
    with store.connection() as db:
        return {"proposal": store.show(proposal_id, db), "execution": execution_row(db, proposal_id)}


def eligibility(proposal, *, vm=VM):
    if (proposal["vm"], proposal["service"], proposal["action"]) != (vm, SERVICE, ACTION):
        return "unsupported_target_or_action"
    if proposal["status"] == "closed":
        return "proposal_closed"
    if proposal["status"] != "approved" or (proposal["decision"] or {}).get("outcome") != "approved":
        return "not_approved"
    return None


def claim_execution(store, proposal_id, container_id):
    with store.connection() as db, store.write(db):
        prior = execution_row(db, proposal_id)
        if prior:
            return "existing_execution", prior
        reason = eligibility(store.show(proposal_id, db), vm=store.vm)
        if reason:
            return reason, None
        execution_id = uuid4().hex
        db.execute(
            """INSERT INTO recovery_executions
               (proposal_id, execution_id, claimed_at, container_id, command_status, verification_status)
               VALUES (?, ?, ?, ?, 'dispatching', 'pending')""",
            (proposal_id, execution_id, now(), container_id),
        )
        return None, execution_row(db, proposal_id)


def record_command(store, proposal_id, outcome, detail):
    with store.connection() as db, store.write(db):
        db.execute(
            """UPDATE recovery_executions SET command_status=?, command_at=?, command_detail=?, verification_status=?
               WHERE proposal_id=?""",
            (outcome, now(), detail, "pending" if outcome == "succeeded" else "not_run", proposal_id),
        )


def record_verification(store, proposal_id, verification):
    with store.connection() as db, store.write(db):
        db.execute(
            """UPDATE recovery_executions SET verification_status=?, verified_at=?, verification=?
               WHERE proposal_id=?""",
            ("verified" if verification["verified"] else "failed", now(), json.dumps(verification), proposal_id),
        )


def execute(store, proposal_id, *, connect):
    if store.mode != "live":
        return {"reason": "test_store"}
    return _execute_approved(store, proposal_id, connect=connect)


def _execute_approved(store, proposal_id, *, connect):
    """Share execution guards and audit logic with the isolated simulator."""
    summary = status(store, proposal_id)
    if summary["execution"]:
        return {"reason": "existing_execution", **summary}
    problem = eligibility(summary["proposal"], vm=store.vm)
    if problem:
        return {"reason": problem, **summary}
    try:
        remote = connect()
        before = remote.inspect()
    except REMOTE_ERRORS as error:
        return {"reason": "db_state_unavailable", "error": type(error).__name__, **summary}
    if before["state"] != "exited":
        return {"reason": "db_not_exited", "db": before, **summary}
    try:
        confirmed_at = instant(summary["proposal"]["evidence"]["db"]["db_sampled_at_vm_utc"])
        if instant(before["finished_at"]) > confirmed_at:
            return {"reason": "stop_changed_since_proposal", "db": before, **summary}
    except (KeyError, TypeError, ValueError):
        return {"reason": "stop_timestamp_unavailable", "db": before, **summary}

    problem, attempt = claim_execution(store, proposal_id, before["id"])
    if problem:
        return {"reason": problem, **status(store, proposal_id)}
    try:
        detail = remote.start(before, attempt["execution_id"])
    except REMOTE_ERRORS + (KeyboardInterrupt,) as error:
        outcome, detail = "unknown", type(error).__name__
    else:
        outcome = {"started": "succeeded", "guard_skipped": "skipped"}.get(detail, "unknown")
    record_command(store, proposal_id, outcome, detail)

    if outcome == "succeeded":
        try:
            verification = remote.verify(before)
        except REMOTE_ERRORS + (KeyboardInterrupt,) as error:
            verification = {"verified": False, "error": type(error).__name__}
        record_verification(store, proposal_id, verification)
    return {"reason": "executed", "db_before": before, **status(store, proposal_id)}


class RemoteRecovery:
    def __init__(self, port, notice_id):
        self.connection = ssh_args()
        self.port = port
        self.notice_id = notice_id

    def run(self, command, timeout):
        ssh, target = self.connection
        return subprocess.run([*ssh, target, command], capture_output=True, check=True, timeout=timeout,
                              text=True, encoding="utf-8").stdout.strip()

    def inspect(self):
        command = f"""
set -eu
cd {VM_DIRECTORY}
id=$({COMPOSE} ps -a -q db)
[ -n "$id" ]
sudo -n docker inspect --format {shlex.quote(DOCKER_FIELDS)} "$id"
"""
        state = json.loads(self.run(command, 12))
        if not re.fullmatch(r"[0-9a-f]{64}", state.get("id", "")) or not state.get("state"):
            raise ValueError("Expected exactly one Compose DB container.")
        return state

    def start(self, before, execution_id):
        # Repeat the identity and stopped-state check on the VM, immediately before Compose.
        pair = "{{.State.Status}}|{{.State.FinishedAt}}"
        script = f"""
set -eu
cd {VM_DIRECTORY}
id=$(docker compose --env-file .env.notices ps -a -q db)
if [ "$id" != "$1" ]; then printf '%s\\n' guard_skipped; exit 0; fi
current=$(docker inspect --format {shlex.quote(pair)} "$id")
if [ "$current" != "exited|$2" ]; then printf '%s\\n' guard_skipped; exit 0; fi
logger -t {LOG_TAG} "execution=$3 dispatch"
if docker compose --env-file .env.notices start db >/dev/null; then
    logger -t {LOG_TAG} "execution=$3 returned"
    printf '%s\\n' started
else
    logger -t {LOG_TAG} "execution=$3 command_error"
    printf '%s\\n' command_error
fi
"""
        params = shlex.join([before["id"], before["finished_at"], execution_id])
        return self.run(f"sudo -n flock -w 3 {START_LOCK} /bin/sh -c {shlex.quote(script)} sh {params}", 18)

    def verify(self, before):
        match = existing_tunnel(self.connection)
        port = 18081 if match else self.port
        tunnel = None if match else open_tunnel(self.connection, port)
        lanes = {"live": "/health/live", "ready": "/health/ready", "list": PATH}
        recent = []
        final = {}
        database = None
        try:
            deadline = time.monotonic() + 24
            while time.monotonic() < deadline:
                final = {name: get(port, path) for name, path in lanes.items()}
                if all(map(succeeded, final.values())):
                    recent = (recent + [final])[-CONSECUTIVE:]
                    if len(recent) == CONSECUTIVE:
                        database = self.inspect()
                        if (database["id"] == before["id"] and database["state"] == "running"
                                and database["health"] == "healthy"):
                            url = f"http://127.0.0.1:{port}"
                            code, headers, notice = request(url, f"/notices/{self.notice_id}")
                            same_notice = (notice["id"] == self.notice_id
                                           and notice["title"].startswith("Solid Cloud 배포 검증"))
                            return {
                                "verified": code == 200 and same_notice,
                                "consecutive_http_200": len(recent), "observed": recent, "db": database,
                                "notice": {"id": self.notice_id, "status": code, "request_id": headers.get("X-Request-ID"),
                                           "matches_verification_notice": same_notice},
                            }
                else:
                    recent = []
                time.sleep(1)
            return {"verified": False, "consecutive_http_200": len(recent), "latest_http": final, "db": database}
        finally:
            if tunnel:
                close_tunnel(tunnel)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-db", type=Path, help="open a separate test store")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="temporary tunnel port for HTTP verification")
    parser.add_argument("--notice-id", type=int, default=1, help="existing deployment verification notice ID")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("execute", help="claim and run an approved recovery").add_argument("id")
    report = sub.add_parser("status", help="show the approval and execution history")
    report.add_argument("id")
    report.add_argument("--check-db", action="store_true", help="also query the current Compose DB state over SSH")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.notice_id < 1:
        parser.error("use a valid port and notice ID")

    def connect():
        return RemoteRecovery(args.port, args.notice_id)

    try:
        store = ApprovalStore(args.test_db)
        if args.command == "execute":
            result = execute(store, args.id, connect=connect)
        else:
            result = status(store, args.id)
            if args.check_db and store.mode == "live":
                try:
                    result["db_current"] = connect().inspect()
                except REMOTE_ERRORS as error:
                    result["db_current"] = {"state": "unknown", "error": type(error).__name__}
            elif args.check_db:
                result["db_current"] = {"state": "unknown", "reason": "test_store"}
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

