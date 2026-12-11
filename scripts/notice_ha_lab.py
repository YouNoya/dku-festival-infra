"""Deploy and exercise a two-VM Notice HA trial with independent VPN/SSH paths."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection
import ipaddress
import json
import re
import secrets
import shlex
import subprocess
import sys
from threading import Event, Thread
import time

import cloud
from deploy_notice_vm import API_IMAGE_FILES, wait_ssh
from measure_notice_baseline import close_tunnel, listener_exists
from notice_cloud import KEY
from notice_failover import archive
from notice_ha_entry import entry_point


ROOT = cloud.ROOT
TF = ROOT / "terraform" / "notice-ha"
LOCAL = cloud.LOCAL / "notice-ha"
ROLES = ("primary", "standby")
PREFIX = "infra-notices-ha-"
APP = 'cd "$HOME/infra-notices-ha"'
COMPOSE = "sudo -n docker compose -p notices-ha --env-file .ha.env"
PORTS = (18102, 18103)
ENTRY_PORT = 18101
PATH = "/notices?page=1&page_size=20"
PROTECTED = {"infra-notices-vm", "infra-notices-fo-api-a", "infra-notices-fo-api-b", "infra-notices-fo-gateway"}
ORIGINAL_VOLUME = "notices-ha-data-v1"
REJOIN_VOLUME = "notices-ha-data-v2"
IMAGE = "postgres:17.11"


def nodes():
    values = json.loads(subprocess.check_output(
        ["terraform", "-chdir=" + str(TF), "output", "-json", "nodes"], timeout=20
    ))
    if set(values) != set(ROLES) or len({node["id"] for node in values.values()}) != 2:
        raise RuntimeError("Expected the two separate Terraform HA nodes.")
    for node in values.values():
        address = ipaddress.IPv4Address(node["private_ip"])
        if not address.is_private or not re.fullmatch(r"[a-f0-9-]{36}", node["id"]):
            raise RuntimeError("Unexpected HA VM identity.")
    return values


def states(creds, lab):
    inventory = {x["name"]: x for x in cloud.api(creds, "listVirtualMachines").get("virtualmachine", [])}
    endpoints = {role: inventory.get(PREFIX + role, {}) for role in ROLES}
    if any(endpoints[role].get("id") != lab[role]["id"] for role in ROLES):
        raise RuntimeError("The cloud VM IDs do not match the dedicated HA state.")
    if any(inventory.get(n, {}).get("state") != "Running" for n in PROTECTED):
        raise RuntimeError("A protected VM is unavailable.")
    return {role: node["state"] for role, node in endpoints.items()}


def connection(role, lab, first=False):
    node = lab[role]
    key_policy = "accept-new" if first else "yes"
    ssh = ["ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
           "-o", "ConnectTimeout=6", "-o", f"StrictHostKeyChecking={key_policy}",
           "-o", f"UserKnownHostsFile={LOCAL / 'known_hosts'}",
           "-o", f"HostKeyAlias={PREFIX}{role}-{node['id']}"]
    return ssh, f"ubuntu@{node['private_ip']}"


def remote(role, lab, script, payload=None, timeout=50):
    ssh, host = connection(role, lab)
    p = subprocess.run([*ssh, host, script], input=payload, capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{role} {script.split()[0]} exited {p.returncode}")
    return p.stdout.decode("utf-8", errors="replace").strip()


def sql(role, lab, statement):
    return remote(role, lab, f"{APP} && {COMPOSE} exec -T db "
                  "psql -XAt -v ON_ERROR_STOP=1 -p 25432 -U notices -d notices "
                  f"-c {shlex.quote(statement)}")


def eventually(function, description, seconds=60):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            if result := function():
                return result
        except (OSError, subprocess.SubprocessError, RuntimeError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Did not confirm {description}.")


def setup_replication_link(source, target, lab):
    pub = remote(target, lab, "test -f ~/.ssh/notice-ha-repl || "
                "ssh-keygen -q -t ed25519 -N '' -C notice-ha-repl -f ~/.ssh/notice-ha-repl; "
                "cat ~/.ssh/notice-ha-repl.pub")
    fingerprint = remote(source, lab, "cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub")
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ notice-ha-repl", pub) or not re.fullmatch(
        r"ssh-ed25519 [A-Za-z0-9+/=]+", fingerprint
    ):
        raise RuntimeError("Unexpected replication SSH public key format.")
    auth = shlex.quote(f'from="{lab[target]["private_ip"]}",restrict,port-forwarding,'
                      f'command="/usr/bin/false",permitopen="127.0.0.1:25432" {pub}')
    remote(source, lab, f"grep -Fqx -- {auth} ~/.ssh/authorized_keys || "
           f"printf '%s\\n' {auth} >> ~/.ssh/authorized_keys")
    unit = f"""[Unit]
Description=Loopback-only notices PostgreSQL WAL tunnel
After=network-online.target
Wants=network-online.target
[Service]
User=ubuntu
ExecStart=/usr/bin/ssh -N -o BatchMode=yes -o IdentitiesOnly=yes -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/home/ubuntu/.ssh/notice-ha-known-hosts -o HostKeyAlias=notice-ha-source -o ConnectTimeout=4 -o ServerAliveInterval=2 -o ServerAliveCountMax=2 -i /home/ubuntu/.ssh/notice-ha-repl -L 127.0.0.1:25433:127.0.0.1:25432 ubuntu@{lab[source]["private_ip"]}
Restart=always
RestartSec=1
[Install]
WantedBy=multi-user.target
"""
    remote(target, lab, f"{APP} && tar -xf - && install -m 600 ha-source ~/.ssh/notice-ha-known-hosts"
           " && sudo -n install -m 644 notice-ha-wal.service /etc/systemd/system/notice-ha-wal.service"
           " && sudo -n systemctl daemon-reload && sudo -n systemctl enable notice-ha-wal.service"
           " && sudo -n systemctl restart notice-ha-wal.service",
           archive({"ha-source": f"notice-ha-source {fingerprint}\n", "notice-ha-wal.service": unit}))
    eventually(lambda: remote(target, lab, "ss -Hlnt 'sport = :25433'").count("127.0.0.1:25433") == 1,
               "the private replication tunnel", 25)


def seed_standby(target, lab, volume):
    if volume not in {ORIGINAL_VOLUME, REJOIN_VOLUME}:
        raise ValueError("Invalid trial volume")
    seed = f"""set -eu
{APP}
if sudo -n docker volume inspect {volume} >/dev/null 2>&1; then
  echo 'Refusing to seed an existing volume'
  exit 1
fi
sudo -n docker run --rm --network host --env-file .ha.env -v {volume}:/replica {IMAGE} bash -ec '
  chown postgres:postgres /replica
  chmod 700 /replica
  export PGPASSWORD="$REPL_SECRET"
  exec gosu postgres pg_basebackup -h 127.0.0.1 -p 25433 -U notice_repl -D /replica -X stream -R -w
'
sed -i 's/^HA_DATA_VOLUME=.*/HA_DATA_VOLUME={volume}/' .ha.env
{COMPOSE} up -d --build db api
"""
    remote(target, lab, "bash -s", seed.encode(), timeout=145)
    eventually(lambda: sql(target, lab, "SELECT pg_is_in_recovery()") == "t", "standby recovery mode")


def setup(lab):
    creds = cloud.credentials()
    if states(creds, lab) != dict.fromkeys(ROLES, "Running"):
        raise RuntimeError("Expected both isolated VMs to be Running.")
    for role in ROLES:
        wait_ssh(connection(role, lab, first=True), seconds=80)
        check = remote(role, lab, "hostname -s; test ! -e ~/infra-notices-ha/.ha.env")
        if check != PREFIX + role:
            raise RuntimeError("Unexpected or already deployed target.")
    db_pass, repl_pass = secrets.token_hex(24), secrets.token_hex(24)
    environment = (f"POSTGRES_USER=notices\nPOSTGRES_DB=notices\nPOSTGRES_PASSWORD={db_pass}\n"
                   f"REPL_SECRET={repl_pass}\nHA_DATA_VOLUME={ORIGINAL_VOLUME}\n")
    files = {
        "compose.yaml": (ROOT / "deploy/notice-ha.compose.yaml").read_bytes(),
        "init-repl.sh": (ROOT / "deploy/notice-ha-init-repl.sh").read_bytes(),
        ".ha.env": environment,
    }
    for name in (*API_IMAGE_FILES, "schema.sql"):
        files[f"notice-api/{name}"] = (ROOT / "notice-api" / name).read_bytes()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda r: remote(r, lab, 'install -d -m 700 "$HOME/infra-notices-ha"; '
                                      f"{APP} && tar -xf - && chmod 600 .ha.env", archive(files)), ROLES))
    remote("primary", lab, f"{APP} && {COMPOSE} up --build -d db api", timeout=160)
    eventually(lambda: sql("primary", lab, "SELECT pg_is_in_recovery()") == "f", "primary writable")
    setup_replication_link("primary", "standby", lab)
    seed_standby("standby", lab, ORIGINAL_VOLUME)
    eventually(lambda: sql("primary", lab, "SELECT count(*) FROM pg_stat_replication WHERE state='streaming'") == "1",
               "streaming WAL replication")
    print("Both VMs deployed. Primary writable and standby is streaming.", flush=True)


def keep_tunnel(role, lab, port, stop):
    ssh, host = connection(role, lab)
    args = [*ssh, "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=2",
            "-o", "ServerAliveCountMax=2", "-L", f"127.0.0.1:{port}:127.0.0.1:18080", host]
    while not stop.is_set():
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            while proc.poll() is None and not stop.wait(0.25):
                pass
        finally:
            close_tunnel(proc)
        stop.wait(0.8)


@contextmanager
def entry_session(lab):
    if any(listener_exists(port) for port in (ENTRY_PORT, *PORTS)):
        raise RuntimeError("A trial local port is already in use.")
    stop = Event()
    peers = [Thread(target=keep_tunnel, args=(role, lab, port, stop), daemon=True)
             for role, port in zip(ROLES, PORTS, strict=True)]
    with ExitStack() as stack:
        server = stack.enter_context(entry_point(ENTRY_PORT, PORTS))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        stack.callback(server.shutdown)
        for peer in peers:
            peer.start()
        try:
            yield
        finally:
            stop.set()
            for peer in peers:
                peer.join(timeout=5)


def post(port, title):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = json.dumps({"title": title, "body": "Isolated festival failover fixture"}).encode()
        conn.request("POST", "/notices", body, {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 201:
                raise RuntimeError(f"Fixture POST returned {response.status}")
            return json.load(response)["id"]
    finally:
        conn.close()


def hit(path, code, label=None, notice_id=None):
    started = time.monotonic()
    conn = HTTPConnection("127.0.0.1", ENTRY_PORT, timeout=4)
    try:
        conn.request("GET", path)
        with conn.getresponse() as resp:
            body = resp.read()
            if resp.status != code or (label and resp.getheader("X-Notice-HA-Route") != label):
                return None
            if notice_id is not None and json.loads(body).get("id") != notice_id:
                return None
            return {"status": resp.status, "route": resp.getheader("X-Notice-HA-Route"),
                    "latency_ms": round(1000 * (time.monotonic() - started), 3)}
    except (OSError, ValueError):
        return None
    finally:
        conn.close()


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def verify(lab):
    creds = cloud.credentials()
    report = {"started_at": utc(), "verified": False}
    folder = ROOT / "evidence" / "notice-service-vm" / "ha-pair" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    evidence = folder / "verification.json"
    try:
        run_trial(lab, creds, report)
    except BaseException as error:
        report["failure_type"] = type(error).__name__
        report["failure_stage"] = report.get("stage")
        raise
    finally:
        evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(evidence.relative_to(ROOT).as_posix(), flush=True)


def run_trial(lab, creds, report):
    report["stage"] = "preflight"
    if states(creds, lab) != dict.fromkeys(ROLES, "Running"):
        raise RuntimeError("Both VMs must be running before the trial.")
    if sql("primary", lab, "SELECT pg_is_in_recovery()") != "f" or sql("standby", lab, "SELECT pg_is_in_recovery()") != "t":
        raise RuntimeError("Incorrect DB roles for the first controlled trial.")
    with entry_session(lab):
        eventually(lambda: hit("/health/ready", 200, "a"), "primary API through the stable address")
        token_id = post(PORTS[0], "[긴급] 연습 공지")
        detail = f"/notices/{token_id}"
        report["fixture_id"] = token_id
        report["before"] = eventually(lambda: hit(detail, 200, "a", token_id), "fixture via route A")
        eventually(lambda: sql("standby", lab, f"SELECT count(*) FROM notices WHERE id={int(token_id)}") == "1",
                   "confirmed fixture replication")
        report["pre_stop_fixture_replicated"] = True
        report["stage"] = "stop_primary_vm"
        report["stop_requested_at"] = utc()
        start = time.monotonic()
        cloud._request(creds, "stopVirtualMachine", id=lab["primary"]["id"], forced="false")
        eventually(lambda: states(creds, lab) == {"primary": "Stopped", "standby": "Running"},
                   "the old writer fenced by VM stop", 100)
        report["stopped_confirmed_at"] = utc()
        report["before_promotion"] = eventually(lambda: hit(detail, 503), "an unpromoted replica refusing reads")
        report["stage"] = "approved_test_promotion"
        if states(creds, lab) != {"primary": "Stopped", "standby": "Running"}:
            raise RuntimeError("Old primary must remain fenced.")
        report["promotion_requested_at"] = utc()
        if sql("standby", lab, "SELECT pg_promote(true, 30)") != "t":
            raise RuntimeError("Standby was not promoted.")
        report["promotion_confirmed_at"] = utc()
        report["stage"] = "stable_reads_and_write"
        report["retrieved_while_primary_off"] = [
            eventually(lambda: hit(detail, 200, "b", token_id), "detail via B")
            for _ in range(3)
        ]
        report["stop_request_to_three_detail_200_s"] = round(time.monotonic() - start, 3)
        report["list_while_primary_off"] = eventually(lambda: hit(PATH, 200, "b"), "list via B")
        report["festival_while_primary_off"] = eventually(lambda: hit("/festival", 200, "b"), "festival via B")
        report["write_after_promotion_id"] = new_id = post(PORTS[1], "승격 후 등록")
        report["write_after_promotion_retrieved"] = bool(
            eventually(lambda: hit(f"/notices/{new_id}", 200, "b", new_id), "new write via B")
        )
        report["states_during_recovered_reads"] = states(creds, lab)
        report["stage"] = "rejoin_old_vm_as_replica"
        remote("standby", lab, "sudo -n systemctl disable --now notice-ha-wal.service")
        if states(creds, lab) != {"primary": "Stopped", "standby": "Running"}:
            raise RuntimeError("Unexpected VM state before rejoining old primary.")
        cloud._request(creds, "startVirtualMachine", id=lab["primary"]["id"])
        eventually(lambda: states(creds, lab) == dict.fromkeys(ROLES, "Running"), "both HA VMs running", 100)
        eventually(lambda: remote("primary", lab, "hostname -s", timeout=12) == PREFIX + "primary", "rejoin SSH")
        active = remote("primary", lab, f"{APP} && {COMPOSE} ps -q db")
        if active:
            raise RuntimeError("Refusing to rejoin: old DB is already running.")
        setup_replication_link("standby", "primary", lab)
        seed_standby("primary", lab, REJOIN_VOLUME)
        eventually(lambda: sql("primary", lab, f"SELECT count(*) FROM notices WHERE id={int(new_id)}") == "1",
                   "the new write replicated to restored peer")
        report["rejoin_roles"] = {r: sql(r, lab, "SELECT pg_is_in_recovery()") for r in ROLES}
        report["protected_and_trial_vms_checked"] = states(creds, lab)
        report["verified"] = True
        report["stage"] = "complete"


def main():
    lab = nodes()
    if sys.argv[1:] == ["deploy"]:
        setup(lab)
    elif sys.argv[1:] == ["verify", "--approve-test-promotion"]:
        verify(lab)
    elif sys.argv[1:] == ["tunnel"]:
        with entry_session(lab):
            print(f"Open http://127.0.0.1:{ENTRY_PORT}/festival. Ctrl+C closes both tunnels.")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
    else:
        raise RuntimeError("Use deploy, tunnel, or verify --approve-test-promotion.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as failure:
        print(f"HA operation stopped ({type(failure).__name__}). {failure if isinstance(failure, RuntimeError) else ''}",
              file=sys.stderr)
        raise SystemExit(1)
