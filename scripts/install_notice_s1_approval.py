"""Prepare and activate evaluator approval on the existing Solid Cloud trial worker."""
import argparse
from urllib.request import Request, urlopen
import json
import re
import shlex

from deploy_notice_vm import ROOT
from notice_failover import archive
from verify_notice_auto_failover_cloud import with_hosts
from host_notice_s1 import ORIGIN, SECRET


SCRIPTS = (
    "notice_s1_worker.py", "notice_s1_approval_trial.py", "notice_approvals.py", "notice_recovery_graph.py",
    "execute_notice_recovery.py", "diagnose_notice.py", "watch_notice.py",
    "festival-notices.json", "notice_s2_growth_trial.py", "measure_notice_load.py", "measure_notice_growth.py",
)
APP_FILES = ("Dockerfile", "app.py", "requirements.txt", "schema.sql", "festival/index.html",
             "festival/assets/festival.css", "festival/assets/festival.js", "festival/assets/campus-stage.webp")


def stage(ssh):
    files = {f"scripts/{name}": (ROOT / "scripts" / name).read_bytes() for name in SCRIPTS}
    files.update({f"approval-compose/notice-api/{name}": (ROOT / "notice-api" / name).read_bytes() for name in APP_FILES})
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    build_rule = "    build: ./notice-api"
    if compose.count(build_rule) != 1:
        raise ValueError("Unexpected Notice API build layout.")
    files["approval-compose/compose.yaml"] = compose.replace(
        build_rule, "    image: notice-s1-evaluator-api:local\n" + build_rule
    )
    command = """
set -eu
test "$(hostname -s)" = infra-notices-fo-gateway
umask 077
cd "$HOME/.notice-s1-hosted"
test -x approval-venv/bin/python
tar -xf - --no-same-permissions
find approval-compose/notice-api -type d -exec chmod 755 {} +
find approval-compose/notice-api -type f -exec chmod 644 {} +
approval-venv/bin/python -B -c 'import sys; sys.path.insert(0, "scripts"); import notice_s1_approval_trial'
sudo -n env NOTICES_DB_PASSWORD=build-only docker compose -p s1e-build -f approval-compose/compose.yaml build api >/tmp/notice-s1-approval-build 2>&1
if ! sudo -n docker image inspect postgres:17.11 >/dev/null 2>&1; then
  sudo -n docker pull postgres:17.11 >/tmp/notice-s1-approval-pg 2>&1
fi
echo "Isolated approval image and dependencies ready."
"""
    print(ssh("w", command, payload=archive(files), timeout=300))


def activate(ssh):
    for suffix in ("", "?scenario=approval"):
        with urlopen(ORIGIN + "/api/s1-control" + suffix, timeout=15) as response:
            if json.load(response)["status"] == "busy":
                raise RuntimeError("Wait for the active trial to finish before restarting the evaluator worker.")
    command = """
set -eu
test "$(hostname -s)" = infra-notices-fo-gateway
systemctl is-enabled --quiet notice-s1-assessment.service
sudo -n systemctl restart notice-s1-assessment.service
ref=$(systemctl show -p InvocationID --value notice-s1-assessment.service)
test -n "$ref"
for i in $(seq 1 125); do
  if sudo -n journalctl --quiet _SYSTEMD_INVOCATION_ID="$ref" --no-pager | grep -Fq "Hosted assessment worker ready."; then
    echo "Evaluator worker re-registered."
    exit 0
  fi
  sleep 1
done
exit 1
"""
    print(ssh("w", command, timeout=145))


def backfill(ssh):
    endpoint = ORIGIN + "/api/s1-control"
    with urlopen(endpoint + "?scenario=approval", timeout=15) as response:
        trial = json.load(response).get("trial")
    if not trial or trial["phase"] != "complete" or (trial.get("db_started_at") and trial["result"].get("verified_at")):
        print("No completed S1 timeline needs backfill.")
        return
    run_id, execution_id = trial["id"], trial["result"]["execution_id"]
    if not re.fullmatch(r"[0-9a-f]{16}", run_id) or not re.fullmatch(r"[0-9a-f]{32}", execution_id):
        raise ValueError("Unexpected completed trial identifiers.")
    query = (
        "import json, sqlite3, sys; from pathlib import Path; "
        "lab=Path.home()/'.notice-s1-hosted'/'approval-runs'/sys.argv[1]; "
        "result=json.loads((lab/'result.json').read_text()); "
        "db=sqlite3.connect((lab/'approvals.sqlite3').as_uri()+'?mode=ro',uri=True); "
        "row=db.execute('SELECT command_at,verified_at FROM recovery_executions "
        "WHERE execution_id=? AND command_status=? AND verification_status=?', "
        "(sys.argv[2],'succeeded','verified')).fetchone(); "
        "assert result['starts']==1 and result['execution_id']==sys.argv[2] and row; "
        "print(json.dumps({'db_started_at':row[0],'verified_at':row[1],'duplicate_starts':0}))"
    )
    recorded = json.loads(ssh("w", "python3 -B -c " + shlex.quote(query) + f" {run_id} {execution_id}", timeout=20))
    payload = {"op": "approval-time-backfill", "id": run_id, "execution_id": execution_id, **recorded}
    token = SECRET.read_text(encoding="ascii").strip()
    request = Request(endpoint, method="POST", data=json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(request, timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("Timeline backfill was not accepted.")
    print("Published the latest completed S1 execution timestamps from its SQLite ledger.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "activate", "backfill"))
    args = parser.parse_args()
    ssh, _ = with_hosts()
    {"stage": stage, "activate": activate, "backfill": backfill}[args.action](ssh)
