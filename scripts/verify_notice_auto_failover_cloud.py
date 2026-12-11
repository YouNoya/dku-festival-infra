"""Reproduce automatic failover on three existing, isolated Solid Cloud test VMs."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import ipaddress
import json
import re
import secrets
import shlex
import subprocess
import sys
from time import monotonic, sleep

import cloud
import notice_failover as initial
import notice_ha_lab as pair
from verify_notice_auto_failover import ETCD, PATRONI, PROXY, LIST, patroni_config, wait


ROLES = ("a", "b", "w")
ADDR = dict(zip(ROLES, ("127.0.0.11", "127.0.0.12", "127.0.0.13"), strict=True))
APP_IMAGE = "notices-ha-api:latest"
EDGE_PORT = 28111


def with_hosts():
    creds = cloud.credentials()
    trial = pair.nodes()
    older = initial.nodes()
    if pair.states(creds, trial) != dict.fromkeys(pair.ROLES, "Running"):
        raise RuntimeError("Both HA test VMs must be running.")
    if initial.read_cloud_nodes(creds, older)[0] != dict.fromkeys(initial.ROLES, "Running"):
        raise RuntimeError("Existing API failover lab must be healthy.")
    bindings = {"a": (pair.remote, trial, "primary"), "b": (pair.remote, trial, "standby"),
                "w": (initial.remote, older, "gateway")}
    expected = {"a": "infra-notices-ha-primary", "b": "infra-notices-ha-standby", "w": "infra-notices-fo-gateway"}
    hosts = {}
    for role, (ssh, lab, slot) in bindings.items():
        if ssh(slot, lab, "hostname -s") != expected[role]:
            raise RuntimeError("Unexpected target hostname.")
        hosts[role] = str(ipaddress.IPv4Address(lab[slot]["private_ip"]))

    def invoke(role, cmd, payload=None, timeout=60):
        ssh, lab, slot = bindings[role]
        return ssh(slot, lab, cmd, payload=payload, timeout=timeout)

    return invoke, hosts


def all_roles(function):
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(ROLES, pool.map(function, ROLES), strict=True))


def prepare_images(ssh):
    dockerfile = (cloud.ROOT / "deploy" / "notice-auto.Dockerfile").read_bytes()

    def prepare(role):
        ssh(role, f"sudo -n docker image inspect {ETCD} >/dev/null 2>&1 || "
            f"sudo -n docker pull {ETCD} >/dev/null", timeout=180)
        if role == "w":
            ssh(role, f"sudo -n docker image inspect {PROXY} >/dev/null 2>&1 || "
                f"sudo -n docker pull {PROXY} >/dev/null", timeout=120)
        else:
            ssh(role, f"sudo -n docker image inspect {PATRONI} >/dev/null 2>&1 || "
                f"sudo -n docker build -t {PATRONI} - >/dev/null", payload=dockerfile, timeout=190)
    all_roles(prepare)


def remote_setup(ssh, hosts, tag, report):
    base = f'$HOME/{tag}'
    db_secret, repl_secret = secrets.token_hex(24), secrets.token_hex(24)
    def stage(role):
        command = f'umask 077; mkdir "{base}" && cd "{base}"'
        payload = {}
        if role in ("a", "b"):
            settings = patroni_config(role, repl_secret, db_secret)
            settings["scope"] = tag
            settings["etcd3"]["hosts"] = [f"{ADDR[node]}:2379" for node in ROLES]
            for sect, port in (("restapi", 8008), ("postgresql", 5432)):
                for field in ("listen", "connect_address"):
                    settings[sect][field] = f"{ADDR[role]}:{port}"
            payload["patroni.json"] = json.dumps(settings)
            payload["app.env"] = (f"PGHOST={ADDR[role]}\nPGUSER=postgres\nPGPASSWORD={db_secret}\n"
                                  "PGDATABASE=notices\nPGTARGETSESSIONATTRS=read-write\n")
        else:
            observer = """import json,sys,urllib.request,urllib.error
path=sys.argv[1]
data=sys.stdin.buffer.read() if len(sys.argv)==3 else None
request=urllib.request.Request("http://127.0.0.1:28111"+path,data=data,
      headers={"Content-Type":"application/json"} if data else {})
try:
    response=urllib.request.urlopen(request,timeout=4)
except urllib.error.HTTPError as exc:
    response=exc
with response:
    raw=response.read()
    try:
        payload=json.loads(raw)
    except ValueError:
        payload={}
    print(json.dumps([response.status,response.getheader("X-Notice-Backend"),payload.get("id") if isinstance(payload,dict) else None]))
"""
            haproxy = f"""defaults
    mode http
    timeout connect 1s
    timeout client 5s
    timeout server 4s
frontend client
    bind 127.0.0.1:{EDGE_PORT}
    default_backend api
backend api
    option httpchk GET /health/ready
    http-check expect status 200
    default-server inter 1s fall 2 rise 2
    http-response set-header X-Notice-Backend %[srv_name]
    server a {ADDR["a"]}:8000 check
    server b {ADDR["b"]}:8000 check
"""
            payload.update({"query.py": observer, "haproxy.cfg": haproxy})
        ssh(role,command+" && tar -xf -",initial.archive(payload))

        if role in ("a","b"):
            ssh(role, f'cd "{base}" && sudo -n chmod 644 patroni.json && chmod 600 app.env && '
                f'sudo -n docker image inspect {APP_IMAGE} >/dev/null')
        else:
            ssh(role, f'cd "{base}" && chmod 644 haproxy.cfg')
        public = ssh(role, f'cd "{base}" && ssh-keygen -q -t ed25519 -N "" -C {tag}-{role} -f key && cat key.pub')
        key = ssh(role, "cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub")
        if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ " + tag + "-" + role, public) or not re.fullmatch(
            r"ssh-ed25519 [A-Za-z0-9+/=]+", key
        ):
            raise RuntimeError("Unexpected trial public key.")
        return key, public

    keys = all_roles(stage)

    def tunnels(role):
        pairs = [node for node in ROLES if node != role]
        paths = [2379, 2380] + ([5432, 8008, 8000] if role in ("a", "b") else [])
        known = "".join(f"notice-auto-{node} {keys[node][0]}\n" for node in pairs)
        authorized = "".join(
            f'from="{hosts[node]}",restrict,port-forwarding,command="/usr/bin/false",'
            + ",".join(f'permitopen="{ADDR[role]}:{p}"' for p in paths)
            + f" {keys[node][1]}\n" for node in pairs
        )
        ssh(role, f'cd "{base}" && tar -xf - && chmod 600 known_hosts && cat allowed >> ~/.ssh/authorized_keys',
            initial.archive({"known_hosts":known,"allowed":authorized}))
        # All peers first install the authorized keys before the caller opens any tunnel.
    all_roles(tunnels)

    def connect_all(role):
        for other in ROLES:
            if other == role:
                continue
            ports = [2379,2380]
            if other in ("a","b"):
                ports += ([5432,8008] if role in ("a","b") else [8000])
            forwards = " ".join(f"-L {ADDR[other]}:{p}:{ADDR[other]}:{p}" for p in ports)
            ssh(role, f'cd "{base}" && ssh -fNM -S control-{other} -o BatchMode=yes -o ExitOnForwardFailure=yes '
                "-o ConnectTimeout=5 -o ServerAliveInterval=2 -o ServerAliveCountMax=2 "
                f"-o UserKnownHostsFile=known_hosts -o StrictHostKeyChecking=yes -o HostKeyAlias=notice-auto-{other} "
                f"-i key {forwards} ubuntu@{hosts[other]}")
    all_roles(connect_all)
    report["loopback_only_peer_tunnels"] = True

    def start_etcd(role):
        conf = ",".join(f"{node}=http://{ADDR[node]}:2380" for node in ROLES)
        variables = {
            "ETCD_NAME": role, "ETCD_DATA_DIR": "/etcd-data",
            "ETCD_LISTEN_CLIENT_URLS": f"http://{ADDR[role]}:2379",
            "ETCD_ADVERTISE_CLIENT_URLS": f"http://{ADDR[role]}:2379",
            "ETCD_LISTEN_PEER_URLS": f"http://{ADDR[role]}:2380",
            "ETCD_INITIAL_ADVERTISE_PEER_URLS": f"http://{ADDR[role]}:2380",
            "ETCD_INITIAL_CLUSTER": conf, "ETCD_INITIAL_CLUSTER_STATE": "new", "ETCD_INITIAL_CLUSTER_TOKEN": tag,
        }
        env = " ".join(f"-e {k}={shlex.quote(v)}" for k,v in variables.items())
        ssh(role, f"sudo -n docker run --pull never -d --name {tag}-etcd --network host {env} "
            f"-v {tag}-etcd:/etcd-data --entrypoint /usr/local/bin/etcd {ETCD} >/dev/null")
    all_roles(start_etcd)
    def healthy():
        cmd=f"sudo -n docker exec {tag}-etcd etcdctl --endpoints=http://{ADDR['w']}:2379 endpoint health --cluster -w json"
        return len([q for q in json.loads(ssh("w", cmd)) if q["health"]])==3
    wait(healthy,"all three Solid Cloud etcd members ready",45)
    report["vms_with_healthy_etcd_before"] = 3

    def start_pg(role):
        ssh(role, f'cd "{base}" && sudo -n docker run --pull never -d --name {tag}-pg --network host '
            f'-v {tag}-pg:/var/lib/postgresql/data -v "$PWD/patroni.json:/etc/patroni.json:ro" '
            f'{PATRONI} /etc/patroni.json >/dev/null')
        ssh(role, f'cd "{base}" && sudo -n docker run --pull never -d --name {tag}-api --network host '
            f'--env-file app.env {APP_IMAGE} python -m uvicorn app:app --host {ADDR[role]} --port 8000 --no-access-log >/dev/null')
    start_pg("a")
    start_pg("b")
    ssh("w", f'cd "{base}" && sudo -n docker run --pull never -d --name {tag}-entry --network host '
        f'-v "$PWD/haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro" {PROXY} >/dev/null')
    if ssh("w", f"sudo -n docker inspect --format '{{{{.State.Running}}}}' {tag}-entry") != "true":
        raise RuntimeError("The isolated HAProxy listener did not start.")
    print("Three separate Solid Cloud test VMs started the isolated trial.",flush=True)


def arm_trial_guard(ssh, leader, tag):
    timer = tag + "-restore"
    commands = (
        f"sudo -n systemd-run --quiet --unit={timer} --on-active=6m --timer-property=AccuracySec=1s "
        f"/usr/bin/docker start {tag}-etcd {tag}-pg {tag}-api && "
        f"systemctl is-active --quiet {timer}.timer"
    )
    ssh(leader, commands)


def stage_public_notices(ssh, leader, tag, notices):
    encoded = base64.b64encode(json.dumps(notices, ensure_ascii=False).encode()).decode("ascii")
    script = f"""
BEGIN;
INSERT INTO notices (id, title, body, created_at) OVERRIDING SYSTEM VALUE
SELECT id, title, body, created_at
FROM jsonb_to_recordset(convert_from(decode('{encoded}', 'base64'), 'UTF8')::jsonb)
AS records(id bigint, title text, body text, created_at timestamptz);
SELECT setval(pg_get_serial_sequence('notices','id'), (SELECT max(id) FROM notices));
COMMIT;
"""
    ssh(leader, f"sudo -n docker exec -i {tag}-pg psql -XAt -U postgres -d notices -v ON_ERROR_STOP=1",
        payload=script.encode(), timeout=15)


def trial(ssh, tag, report, *, emit=None, lead_in_s=0, hold_s=0, public_notices=None):
    emit = emit or (lambda phase, **fields: None)
    def sql(role, statement, db="postgres"):
        return ssh(role, f"sudo -n docker exec {tag}-pg psql -XAt -U postgres -d {db} -v ON_ERROR_STOP=1 "
                   f"-c {shlex.quote(statement)}",timeout=10)
    def roles():
        return {node:sql(node,"select pg_is_in_recovery()") for node in ("a","b")}
    def query(path, title=None):
        cmd=f'python3 "$HOME/{tag}/query.py" {shlex.quote(path)}'
        if title is not None:
            cmd += " post"
        payload=json.dumps({"title":title,"body":"Synthetic trial fixture"}).encode() if title else None
        return json.loads(ssh("w",cmd,payload=payload,timeout=12))
    report["stage"]="database_bootstrap"
    state=wait(roles,"both PostgreSQL states on Solid Cloud",80)
    if sorted(state.values())!=["f","t"]:
        raise RuntimeError("Expected one writable leader and one standby.")
    leader=next(n for n,val in state.items() if val=="f")
    standby=next(n for n in state if n!=leader)
    report["initial_roles"]=state
    sql(leader,"CREATE DATABASE notices")
    sql(leader,(cloud.ROOT/"notice-api"/"schema.sql").read_text(encoding="utf-8"),"notices")
    wait(lambda:query("/health/ready")[:2]==[200,leader],"HTTP readiness through the Solid Cloud witness",45)
    if public_notices:
        stage_public_notices(ssh, leader, tag, public_notices)
        notice = public_notices[0]["id"]
        report["published_notices_seeded"] = len(public_notices)
    else:
        code,backend,notice=query("/notices","Original synthetic notice")
        if code!=201 or backend!=leader or not isinstance(notice,int):
            raise RuntimeError("The initial fixture was not written on the leader.")
    wait(lambda:sql(standby,f"SELECT count(*) FROM notices WHERE id={notice}","notices")=="1",
         "pre-failure notice on standby")
    report["original_notice_id"]=notice
    report["pre_failure_copy_confirmed"]=True
    if query(f"/notices/{notice}") != [200, leader, notice]:
        raise RuntimeError("The original notice failed the regular HTTP detail check.")
    arm_trial_guard(ssh, leader, tag)
    report["restore_guard_armed_before_stop"] = True
    emit("ready", http=200, backend=leader, notice_id=notice)
    if lead_in_s:
        sleep(lead_in_s)
    report["stage"]="unattended_promotion"
    emit("stopping")
    start=monotonic()
    ssh(leader,f"sudo -n docker stop -t 0 {tag}-pg {tag}-api {tag}-etcd >/dev/null")
    samples=[]
    consecutive=0
    first_failure = False
    first_response = False
    while monotonic()-start<80:
        status,backend,item=query(f"/notices/{notice}")
        match=[status,backend,item]==[200,standby,notice]
        samples.append({"elapsed_s":round(monotonic()-start,3),"status":status,"backend":backend,"fixture_matches":match})
        if status >= 500 and not first_failure:
            first_failure = True
            emit("outage", http=status)
        if match and not first_response:
            first_response = True
            emit("recovering", http=200, backend=backend, elapsed_s=samples[-1]["elapsed_s"])
        consecutive=consecutive+1 if match else 0
        if consecutive==3:
            break
        sleep(0.5)
    report["samples"]=samples
    if consecutive!=3:
        raise RuntimeError("No automatic takeover observed through the same witness address.")
    report["stop_to_first_success_s"]=next(s["elapsed_s"] for s in samples if s["fixture_matches"])
    report["stop_to_three_successes_s"]=samples[-1]["elapsed_s"]
    report["after_listing"]=query(LIST)[:2]
    report["after_festival"]=query("/festival")[:2]
    if report["after_listing"]!=[200,standby] or report["after_festival"]!=[200,standby]:
        raise RuntimeError("Viewing routes did not recover.")
    code,backend,new=query("/notices","Written after automatic promotion")
    if code!=201 or backend!=standby or not isinstance(new,int) or query(f"/notices/{new}")!=[200,standby,new]:
        raise RuntimeError("Post-promotion writing did not recover.")
    report["new_notice_id"]=new
    if sql(standby, "SELECT pg_is_in_recovery()") != "f":
        raise RuntimeError("New database leader could not be confirmed.")
    emit("recovered", http=200, backend=standby, elapsed_s=samples[-1]["elapsed_s"])
    if hold_s:
        sleep(hold_s)
    report["stage"]="replica_rejoin"
    emit("rejoining")
    ssh(leader,f"sudo -n docker start {tag}-etcd {tag}-pg {tag}-api >/dev/null")
    final={leader:"t",standby:"f"}
    report["final_roles"]=wait(lambda:final if roles()==final else None,"the old leader returned as a standby",80)
    wait(lambda:sql(leader,f"SELECT count(*) FROM notices WHERE id={new}","notices")=="1",
         "post-switch notice replicated to restored standby")
    report["post_switch_data_replicated"]=True
    report["stage"]="complete"


def cleanup(ssh,hosts,tag):
    def remove(role):
        ssh(role, f"sudo -n systemctl stop {tag}-restore.timer >/dev/null 2>&1 || true")
        ssh(role, " && ".join(
            f"if sudo -n docker container inspect {tag}-{suffix} >/dev/null 2>&1; "
            f"then sudo -n docker rm -f -v {tag}-{suffix} >/dev/null; fi"
            for suffix in ("api","entry","pg","etcd")))
        ssh(role, " && ".join(
            f"if sudo -n docker volume inspect {tag}-{suffix} >/dev/null 2>&1; "
            f"then sudo -n docker volume rm {tag}-{suffix} >/dev/null; fi" for suffix in ("pg","etcd")))
        base=f'$HOME/{tag}'
        for other in ROLES:
            if other!=role:
                ssh(role,f'if [ -S "{base}/control-{other}" ]; then ssh -S "{base}/control-{other}" -O exit ubuntu@{hosts[other]} >/dev/null 2>&1; fi')
        ssh(role,f"sed -i '/ {tag}-[abw]$/d' ~/.ssh/authorized_keys"
            f' && if test -d "{base}"; then cd "{base}" && '
            'rm -f key key.pub known_hosts allowed patroni.json app.env query.py haproxy.cfg '
            f'&& cd "$HOME" && rmdir "{base}"; fi')
    all_roles(remove)


def main(*, emit=None, lead_in_s=0, hold_s=0, transport=None, evidence_root=None, run_id=None,
         public_notices=None, before_cleanup=None):
    ssh,hosts=with_hosts() if transport is None else transport
    prepare_images(ssh)
    tag="notice-auto-"+secrets.token_hex(5)
    created=datetime.now(timezone.utc)
    output_root = evidence_root or cloud.ROOT/"evidence"/"notice-service-vm"/"automatic-failover"
    output = output_root / (run_id or created.strftime("%Y%m%dT%H%M%S%fZ")) / "verification.json"
    output.parent.mkdir(parents=True)
    report={"scope":"three Solid Cloud VMs, test-only containers, no VM power actions",
            "started_at_utc":created.isoformat(),"verified":False,"stage":"setup"}
    try:
        try:
            remote_setup(ssh,hosts,tag,report)
            trial(ssh,tag,report,emit=emit,lead_in_s=lead_in_s,hold_s=hold_s,public_notices=public_notices)
        finally:
            try:
                if before_cleanup:
                    before_cleanup()
            finally:
                cleanup(ssh,hosts,tag)
            report["isolated_trial_removed"]=True
        report["verified"]=True
    except (RuntimeError,OSError,subprocess.SubprocessError) as error:
        report["error_type"]=type(error).__name__
        print(str(error),file=sys.stderr)
        return 1
    finally:
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        print(output.relative_to(cloud.ROOT).as_posix(),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
