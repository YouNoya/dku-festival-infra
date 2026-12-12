"""Compare two API connection pools against one disposable local PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ("/health/live","/health/ready","/notices?page=1&page_size=20")
VARIANTS = ("original","bounded")
API = "infra-notices-api"
CHANGE = "reconnect_timeout=5, "


def run(hold):
    project = "reconnect-" + uuid4().hex[:12]
    if os.environ.get("DOCKER_HOST") or subprocess.check_output(["docker","context","show"],text=True).strip() not in ("desktop-linux","default"):
        raise RuntimeError("Refusing nonlocal Docker context")
    if subprocess.check_output(["docker","info","--format","{{.Name}}"], text=True).strip() != "docker-desktop":
        raise RuntimeError("This comparison is for local Docker Desktop only")
    env = dict(os.environ, PGPASSWORD=secrets.token_hex(24))
    def compose(*args):
        result = subprocess.run(["docker","compose","-p",project,"-f","-",*args],env=env,
                                input=json.dumps(spec),text=True,capture_output=True,timeout=100)
        if result.returncode:
            raise RuntimeError("Isolated compose "+args[0]+" failed")
        return result.stdout.strip()

    spec={"services":{"db":{"image":"postgres:17.11","pull_policy":"never",
        "environment":{"POSTGRES_DB":"notices","POSTGRES_USER":"notices","POSTGRES_PASSWORD":"${PGPASSWORD}"},
        "volumes":["data:/var/lib/postgresql/data",
                   str(ROOT/"notice-api/schema.sql")+":/docker-entrypoint-initdb.d/01-notices.sql:ro"],
        "healthcheck":{"test":["CMD","pg_isready","-U","notices","-d","notices","-h","127.0.0.1"],
                       "interval":"1s","timeout":"2s","retries":30}}},
        "volumes":{"data":{}}}
    src=(ROOT/"notice-api/app.py").read_text(encoding="utf8")
    original=src.replace(CHANGE,"")
    hook="check=ConnectionPool.check_connection"
    assert original.count(hook)==1
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for kind in VARIANTS:
            f=Path(tmp)/(kind+".py")
            f.write_text(original if kind=="original" else original.replace(hook,CHANGE+hook),encoding="utf8")
            spec["services"][kind]=dict(image=API,pull_policy="never",ports=["127.0.0.1::8000"],
                 environment=dict(PGHOST="db",PGPASSWORD="${PGPASSWORD}",PGDATABASE="notices",
                                  PGUSER="notices",NOTICES_DB_POOL_SIZE="4",NOTICES_LIST_CACHE_SECONDS="0"),
                 volumes=[str(f)+":/app/app.py:ro",str(ROOT/"notice-api/festival")+":/app/festival:ro"],depends_on={"db":{"condition":"service_healthy"}})
        began=time.monotonic()
        now=lambda:round(time.monotonic()-began,3)
        report=dict(hold_s=hold,clock="monotonic seconds", observations=[], start_utc=datetime.now(timezone.utc).isoformat())
        ports={}
        def fetch(kind,path):
            c=HTTPConnection("127.0.0.1",ports[kind],timeout=4)
            try:
                c.request("GET",path)
                response=c.getresponse()
                body=json.loads(response.read())
                code=response.status
                if code==200 and path==ROUTES[2] and body["items"][0]["id"]!=1:
                    raise ValueError("wrong notice")
                if code==200 and path=="/notices/1" and body.get("id")!=1:
                    raise ValueError("wrong detail")
            except (OSError,ValueError):
                code=0
            finally:
                c.close()
            return dict(api=kind,route=path,at=now(),status=code)
        try:
            compose("up","--wait","--wait-timeout","45","-d")
            for kind in VARIANTS:
                ports[kind]=int(compose("port",kind,"8000").split(":")[-1])
            for _ in range(20):
                if all(fetch(k,"/health/ready")["status"]==200 for k in VARIANTS):
                    break
                time.sleep(.6)
            else:
                raise RuntimeError("Isolated APIs never became ready")
            c=HTTPConnection("127.0.0.1",ports["original"],timeout=4)
            c.request("POST","/notices",json.dumps({"title":"trial","body":"trial"}),{"Content-Type":"application/json"})
            assert c.getresponse().status==201
            c.close()
            assert all(fetch(k,r)["status"]==200 for k in VARIANTS for r in ROUTES)
            report["stop_request"]=now()
            compose("stop","db")
            report["stopped"]=now()
            def restart():
                time.sleep(hold)
                report["start_request"]=now()
                compose("start","db")
                report["start_return"]=now()
                for _ in range(30):
                    try:
                        if compose("exec","-T","db","psql","-U","notices","-d","notices","-Atc","select id from notices limit 1")=="1":
                            report["sql_confirmed"]=now()
                            return
                    except RuntimeError:
                        pass
                    time.sleep(.25)
                raise RuntimeError("DB query failed")
            with ThreadPoolExecutor(max_workers=7) as pool:
                starter=pool.submit(restart)
                streak=dict.fromkeys(VARIANTS,0)
                while now()-report["stopped"]<hold+80:
                    at=now()
                    replies=[pool.submit(fetch,k,r) for k in VARIANTS for r in ROUTES]
                    rows=[reply.result() for reply in replies]
                    report["observations"].extend(rows)
                    for k in VARIANTS:
                        codes=[r["status"] for r in rows if r["api"]==k]
                        streak[k]=streak[k]+1 if codes==[200,200,200] else 0
                    if min(streak.values())>=3:
                        break
                    time.sleep(max(0,1-(now()-at)))
                starter.result()
            for k in VARIANTS:
                logs=compose("logs","--timestamps","--no-color",k)
                failures=[line.split("|",1)[-1].strip().split()[0] for line in logs.splitlines() if 'error connecting in' in line]
                report[k+"_connect_errors_utc"]=[stamp for stamp in failures if 'T' in stamp and stamp.endswith("Z")]
                assert streak[k]>=3 and fetch(k,"/notices/1")["status"]==200
                seq=[r for r in report["observations"] if r["api"]==k and r["route"]==ROUTES[2]]
                assert sum(r["status"]==503 for r in seq)>=3
                first=next(r["at"] for r in seq if r["at"]>report["start_request"] and r["status"]==200)
                report[k]=dict(start_to_list_s=round(first-report["start_request"],3),
                               list_503=sum(r["status"]==503 for r in seq),
                               detail_matches=True)
        finally:
            compose("down","--volumes","--timeout","5")
    report['cleaned']=True
    out=ROOT/"evidence/notice-service-vm/pool-reconnect"/project
    out.mkdir(parents=True,exist_ok=False)
    (out/"verification.json").write_text(json.dumps(report,indent=2),encoding='utf8')
    print(project,{k:v for k,v in report.items() if k!="observations"})

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hold",type=int,choices=(36,54),default=36)
    run(parser.parse_args().hold)
