"""One real Slack integration drill. Only an ephemeral Compose project can be stopped."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time


def require(ok, stage):
    if not ok:
        raise RuntimeError(stage)


def run(*args, data=None, env=None, timeout=20):
    return subprocess.run(args, input=data, capture_output=True, text=True, env=env,
                          check=True, timeout=timeout).stdout.strip()


def wait_for(check, seconds=35):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if check():
            return
        time.sleep(1)
    raise TimeoutError()


def spec():
    # No inherited Compose files, host volumes, public ports or production credentials.
    pg = {"image": "postgres:17.11", "mem_limit": "240m", "pull_policy": "never"}
    api = {"image": "infra-notices-api", "mem_limit": "256m", "pull_policy": "never",
           "ports": ["127.0.0.1::8000"],
           "environment": dict(PGHOST="db", PGUSER="notices", PGDATABASE="notices",
                               PGPASSWORD="${TRIAL_SECRET}", NOTICES_DB_POOL_SIZE="4"),
           "healthcheck": {"test": ["CMD", "python", "-c",
                                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live',timeout=2)"],
                           "interval": "3s", "timeout": "3s", "retries": 8}}
    db = dict(pg, environment=dict(POSTGRES_PASSWORD="${TRIAL_SECRET}", POSTGRES_USER="notices",
                                   POSTGRES_DB="notices"),
              volumes=["notices_data:/var/lib/postgresql/data"],
              healthcheck={"test": ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "notices", "-d", "notices"],
                           "interval": "2s", "timeout": "2s", "retries": 15})
    replica = dict(pg, user="postgres", environment={"PGPASSWORD": "${TRIAL_REPL}"},
                   entrypoint=["/bin/sh", "-ec"],
                   command=["pg_basebackup -h db -U festival_public_repl -w -R -X stream -D /tmp/standby "
                            "&& exec postgres -D /tmp/standby"])
    return {"services": dict(api=api, db=db, replica=replica), "volumes": {"notices_data": {}}}


def isolated(g, folder, report, original):
    name = folder.name
    approval=report["approval_required"]
    prefix="notice-approve-" if approval else "notice-slack-"
    require(re.fullmatch(prefix+"[0-9a-f]{12}", name) and folder.parent == Path("/run"), "scope")
    env = dict(PATH=os.defpath+":/usr/bin", TRIAL_SECRET=secrets.token_hex(24), TRIAL_REPL=secrets.token_hex(24))

    def compose(*args):
        return run("docker", "compose", "-p", name, "-f", "-", *args, data=json.dumps(spec()), env=env, timeout=45)

    def empty():
        return all(not g.docker(*args, "--filter", "label=com.docker.compose.project="+name)
                   for args in [("ps","-aq"), ("volume","ls","-q"), ("network","ls","-q")])

    g.PROJECT, g.STATE, g.ARM, g.LOCK = name, folder, folder/"armed.json", str(folder/"start.lock")
    # The regular guardian continues unchanged in a separate process. Only webhook and pause flag are shared.
    require(empty() and not (folder/"guard.sqlite3").exists(), "namespace")
    if approval:
        require(g.gate.request("status","").get("connected") and g.ARM.parent==folder,"slack_connection")
    c = g.open_db()
    unit = name+"-fallback"
    armed = False
    try:
        report["stage"] = "create_db"
        compose("up","-d","--wait","--wait-timeout","30","db")
        db = name+"-db-1"
        require(not g.docker("port",db), "db_exposed")
        report["stage"] = "schema"
        g.docker("exec","-u","postgres",db,"sh","-ec",
                 """echo 'host replication festival_public_repl all scram-sha-256' >> "$PGDATA/pg_hba.conf" """)
        sql = (folder/"schema.sql").read_text()+"\nCREATE ROLE festival_public_repl LOGIN REPLICATION PASSWORD '"
        run("docker","exec","-i",db,"psql","-Xq","-v","ON_ERROR_STOP=1","-U","notices","-d","notices",
            data=sql+env["TRIAL_REPL"]+"';\nSELECT pg_reload_conf();\n")
        report["stage"] = "api_replica"
        compose("up","-d","--wait","--wait-timeout","30","api","replica")
        addr = g.docker("port", name+"-api-1", "8000/tcp")
        require(re.fullmatch(r"127\.0\.0\.1:[0-9]+", addr), "loopback")
        g.PORT = int(addr.split(":")[1])
        s = g.inspect()
        require(g.PORT != 18080 and g.health(s) and s["id"] != original["id"]
                and s["api_id"] != original["api_id"], "pair")
        for key in ("id","api_id"):
            require(g.docker("inspect","-f","{{.Image}}",s[key]) ==
                    g.docker("inspect","-f","{{.Image}}",original[key]), "image")
        report["stage"] = "replication"
        wait_for(lambda: g.replication(s))
        report["stage"] = "fixture"
        client = g.HTTPConnection("127.0.0.1",g.PORT,timeout=4)
        try:
            client.request("POST","/notices", json.dumps({"title":"Solid Cloud 배포 검증 (격리)", "body":"trial"}),
                           {"Content-Type":"application/json"})
            require(client.getresponse().status == 201, "fixture")
        finally:
            client.close()
        if approval:
            require(g.gate.isolated(g) and g.gate.request("status","").get("connected"),"scope_or_connection")
        guard = g.Guard(c)
        guard.tick()
        g.preflight(c)
        report.update(before=g.public_state(s), version=g.fetch("/version")[1], fixture_http=201,
                      images_match=True, streaming_before=True, db_port_published=False, stage="timer")
        fallback = """set -eu
if [ "$(docker inspect -f '{{.State.Status}}' "$1")" = exited ]; then
    echo NOTICE_FALLBACK_START
    docker start "$1" >/dev/null
fi"""
        fallback_s=125 if approval else 60
        report["fallback_seconds"]=fallback_s
        run("systemd-run","--quiet","--expand-environment=no","--unit="+unit,f"--on-active={fallback_s}s",
            "--timer-property=AccuracySec=1s","/usr/bin/flock","-w","12",g.LOCK,"/bin/sh","-c",fallback,"sh",s["id"])
        armed = True
        run("systemctl","is-active","--quiet",unit+".timer")
        report.update(timer_active=True,stage="stop")
        require(g.inspect()==s and not g.held() and g.health(s), "changed")
        since = int(time.time())
        report["stop_requested"] = g.stamp()
        run("docker","stop","--time","10",s["id"])
        off = g.inspect()
        require(g.same_pair(s,off) and off["state"]=="exited" and off["code"]==0, "clean_stop")
        report.update(stopped=g.stamp(), state_after_stop=g.public_state(off),stage="monitor")
        with g.ARM.open("x") as fp:
            json.dump(dict(run=name,id=off["id"],started=off["started"],finished=off["finished"]),fp)
        g.Thread(target=g.notifier,daemon=True).start()
        report["samples"]=[]
        trial_key=None
        until = time.monotonic()+fallback_s+32
        while time.monotonic()<until:
            began = time.monotonic()
            interval = guard.tick()
            report["samples"].append(guard.history[-1])
            if approval and not trial_key and guard.issue and guard.issue.get("gate"):
                trial_key=guard.issue["key"]
                (folder/"ticket").write_text(trial_key[:8]+" "+g.stamp(guard.issue["gate"]["deadline"]))
            if approval and guard.issue and not guard.issue.get("gate") and not trial_key:
                (folder/"blocked").touch()
            if c.execute("SELECT 1 FROM events WHERE kind='recovered'").fetchone():
                break
            time.sleep(max(.02,interval-(time.monotonic()-began)))
        report["stage"]="verify"
        if approval and trial_key:
            report["slack_decision"]=g.gate.request("trial_info",trial_key)
            if report["slack_decision"]["state"]=="consumed":
                report["repeat_claim"]=g.gate.rpc("trial_take",trial_key)
        now = g.inspect()
        report.update(after=g.public_state(now), same_containers=bool(g.same_pair(s,now)),
                      detail_matches=bool(guard.expected and g.customer_check()==guard.expected),
                      streaming_after=g.health(now) and g.replication(now), final_http=g.probe())
        if g.health(now):
            if run_timer_active(unit):
                run("systemctl","stop",unit+".timer")
            armed = False
        report["stage"]="delivery"
        wait_for(lambda: not c.execute("SELECT 1 FROM events WHERE delivery='queued'").fetchone(), 42)
        time.sleep(1.1)
        actions = g.docker("events","--since",str(since),"--until",str(int(time.time())),
                           "--filter","container="+s["id"],"--format","{{.Action}} {{.TimeNano}}").splitlines()
        changes=[line.split() for line in actions if line.startswith(("die ","start "))]
        report["docker_events"]=[dict(action=a,at=g.stamp(int(t)/1e9)) for a,t in changes]
        report["docker_starts"]=sum(a=="start" for a,_ in changes)
        report["docker_exits"]=sum(a=="die" for a,_ in changes)
        report["stage"]="finished"
    finally:
        if armed and "stop_requested" in report:
            # Preserve independent recovery even if the monitor failed.
            time.sleep(max(0, fallback_s+15-(time.time()-g.epoch(report["stop_requested"]))))
        if armed and run_timer_active(unit):
            run("systemctl","stop",unit+".timer")
        report["fallback_calls"]=run("journalctl","-q","-u",unit+".service","--no-pager","-o","cat").splitlines().count("NOTICE_FALLBACK_START")
        report["events"]=[dict(json.loads(r["payload"]),delivery=r["delivery"],tries=r["tries"])
                          for r in c.execute("SELECT * FROM events ORDER BY seq")]
        report["claims"]=c.execute("SELECT count(*) FROM starts").fetchone()[0]
        c.close()
        compose("down","--volumes","--timeout","8")
        report["cleaned"]=empty()


def run_timer_active(unit):
    return subprocess.run(["systemctl","is-active","--quiet",unit+".timer"]).returncode==0


def vm():
    os.umask(0o077)
    folder=Path(__file__).resolve().parent
    require(folder.parent==Path("/run") and folder.stat().st_uid==0 and os.geteuid()==0, "root")
    sys.path.insert(0,"/opt/notice-guardian")
    import notice_guardian as g
    require(g.socket.gethostname().split(".")[0]==g.HOST,"target")
    report=dict(approval_required=sys.argv[1]=="--vm-approval",stage="preflight", scope="isolated_compose", clock="VM UTC", at=g.stamp())
    original = None
    try:
        lock = folder/"once"
        lock.touch(exist_ok=False)
        original=g.inspect()
        expected=g.customer_check()
        require(g.finish_check(original,expected) and g.healthy(g.probe()) and g.disk_safe() and
                not g.held() and (g.CONFIG/"slack").is_file(), "preflight")
        free=int(re.search(r"MemAvailable:\s+(\d+)",Path("/proc/meminfo").read_text())[1])
        require(free>930*1024, "memory")
        report["production_before"]=g.public_state(original)
        isolated(g,folder,report,original)
    except Exception as exc:
        report["error"]=type(exc).__name__
        if isinstance(exc,subprocess.CalledProcessError):
            report["exit_code"]=exc.returncode
            report["tool"]=Path(exc.cmd[0]).name
            # Fixed diagnostic labels only. Never record process output or environment.
            report["hints"]=[k for k in ("unhealthy","invalid","denied","port","not found","exited",
                            "authentication","not running","permission","timeout","SQL","ERROR","refused")
                            if k.lower() in (exc.stderr or "").lower()]
    finally:
        g.PROJECT,g.PORT="infra-notices",18080
        try:
            prod=g.inspect()
            report["production_after"]=g.public_state(prod)
            report["production_unchanged"]=bool(original and g.same_pair(original,prod)
                and original["started"]==prod["started"] and g.finish_check(prod,expected) and g.healthy(g.probe()))
        except Exception:
            report["production_unchanged"]=False
        report["completed"]=g.stamp()
        tmp=folder/"result.tmp"
        tmp.write_text(json.dumps(report,ensure_ascii=False))
        tmp.replace(folder/"result.json")


def verified(r):
    events=r.get("events",[])
    expected=["incident","dispatch","started","recovered"]
    if r.get("approval_required"):
        expected[1:1]=["slack_requested","slack_approved"]
        d=r.get("slack_decision",{})
        if (d.get("state")!="consumed" or d.get("decision")!="approved" or d.get("demo")!=2
                or d.get("delivery")!="sent" or r.get("repeat_claim")!="consumed"):
            return False
    return (r.get("stage")=="finished" and "error" not in r and r["production_unchanged"]
            and r["cleaned"] and r["timer_active"] and r["same_containers"] and r["detail_matches"]
            and r["streaming_after"] and r["after"]["health"]=="healthy" and r["after"]["api"]
            and all(p["status"]==200 and not p["error"] for p in r["final_http"].values())
            and r["claims"]==r["docker_starts"]==r["docker_exits"]==1 and r["fallback_calls"]==0
            and [e["kind"] for e in events]==expected
            and len({e["incident"] for e in events})==1 and all(e["delivery"]=="sent" and e["drill"] for e in events))


def main():
    from notice_guardian_ops import ssh_args, installed, status, call, ROOT
    import shlex
    c=ssh_args()
    installed(c)
    s=status(c)
    require(s["active"]=="active" and s["streaming"] and not s["incident"]
            and not s["maintenance"] and s["slack_configured"], "preflight")
    approval="--approval" in sys.argv
    name=("notice-approve-" if approval else "notice-slack-")+secrets.token_hex(6)
    folder="/run/"+name
    dest=ROOT/"evidence"/"notice-service-vm"/("guardian-slack-approval" if approval else "guardian-slack")/name
    dest.mkdir(parents=True,exist_ok=False)
    print(name,"isolated trial. Base DB excluded.",flush=True)
    setup="""import json,sys,pathlib
d=pathlib.Path(sys.argv[1])
d.mkdir(mode=0o700)
code,schema=json.load(sys.stdin)
compile(code,'trial.py','exec')
(d/'trial.py').write_text(code)
(d/'schema.sql').write_text(schema)
"""
    code=Path(__file__).read_text(encoding="utf8")
    schema=(ROOT/"notice-api"/"schema.sql").read_text(encoding="utf8")
    call(c,"sudo -n python3 -I -B -c "+shlex.quote(setup)+" "+folder,
         json.dumps([code,schema]).encode())
    # systemd owns the trial, independent of the SSH connection. No automatic relaunch.
    mode="--vm-approval" if approval else "--vm"
    call(c,f"sudo -n systemd-run --quiet --no-block --unit={name} --working-directory={folder} "
           f"--property=RuntimeMaxSec=360s /usr/bin/python3 -I -B {folder}/trial.py {mode}")
    announced=False
    for _ in range(100):
        time.sleep(2 if not announced else 4)
        raw=call(c,f"if sudo -n test -f {folder}/result.json; then sudo -n cat {folder}/result.json; "
                   f"elif sudo -n test -f {folder}/ticket; then sudo -n cat {folder}/ticket; "
                   f"elif sudo -n test -f {folder}/blocked; then echo blocked; fi")
        if raw and not raw.startswith("{"):
            if not announced:
                print("Approval event / UTC deadline:",raw,flush=True)
                announced=True
            continue
        if raw:
            break
    else:
        raise TimeoutError(name+" inspect the existing run before doing anything else")
    result=json.loads(raw)
    result["webhook_verified"]=verified(result)
    (dest/"verification.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print({k:v for k,v in result.items() if k not in ("events","final_http","samples")})
    for e in result.get("events",[]):
        print(e["at"],e["incident"][:8],e["kind"],e["delivery"],e["tries"])
    if result.get("cleaned"):
        clean="""import sys,pathlib
d=pathlib.Path(sys.argv[1])
for name in ['once','schema.sql','trial.py','guard.sqlite3','guard.sqlite3-journal',
             'armed.json','start.lock','result.json','ticket','blocked']:
    (d/name).unlink(missing_ok=True)
d.rmdir()
"""
        call(c,"sudo -n python3 -I -B -c "+shlex.quote(clean)+" "+folder)
    require(result["webhook_verified"],"Review the existing evidence; do not repeat a completed stop.")


if __name__=="__main__":
    if sys.argv[1:] in (["--vm"],["--vm-approval"]):
        vm()
    elif sys.argv[1:] in (["--isolated"],["--isolated","--approval"]):
        main()
    else:
        raise SystemExit("Use --isolated [--approval] for one isolated DB outage and real Slack notifications.")
