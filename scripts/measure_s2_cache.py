"""Bounded S2 comparison. Disposable Compose only; service traffic is loopback-only."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
LIST = "/notices?page=1&page_size=20"
ORDER = [0, 2, 2, 0, 0, 2]
RATE = 20
VERSION = "0.2.0"


def ensure(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def request(port, path=LIST, data=None):
    http = HTTPConnection("127.0.0.1", port, timeout=3)
    started = time.perf_counter()
    row = dict(at=utc(), status=None, id=None, cache=None, error=None)
    result = None
    try:
        http.request("POST" if data else "GET", path, json.dumps(data).encode() if data else None,
                     {"Content-Type": "application/json", "Connection": "close"})
        res = http.getresponse()
        row.update(status=res.status, id=res.getheader("X-Request-ID"), cache=res.getheader("X-Notice-Cache"))
        raw = res.read()
        row["bytes"] = len(raw)
        result = json.loads(raw)
    except (HTTPException, OSError, ValueError) as error:
        row["error"] = type(error).__name__
    finally:
        http.close()
    row["client_ms"] = round((time.perf_counter()-started)*1000, 3)
    return row, result


def checked(port, path=LIST, data=None, cache=None):
    row, result = request(port, path, data)
    ensure(row["status"] == (201 if data else 200) and not row["error"], "preflight HTTP")
    ensure(cache is None or row["cache"] == cache, "wrong cache state")
    return result


def timed(port, expected, seconds):
    def sample(slot):
        row, data = request(port)
        row.update(slot=slot, valid=(data == expected))
        return row

    rows = []
    start = time.monotonic()
    pending = set()
    with ThreadPoolExecutor(max_workers=8) as workers:
        for slot in range(seconds * RATE):
            due = start + slot / RATE
            time.sleep(max(0, due-time.monotonic()))
            done, pending = wait(pending, timeout=0) if pending else (set(), set())
            rows.extend(f.result() for f in done)
            ensure(len(pending) < 8 and time.monotonic()-due < .15, "slow generator; stop")
            if done:
                ensure(all(x.result()["valid"] and x.result()["status"] == 200 for x in done),
                       "failed sample; stop")
            pending.add(workers.submit(sample, slot))
        rows.extend(f.result() for f in pending)
    elapsed = max(seconds, time.monotonic()-start)
    time.sleep(max(0, seconds-(time.monotonic()-start)))
    return sorted(rows, key=lambda r:r["slot"]), round(elapsed, 4)


def run(out, cloud, smoke):
    if cloud:
        ensure(socket.gethostname().split(".")[0] == "infra-notices-fo-gateway", "wrong VM")
    docker = (["sudo","-n","--preserve-env=NOTICES_DB_PASSWORD,NOTICES_DB_POOL_SIZE,NOTICES_LIST_CACHE_SECONDS"]
              if cloud else []) + ["docker"]
    tag = "notice-s1-evaluator-api:local" if cloud else "infra-notices-api:latest"
    project = "s2cache" + secrets.token_hex(8)
    env = dict(os.environ, NOTICES_DB_PASSWORD=secrets.token_hex(24), NOTICES_DB_POOL_SIZE="4",
               NOTICES_LIST_CACHE_SECONDS="0")
    env.pop("COMPOSE_FILE", None)
    env.pop("COMPOSE_ENV_FILES", None)
    def command(*args, timeout=55):
        p = subprocess.run([*docker, *args], env=env, capture_output=True, timeout=timeout)
        ensure(p.returncode == 0, "Docker operation failed: " + args[0])
        return p.stdout.decode().strip()

    def compose(*args):
        return command("compose", "-p", project, "--env-file", str(work/"empty.env"),
                       "-f", str(work/"compose.yaml"), *args)

    def sql(query):
        return command("exec", db, "psql", "-XAt", "-U", "notices", "-d", "notices", "-v",
                       "ON_ERROR_STOP=1", "-c", query)

    def calls():
        return int(sql("SELECT coalesce(sum(calls),0) FROM pg_stat_statements "
                       "WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) "
                       "AND query ILIKE 'SELECT id, title, body, created_at FROM notices%ORDER BY created_at DESC%'"))

    def launch(ttl):
        env["NOTICES_LIST_CACHE_SECONDS"] = str(ttl)
        compose("up","-d","--no-build","--no-deps","--force-recreate","--wait","--wait-timeout","35","api")
        ensure(compose("ps","-q","db") == db, "DB changed")
        host, value = compose("port","api","8000").rsplit(":",1)
        ensure(host == "127.0.0.1", "binding")
        port = int(value)
        ensure(checked(port,"/version") == {"version":VERSION,"db_pool_size":4}, "version")
        checked(port, "/health/ready")
        return port

    ensure(not any(re.match(r"^(s1e|s2e|s2cache)", n) for n in command("ps","--format","{{.Names}}").splitlines()),
           "another trial is active")
    command("image", "inspect", tag, "postgres:17.11", "--format", "{{.Size}}")
    fixtures = json.loads((ROOT/"scripts/festival-notices.json").read_text(encoding="utf-8"))
    ensure(len(fixtures) == 6, "fixture count")
    seconds = 3 if smoke else 60
    report = dict(started=utc(), location="Solid Cloud VM loopback" if cloud else "local Docker",
                  api_sha256=sha256((ROOT/"notice-api/app.py").read_bytes()).hexdigest(),
                  version=VERSION, pool=4, notices=6, path=LIST, timeout_s=3, concurrency=8,
                  rate=RATE, seconds=seconds, order=[0,2] if smoke else ORDER, stages=[])
    def save():
        (out/"measurement.json").write_text(json.dumps(report, separators=(",",":")), encoding="utf-8")

    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work/"empty.env").touch()
        source = (ROOT/"compose.yaml").read_text(encoding="utf-8")
        source = source.replace("    build: ./notice-api", '    image: '+tag+'\n    volumes:\n      - "' +
                                (ROOT/"notice-api/app.py").as_posix()+':/app/app.py:ro"\n      - "'+
                                (ROOT/"notice-api/festival").as_posix()+':/app/festival:ro"')
        source = source.replace("./notice-api/schema.sql", (ROOT/"notice-api/schema.sql").as_posix())
        source = source.replace("127.0.0.1:" + "$" + "{NOTICES_PORT:-18080}:8000","127.0.0.1::8000")
        source = source.replace("image: postgres:17.11", "image: postgres:17.11\n    command: [postgres, -c, shared_preload_libraries=pg_stat_statements]")
        ensure("127.0.0.1::8000" in source and "NOTICES_LIST_CACHE_SECONDS" in source and
               "shared_preload_libraries" in source and "/app/app.py:ro" in source, "compose layout")
        (work/"compose.yaml").write_text(source,encoding="utf-8")
        try:
            compose("up","-d","--wait","--wait-timeout","35","db")
            db = compose("ps","-q","db")
            ensure(re.fullmatch("[a-f0-9]{64}", db), "container")
            sql("CREATE EXTENSION pg_stat_statements")
            ensure(sql("SELECT count(*) FROM notices") == "0","not empty")
            report["postgres"] = sql("SHOW server_version").split()[0]
            expected = None
            for index, ttl in enumerate(report["order"]):
                port = launch(ttl)
                if index == 0:
                    created = [checked(port,"/notices",item) for item in fixtures]
                    expected = dict(items=created[::-1],page=1,page_size=20,has_next=False)
                state = "MISS" if ttl else "BYPASS"
                before = calls()
                ensure(checked(port,cache=state) == expected, "fixture mismatch")
                ensure(calls() == before+1, "SQL counter calibration")
                ensure(checked(port,cache="HIT" if ttl else "BYPASS") == expected,"warmup")
                time.sleep(2.15)
                base = calls()
                stamp = utc()
                rows, window = timed(port,expected,seconds)
                after = calls()
                logs = {}
                for line in compose("logs","--no-color","--no-log-prefix","api").splitlines():
                    if line.startswith("{"):
                        log = json.loads(line)
                        if log.get("path")=="/notices" and log.get("method")=="GET":
                            logs[log["request_id"]] = {k:log.get(k) for k in
                                ("request_id","timestamp","status_code","list_cache","duration_ms")}
                for row in rows:
                    row["log"] = logs.get(row["id"])
                stage = dict(ttl=ttl,start=stamp,window_s=window,sql_before=base,sql_after=after,
                             ready=checked(port,"/health/ready")["status"],samples=rows)
                report["stages"].append(stage)
                save()
                print(index+1, "ttl", ttl, "HTTP", len(rows), "SQL", after-base, flush=True)
                ensure(all(r["valid"] and r["status"]==200 and r["log"] for r in rows), "incomplete")
                ensure(after-base == sum(r["cache"]!="HIT" for r in rows), "SQL mismatch")
            # Start a fresh TTL cycle, then verify write-through visibility before expiry.
            time.sleep(2.1)
            start = time.monotonic()
            checked(port,cache="MISS")
            checked(port,cache="HIT")
            item = checked(port,"/notices",dict(title="[긴급] S2",body="S2"))
            end_post = time.monotonic()
            changed = checked(port, cache="MISS")
            elapsed = time.monotonic()
            ensure(elapsed-start < 2 and changed["items"] == [item]+expected["items"], "refresh")
            ensure(checked(port,cache="HIT")==changed, "refresh hit")
            ensure(checked(port,"/notices/"+str(item["id"]))==item, "detail")
            ensure(checked(port,"/notices?page=2&page_size=1",cache="BYPASS")["items"]==expected["items"][:1],"page")
            ensure(checked(port,"/notices?page=1&page_size=1",cache="BYPASS")["items"]==[item],"size")
            ensure(checked(port,"/health/ready")["status"]=="ready","ready")
            report["invalidation"] = dict(sequence=["MISS","HIT","POST 201","MISS","HIT"],
                id=item["id"], detail_matches=True, other_pages_bypass=True,
                post_to_list_ms=round((elapsed-end_post)*1000,3), cycle_ms=round((elapsed-start)*1000,3))
            report["complete"] = True
        finally:
            compose("down","--volumes","--timeout","5")
            report["cleaned"] = all(not command(kind,"ls","-q","--filter","label=com.docker.compose.project="+project)
                                    for kind in ("container","volume","network"))
            report["finished"]=utc()
            save()
            ensure(report["cleaned"], "cleanup")


def gateway(resume, smoke):
    import notice_failover as fo
    from deploy_notice_vm import API_IMAGE_FILES
    lab = fo.nodes()
    def ssh(cmd, data=None):
        return fo.remote("gateway", lab, 'set -eu; test "$(hostname -s)" = infra-notices-fo-gateway; '+cmd,
                         payload=data, timeout=50)
    if not resume:
        names = ["compose.yaml", "notice-api/schema.sql","scripts/festival-notices.json",
                 "scripts/measure_s2_cache.py", *("notice-api/"+p for p in API_IMAGE_FILES)]
        payload = fo.archive({name:(ROOT/name).read_bytes() for name in names})
        resume = ssh("mktemp -d /tmp/s2-cache.XXXXXXXXXXXX")
        ensure(re.fullmatch(r"/tmp/s2-cache\.[A-Za-z0-9]{12}",resume),"temporary workspace")
        ssh("cd "+resume+"; tar -xf -; chmod -R a+rX notice-api; "
            "nohup sh -c 'python3 -B scripts/measure_s2_cache.py --vm-worker " +
            ("--smoke" if smoke else "")+"; echo $? > finished' >run.log 2>&1 </dev/null &",payload)
    ensure(re.fullmatch(r"/tmp/s2-cache\.[A-Za-z0-9]{12}",resume),"invalid workspace")
    print("Collect again if disconnected: --collect",resume,flush=True)
    cd = "cd "+resume+"; "
    last = ""
    for _ in range(95):
        status = ssh(cd+"if test -f finished; then echo done-$(cat finished); else tail -1 run.log; fi")
        if status.startswith("done-"):
            break
        if status!=last:
            print(status[:100],flush=True)
            last=status
        time.sleep(7)
    ensure(status=="done-0","check trial and cleanup before retry")
    folder = ssh(cd+"head -1 run.log")
    ensure(re.fullmatch("[0-9]{8}T[0-9]{12}Z",folder),"trial directory")
    path = "evidence/notice-service-vm/s2-cache/"+folder
    text = ssh(cd+"cat "+path+"/measurement.json")
    report = json.loads(text)
    ensure(report["complete"] and report["cleaned"],"not complete")
    out = ROOT/path
    out.mkdir(parents=True,exist_ok=False)
    (out/"measurement.json").write_text(text,encoding="utf-8")
    print(path,flush=True)
    # Remove only files created for this run, after retrieving the measurement.
    ssh(cd+'test -O .; test -f finished; test -f scripts/measure_s2_cache.py; '
        'python3 -c "import shutil;shutil.rmtree(\''+resume+'\')"')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke",action="store_true")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--vm-worker",action="store_true",help="Only inside the isolated gateway directory")
    mode.add_argument("--solid-cloud",action="store_true")
    mode.add_argument("--collect")
    args = ap.parse_args()
    if args.solid_cloud or args.collect:
        return gateway(args.collect,args.smoke)
    out = ROOT/"evidence/notice-service-vm/s2-cache"/datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    out.mkdir(parents=True,exist_ok=False)
    print(out.name,flush=True)
    run(out,args.vm_worker,args.smoke)


if __name__=="__main__":
    main()
