"""Private operator setup. Secrets go directly from hidden prompts to root-only VM credentials."""
import argparse
import getpass
import json
import re
import shlex
import sys
from urllib.parse import urlsplit

from notice_guardian_ops import ssh_args, call, ROOT

UNIT = "notice-slack.service"
DIR = "/opt/notice-slack"
CONFIG = "/etc/notice-guardian/socket.json"
RPC = """import socket,json,sys
s=socket.socket(socket.AF_UNIX)
s.settimeout(6)
s.connect('/run/notice-slack/gate.sock')
s.sendall(json.dumps({'op':sys.argv[1]}).encode()+b'\\n')
print(s.makefile().readline())
"""


def configure(conn):
    if not sys.stdin.isatty():
        raise SystemExit("대화형 PowerShell에서 실행하세요.")
    url = urlsplit(getpass.getpass("1/3 Slack infra-alerts 채널의 브라우저 주소 (숨김): ").strip())
    match = re.fullmatch(r"/client/(T[A-Z0-9]{7,})/([CG][A-Z0-9]{7,})(?:/.*)?", url.path)
    if not match or url.hostname != "app.slack.com" or url.scheme != "https":
        raise SystemExit("브라우저에서 해당 채널을 열고 주소 표시줄 전체를 복사하세요.")
    member = getpass.getpass("2/3 본인 Slack 멤버 ID (숨김): ").strip()
    if not re.fullmatch("[UW][A-Z0-9]{7,}", member):
        raise SystemExit("본인 프로필의 멤버 ID를 확인하세요.")
    token = getpass.getpass("3/3 App-Level Access Token (xapp- 또는 xoxe.xapp-) (숨김): ").strip()
    app = re.fullmatch(r"(?:xoxe\.)?xapp-[0-9]+-(A[A-Z0-9]{7,})-[A-Za-z0-9_.-]{12,}",token)
    if not re.fullmatch(r"(?:xoxe\.)?xapp-[A-Za-z0-9_.-]{15,}",token):
        raise SystemExit("앱 수준 토큰 형식을 확인하세요.")
    app_id=app[1] if app else getpass.getpass("App ID (Basic Information, 숨김): ").strip()
    if not re.fullmatch(r"A[A-Z0-9]{7,}",app_id):
        raise SystemExit("App ID를 확인하세요.")
    data = dict(team=match[1],channel=match[2],owner=member,token=token,app=app_id)
    if token.startswith("xoxe."):
        data["refresh"]=getpass.getpass("Refresh Token (숨김): ").strip()
        data["client_id"]=getpass.getpass("Basic Information의 Client ID (숨김): ").strip()
        data["client_secret"]=getpass.getpass("Basic Information의 Client Secret (숨김): ").strip()
        if not re.fullmatch(r"xoxe-[A-Za-z0-9_.-]{12,}",data["refresh"]) or not re.fullmatch(
                r"\d+\.\d+",data["client_id"]) or not re.fullmatch("[A-Za-z0-9_-]{15,}",data["client_secret"]):
            raise SystemExit("회전 설정 값의 형식을 확인하세요.")
    program = """
import json,sys,os,tempfile,pathlib
os.umask(0o077)
p=pathlib.Path('/etc/notice-guardian/socket.json')
assert p.parent.resolve()==p.parent and p.parent.stat().st_uid==0
assert (p.parent/'slack').is_file()
cfg=json.load(sys.stdin)
with tempfile.NamedTemporaryFile('w',dir=p.parent,delete=False) as f:
    json.dump(cfg,f)
os.replace(f.name,p)
"""
    call(conn,"sudo -n python3 -I -B -c "+shlex.quote(program),json.dumps(data).encode())
    if call(conn,"test -f /etc/systemd/system/"+UNIT+" && echo yes || echo no")=="yes":
        call(conn,"sudo -n systemctl enable "+UNIT+" && sudo -n systemctl restart "+UNIT)
    print("승인용 설정 저장 완료. 실제 연결과 버튼 동작은 status와 test에서 확인하세요.")


def install(conn):
    files = {DIR+"/notice_slack_gate.py":"scripts/notice_slack_gate.py",
             "/etc/systemd/system/"+UNIT:"deploy/"+UNIT}
    setup = """
import json,sys,pathlib
for name,text in json.load(sys.stdin).items():
    p=pathlib.Path(name)
    assert p.parent.resolve()==p.parent and p.parent.stat().st_uid==0
    if p.suffix=='.py': compile(text,name,'exec')
    t=p.with_suffix('.new')
    with t.open('x') as f:f.write(text)
    t.chmod(0o644)
    t.replace(p)
"""
    call(conn,"sudo -n python3 -I -B -c "+shlex.quote(setup),
         json.dumps({p:(ROOT/k).read_text(encoding="utf8") for p,k in files.items()}).encode())
    call(conn,"sudo -n systemd-analyze verify /etc/systemd/system/"+UNIT+" && sudo -n systemctl daemon-reload")
    if call(conn,"sudo -n test -s "+CONFIG+" && echo ready || echo pending")=="ready":
        call(conn,"sudo -n systemctl enable "+UNIT+" && sudo -n systemctl restart "+UNIT)
        print("승인 서비스 설치 및 시작 요청 완료")
    else:
        print("프로그램 설치 완료. configure 실행 대기 중")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["configure","install","status","test","disable"])
    action=p.parse_args().action
    conn=ssh_args()
    if action=="configure":
        return configure(conn)
    if action=="install":
        return install(conn)
    if action=="disable":
        call(conn,"sudo -n systemctl disable --now "+UNIT)
        print("Slack 승인 수신 중지. 기존 감시와 알림은 유지됩니다.")
        return
    if call(conn,"systemctl is-active "+UNIT+" || true")!="active":
        raise SystemExit("승인 서비스가 실행 중이지 않습니다. 설치 및 설정을 확인하세요.")
    print(call(conn,"sudo -n python3 -I -B -c "+shlex.quote(RPC)+" "+action))


if __name__=="__main__":
    main()
