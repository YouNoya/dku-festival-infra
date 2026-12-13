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


def configure_bot(conn):
    """Optional bot credential for editing cards even without a Slack click."""
    from urllib.request import urlopen
    if not sys.stdin.isatty():
        raise SystemExit("대화형 PowerShell에서 실행하세요.")
    token=getpass.getpass("Bot User OAuth Token (xoxb- 또는 xoxe.xoxb-, 숨김): ").strip()
    if not re.fullmatch(r"(?:xoxe\.)?xoxb-[A-Za-z0-9_.-]{15,}",token):
        raise SystemExit("OAuth & Permissions 페이지의 Bot User OAuth Token을 확인하세요.")
    data={"token":token}
    if token.startswith("xoxe."):
        data["refresh"]=getpass.getpass("Bot Refresh Token (숨김): ").strip()
        if not re.fullmatch(r"xoxe-[A-Za-z0-9_.-]{12,}",data["refresh"]):
            raise SystemExit("봇 갱신 토큰을 확인하세요.")
    url="https://dku-festival-review-2026.vercel.app/api/s1-control?scenario=approval"
    if json.load(urlopen(url,timeout=10))["status"]=="busy":
        raise SystemExit("공개 시험이 끝난 후 다시 실행하세요.")
    status=json.loads(call(conn,"sudo -n python3 -I -B -c "+shlex.quote(RPC)+" status"))
    if any(r["state"] in ("pending","delivering","submitting","decided") or
           (r["state"]=="released" and r["demo"]!=1) for r in status["recent"]):
        raise SystemExit("진행 중인 승인이 끝난 후 다시 실행하세요.")
    program="""
import http.client,json,sys,os,tempfile,pathlib
os.umask(0o077)
root=pathlib.Path('/etc/notice-guardian')
assert root.resolve()==root and root.stat().st_uid==0
data=json.load(sys.stdin)
cfg=json.loads((root/'socket.json').read_text())
client=http.client.HTTPSConnection('slack.com',timeout=8)
client.request('POST','/api/auth.test',b'',{'Authorization':'Bearer '+data['token']})
response=client.getresponse()
scopes=response.getheader('X-OAuth-Scopes','').replace(' ','').split(',')
auth=json.loads(response.read(65536))
client.close()
if not auth.get('ok') or not auth.get('bot_id') or auth.get('team_id')!=cfg['team']:
    print('invalid_bot')
elif 'chat:write' not in scopes:
    print('missing_scope')
elif 'refresh' in data and not (cfg.get('client_id') and cfg.get('client_secret')):
    print('missing_rotation_config')
else:
    with tempfile.NamedTemporaryFile('w',dir=root,delete=False) as f:
        json.dump(data,f)
    os.replace(f.name,root/'bot.json')
    print('ok')
"""
    check=call(conn,"sudo -n python3 -I -B -c "+shlex.quote(program),json.dumps(data).encode())
    if check!="ok":
        raise SystemExit("봇 설정 확인 실패. 워크스페이스, chat:write, 갱신 설정을 확인하세요. "+check)
    call(conn,"sudo -n install -d -m 755 /etc/systemd/system/notice-slack.service.d && "
         "sudo -n tee /etc/systemd/system/notice-slack.service.d/bot.conf >/dev/null",
         b"[Service]\nLoadCredential=bot.json:/etc/notice-guardian/bot.json\n")
    install(conn)
    print("봇 연결 설정 완료. status의 bot_cards를 확인하세요.")


def link_public(conn):
    """Transfer only a domain-separated S1 signing key over verified SSH."""
    import notice_failover as lab
    from urllib.request import urlopen
    origin="https://dku-festival-review-2026.vercel.app/api/s1-control?scenario=approval"
    if json.load(urlopen(origin,timeout=10))["status"]=="busy":
        raise RuntimeError("Wait for the public trial to finish.")
    receiver=json.loads(call(conn,"sudo -n python3 -I -B -c "+shlex.quote(RPC)+" status"))
    if not receiver["connected"] or any(r["state"] in ("pending","decided","delivering","submitting")
            or (r["state"]=="released" and r["demo"]!=1) for r in receiver["recent"]):
        raise RuntimeError("Wait for an idle, connected Slack receiver.")
    derive="""
from pathlib import Path
import hmac,json,re,time,subprocess
unit="notice-s1-assessment.service"
subprocess.run(["systemctl","is-active","--quiet",unit],check=True)
cmd=subprocess.check_output(["systemctl","show","-p","ExecStart",unit],text=True)
until=int(re.search(r"--until ([0-9]+)",cmd)[1])
assert time.time()<until<time.time()+33*86400
secret=Path("token").read_bytes().strip()
assert len(secret)==64
print(json.dumps(dict(key=hmac.digest(secret,b'public-s1-slack-v1','sha256').hex(),until=until)))
"""
    derived=lab.remote("gateway",lab.nodes(),'set -eu; test "$(hostname -s)" = infra-notices-fo-gateway; '
        'cd "$HOME/.notice-s1-hosted"; python3 -I -B -', payload=derive.encode())
    store="""
import json,sys,os,pathlib,tempfile,re
os.umask(0o077)
data=json.load(sys.stdin)
assert re.fullmatch(r"[a-f0-9]{64}",data['key'])
folder=pathlib.Path('/etc/notice-guardian')
assert folder.resolve()==folder and folder.stat().st_uid==0
with tempfile.NamedTemporaryFile('w',dir=folder,delete=False) as f:
    json.dump(data,f)
os.replace(f.name,folder/'public-s1')
"""
    call(conn,"sudo -n python3 -I -B -c "+shlex.quote(store),derived.encode())
    call(conn,"sudo -n install -d -m 755 /etc/systemd/system/notice-slack.service.d && "
         "sudo -n tee /etc/systemd/system/notice-slack.service.d/public-s1.conf >/dev/null",
         b"[Service]\nLoadCredential=public-s1:/etc/notice-guardian/public-s1\n")
    install(conn)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["configure-bot","link-public","configure","install","status","test","disable"])
    action=p.parse_args().action
    conn=ssh_args()
    if action=="configure-bot":
        return configure_bot(conn)
    if action=="link-public":
        return link_public(conn)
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
