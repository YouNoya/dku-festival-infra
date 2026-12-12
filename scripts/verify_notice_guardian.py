"""Exactly one graceful outage with a prearmed independent VM recovery timer."""
from datetime import datetime, timezone
import json
import time
import shlex
from uuid import uuid4

from deploy_notice_vm import ROOT, ssh_args
from execute_notice_recovery import START_LOCK
from measure_notice_db_drill import prepare_services, timer_probe, journal
from notice_guardian_ops import CONTROL, UNIT, alerts, call, installed, status
from verify_notice_recovery import disarm_fallback, FALLBACK_SECONDS


def schedule(conn, unit, db):
    fallback = """
set -eu
if [ "$(docker inspect -f '{{.State.Status}}' "$1")" = exited ]; then
    echo NOTICE_FALLBACK_START
    docker start "$1" >/dev/null
    echo NOTICE_FALLBACK_RETURNED
fi
"""
    script = f"""
set -eu
event() {{ printf 'NOTICE_DRILL %s %s\\n' "$1" "$(date +%s.%N)"; }}
test "$(hostname -s)" = infra-notices-vm
test ! -e /run/notice-guardian-drill.json
systemctl is-active --quiet {UNIT}
{CONTROL} check
test "$(docker inspect -f '{{{{.State.Status}}}}' {db})" = running
systemd-run --quiet --expand-environment=no --unit={unit}-fallback --on-active={FALLBACK_SECONDS}s \
 --timer-property=AccuracySec=1s /usr/bin/flock -w 12 {START_LOCK} /bin/sh -c {shlex.quote(fallback)} sh {db}
systemctl is-active --quiet {unit}-fallback.timer
event fallback_armed
event db_stop_requested
docker stop --time 10 {db} >/dev/null
test "$(docker inspect -f '{{{{.State.Status}}}}:{{{{.State.ExitCode}}}}' {db})" = exited:0
event db_stopped
{CONTROL} arm --run {unit}
event authorized_clean_exit
"""
    call(conn, f"sudo -n systemd-run --quiet --expand-environment=no --no-block --unit={unit} "
               f"--property=RuntimeMaxSec=35s /usr/bin/flock -n {START_LOCK} /bin/sh -c {shlex.quote(script)}")


def main():
    conn = ssh_args()
    installed(conn)
    ids, _ = prepare_services(conn)
    unit = "notice-unattended-"+uuid4().hex[:12]
    if not timer_probe(conn, unit):
        raise RuntimeError("Independent VM timer unavailable")
    before = status(conn)
    if before["active"] != "active" or before["boot"] != "enabled":
        raise RuntimeError("Guardian is not active and enabled")
    call(conn, CONTROL+" check")
    key = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = ROOT/"evidence"/"notice-service-vm"/"unattended"/key
    folder.mkdir(parents=True)
    result = dict(run=unit, before=before, timer_probe=True, timeout_s=FALLBACK_SECONDS,
                  clock="VM UTC", expected_exit="authorized one-time clean stop (0)",
                  version="0.2.0", pool_size=4, verified=False)
    def save():
        (folder/"verification.json").write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n",
                                                encoding="utf8")
    save()
    print("Preflight passed. One supervised stop, independent timer, no client DB start.", flush=True)
    deadline = time.monotonic()+FALLBACK_SECONDS+75
    schedule(conn, unit, ids["db"])
    while time.monotonic()<deadline:
        time.sleep(4)
        try:
            marks = journal(conn, unit)
            result["timeline"] = marks
            events = alerts(conn)
            current = [e for e in events if e.get("drill")==unit]
            if not current:
                current = [e for e in events if e["kind"]=="incident" and
                           marks.get("db_stop_requested","~") <= e["at"]]
            if current:
                result["events"] = [e for e in events if e["incident"]==current[0]["incident"]]
            save()
            if "db_stopped" in marks and current and current[-1]["kind"]=="recovered":
                break
            if time.monotonic()>deadline-55 and "db_stop_requested" in marks:
                if status(conn)["streaming"]:
                    break
        except (OSError, RuntimeError, ValueError):
            result["poll_error"] = True
    final = status(conn)
    result["after"] = final
    save()
    after_ids, _ = prepare_services(conn)
    if not final["streaming"] or ids != after_ids or any(row["status"]!=200 for row in final["sample"].values()):
        raise RuntimeError("Final service verification failed. Inspect VM and timer. Do not repeat.")
    result["same_containers"] = True
    result["fallback_state"] = disarm_fallback(conn, unit)
    audit = call(conn, f"sudo -n journalctl -q -u {unit}-fallback.service --no-pager -o cat")
    result["fallback_calls"] = audit.splitlines().count("NOTICE_FALLBACK_START")
    result["fallback_returns"] = audit.splitlines().count("NOTICE_FALLBACK_RETURNED")
    events = result.get("events", [])
    result["guardian_calls"] = sum(e["kind"]=="dispatch" for e in events)
    if events:
        lines = call(conn, "sudo -n journalctl -q --no-pager -o cat -u "+UNIT+" -n 100")
        result["journal_dispatches"] = sum(events[0]["incident"] in l and '"kind": "dispatch"' in l
                                           for l in lines.splitlines())
    call(conn, "sudo -n python3 -I -c "+shlex.quote(
        "import pathlib,json;p=pathlib.Path('/run/notice-guardian-drill.json');"
        f"p.exists() and json.loads(p.read_text())['run']=='{unit}' and p.unlink()"))
    order = [e["kind"] for e in events]
    result["verified"] = (order==["incident","dispatch","started","recovered"] and
                          result.get("journal_dispatches")==1 and result["fallback_calls"]==0 and
                          "authorized_clean_exit" in result.get("timeline",{}) and
                          events[-1]["detail_matches"] and events[-1]["streaming"])
    save()
    print("events",order,"guardian",result["guardian_calls"],"timer",result["fallback_calls"],
          "verified",result["verified"],folder.relative_to(ROOT))
    if not result["verified"]:
        raise RuntimeError("Automatic recovery not confirmed. Do not repeat.")


if __name__ == "__main__":
    main()
