"""Operator commands for the private VM guardian. SSH host is taken from the service state."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

from deploy_notice_vm import ROOT, ssh_args
from notice_guardian import HOST, WEBHOOK

UNIT = "notice-guardian.service"
SCRIPT = "/opt/notice-guardian/notice_guardian.py"
CONTROL = "sudo -n /usr/bin/python3 -I -B " + SCRIPT
FILES = {"scripts/notice_guardian_slack.py": "/opt/notice-guardian/notice_guardian_slack.py",
         "scripts/notice_guardian.py": SCRIPT, "scripts/diagnose_notice.py": "/opt/notice-guardian/diagnose_notice.py",
         "deploy/"+UNIT: "/etc/systemd/system/"+UNIT}


def call(conn, cmd, data=None, timeout=24):
    ssh, host = conn
    command = 'set -eu; test "$(hostname -s)" = '+HOST+'; '+cmd
    p = subprocess.run([*ssh, host, command], input=data, capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError("SSH or fixed VM check failed (exit %s)" % p.returncode)
    return p.stdout.decode().strip()


def files():
    return {dest: (ROOT / src).read_text(encoding="utf8") for src, dest in FILES.items()}


def install(conn):
    source = files()
    # Constant filenames. No environment files, data, or Docker settings are transferred.
    setup = """
import os,json,sys,pathlib
data=json.load(sys.stdin)
for name in ['/etc/notice-guardian','/opt/notice-guardian','/var/lib/notice-guardian']:
    path=pathlib.Path(name)
    path.mkdir(mode=0o700,exist_ok=True)
    assert path.resolve()==path and path.stat().st_uid==0
    path.chmod(0o700)
for name,text in data.items():
    path=pathlib.Path(name)
    if path.suffix=='.py':compile(text,name,'exec')
    tmp=path.with_suffix('.new')
    with tmp.open('x',encoding='utf8') as f:f.write(text)
    tmp.chmod(0o644)
    tmp.replace(path)
"""
    call(conn, "sudo -n python3 -I -B -c "+shlex.quote(setup), json.dumps(source).encode())
    call(conn, "sudo -n systemd-analyze verify /etc/systemd/system/"+UNIT+
         " && sudo -n systemctl daemon-reload && sudo -n systemctl enable "+UNIT+
         " && sudo -n systemctl restart "+UNIT)
    installed(conn)


def installed(conn):
    expected = [hashlib.sha256(t.encode()).hexdigest() for t in files().values()]
    actual = call(conn, "systemctl is-enabled --quiet "+UNIT+" && systemctl is-active --quiet "+UNIT+
                  " && sudo -n sha256sum "+" ".join(FILES.values()))
    if [line.split()[0] for line in actual.splitlines()] != expected:
        raise RuntimeError("Installed guardian differs from the checked files.")


def status(conn):
    data = json.loads(call(conn, CONTROL+" status"))
    data["active"] = call(conn, "systemctl is-active "+UNIT+" || true")
    data["boot"] = call(conn, "systemctl is-enabled "+UNIT+" || true")
    return data


def alerts(conn):
    return json.loads(call(conn, CONTROL+" alerts"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "status", "alerts", "pause", "enable",
                                            "set-slack", "remove-slack"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    conn = ssh_args()
    if args.command == "install":
        install(conn)
    elif args.command == "set-slack":
        if not sys.stdin.isatty():
            raise RuntimeError("Use an interactive terminal.")
        hook = getpass.getpass("Private Slack incoming webhook (hidden): ").strip()
        if not WEBHOOK.fullmatch(hook):
            raise ValueError("Invalid Slack incoming webhook")
        call(conn, CONTROL+" slack", (hook+"\n").encode())
        print("연결 확인 알림을 대기열에 등록했습니다. alerts에서 sent 여부를 확인하세요.")
        return
    elif args.command in ("pause", "enable", "remove-slack"):
        call(conn, CONTROL+" "+args.command)
    if args.command == "alerts":
        rows = alerts(conn)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            if not rows:
                print("저장된 알림이 없습니다.")
            for r in rows:
                print(r["at"], r["label"], r["incident"], r.get("reason",""), "Slack="+r["slack"])
        return
    print(json.dumps(status(conn), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
