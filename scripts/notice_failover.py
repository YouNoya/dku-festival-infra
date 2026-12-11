"""Deploy and exercise API failover on the dedicated Solid Cloud lab VMs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import io
import ipaddress
import json
import re
import secrets
import shlex
import subprocess
import sys
import tarfile
from threading import Event
import time

import cloud
from deploy_notice_vm import API_IMAGE_FILES, ROOT, wait_ssh
from measure_notice_baseline import close_tunnel, open_tunnel
from notice_cloud import KEY
from notice_failover_cloud import LOCAL, PREFIX, ROLES, nodes

APP = 'cd "$HOME/infra-notices-failover"'
COMPOSE = 'sudo -n docker compose --env-file .env.drill'
BACKENDS = {"api-a": 18082, "api-b": 18083}
PORT = 18094
LIST = "/notices?page=1&page_size=20"
INTERVAL = 0.5
HOLD = 25
MAX_RECOVERY = 10
MIN_SUCCESS = 95
PG_PORT = 15432
SSH_HOME = "/home/ubuntu/.ssh"
LAB_KEY = SSH_HOME + "/notice-failover-tunnel"
LAB_HOSTS = SSH_HOME + "/notice-failover-known-hosts"

GATEWAY_DB = """
name: notices-failover-db
services:
  db:
    image: postgres:17.11
    restart: unless-stopped
    ports: ["127.0.0.1:15432:5432"]
    environment:
      POSTGRES_DB: notices
      POSTGRES_USER: notices
      POSTGRES_PASSWORD: ${NOTICES_DB_PASSWORD:?Required}
    volumes:
      - data:/var/lib/postgresql/data
      - ./notice-api/schema.sql:/docker-entrypoint-initdb.d/01-notices.sql:ro
    healthcheck:
      test: ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "notices", "-d", "notices"]
      interval: 2s
      timeout: 2s
      retries: 15
volumes:
  data:
"""

API = """
name: notices-failover-api
services:
  api:
    build: ./notice-api
    restart: unless-stopped
    network_mode: host
    command: ["python", "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "18080", "--no-access-log"]
    environment:
      PGHOST: 127.0.0.1
      PGPORT: "15432"
      PGDATABASE: notices
      PGUSER: notices
      PGPASSWORD: ${NOTICES_DB_PASSWORD:?Required}
      NOTICES_DB_POOL_SIZE: "4"
"""

HAPROXY = """
global
    log stdout format raw local0

defaults
    mode http
    timeout connect 750ms
    timeout server 3s
    timeout client 5s
    retries 0

frontend notice
    bind 127.0.0.1:18080
    default_backend notice_api

backend notice_api
    balance roundrobin
    option httpchk GET /health/ready
    http-check expect status 200
    http-response set-header X-Notice-Backend %[srv_name]
    default-server inter 1s fall 2 rise 2
    server api-a 127.0.0.1:18082 check
    server api-b 127.0.0.1:18083 check
"""


def name(role):
    return PREFIX + role


def read_cloud_nodes(creds, lab):
    rows = {item["id"]: item for item in cloud.api(creds, "listVirtualMachines").get("virtualmachine", [])}
    expected = {role: rows.get(info["id"]) for role, info in lab.items()}
    if any(item is None or item["name"] != name(role) for role, item in expected.items()):
        raise RuntimeError("The CloudStack inventory does not match the separate failover state.")
    original = [item for item in rows.values() if item["name"] == "infra-notices-vm"]
    if len(original) != 1 or original[0]["id"] in {item["id"] for item in expected.values()}:
        raise RuntimeError("Could not positively separate the production and lab VM identities.")
    return {role: item["state"] for role, item in expected.items()}, original[0]["state"]


def addresses(lab):
    value = {role: str(ipaddress.IPv4Address(item["private_ip"])) for role, item in lab.items()}
    if len(set(value.values())) != 3 or any(not ipaddress.IPv4Address(ip).is_private for ip in value.values()):
        raise RuntimeError("Expected three distinct private IP addresses.")
    return value


def connection(role, lab, *, first=False):
    info = lab[role]
    addr = str(ipaddress.IPv4Address(info["private_ip"]))
    if not re.fullmatch(r"[a-f0-9-]{36}", info["id"]):
        raise RuntimeError("Expected the lab VM CloudStack UUID.")
    return (["ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
             "-o", "ConnectTimeout=6", "-o", "StrictHostKeyChecking=" + ("accept-new" if first else "yes"),
             "-o", f"UserKnownHostsFile={LOCAL / 'known_hosts'}", "-o", f"HostKeyAlias={name(role)}-{info['id']}"],
            f"ubuntu@{addr}")


def remote(role, lab, script, *, payload=None, timeout=40):
    ssh, target = connection(role, lab)
    result = subprocess.run([*ssh, target, script], input=payload, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Lab SSH command for {role} exited {result.returncode}.")
    return result.stdout.decode("utf-8", errors="replace").strip()


def archive(files):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as output:
        for file, content in files.items():
            if isinstance(content, str):
                content = content.encode()
            info = tarfile.TarInfo(file)
            info.size = len(content)
            info.mode = 0o600 if file == ".env.drill" else 0o644
            output.addfile(info, io.BytesIO(content))
    return data.getvalue()


def parallel(roles, function):
    with ThreadPoolExecutor(max_workers=len(roles)) as pool:
        return dict(zip(roles, pool.map(function, roles)))


def stage(role, lab, password):
    if remote(role, lab, "hostname -s") != name(role):
        raise RuntimeError("The remote guest hostname does not match the Terraform lab role.")
    files = {
        "compose.yaml": GATEWAY_DB if role == "gateway" else API,
        ".env.drill": f"NOTICES_DB_PASSWORD={password}\n",
        "bootstrap.sh": (ROOT / "deploy" / "bootstrap-notice-vm.sh").read_bytes().replace(b"\r\n", b"\n"),
    }
    app_files = ("schema.sql",) if role == "gateway" else API_IMAGE_FILES
    for file in app_files:
        files[f"notice-api/{file}"] = (ROOT / "notice-api" / file).read_bytes()
    remote(role, lab, 'install -d -m 700 "$HOME/infra-notices-failover"; ' + APP + " && tar -xf -",
           payload=archive(files))
    remote(role, lab, APP + " && bash bootstrap.sh", timeout=200)
    if role == "gateway":
        remote(role, lab, "sudo -n apt-get update -o Acquire::Retries=2 && sudo -n env "
               "DEBIAN_FRONTEND=noninteractive apt-get install -y haproxy", timeout=150)
    remote(role, lab, APP + " && " + COMPOSE + " up --build -d", timeout=175)
    print(f"{role}: lab containers started.", flush=True)


def tunnel_files(lab):
    private = addresses(lab)
    pub = remote("gateway", lab,
                 f"test -f {LAB_KEY} || ssh-keygen -q -t ed25519 -N '' -C notice-failover-tunnel -f {LAB_KEY}; "
                 f"cat {LAB_KEY}.pub")
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ notice-failover-tunnel", pub):
        raise RuntimeError("Unexpected gateway public key format.")
    host_keys = []
    units = {}
    for role, port in BACKENDS.items():
        host_key = remote(role, lab, "cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub")
        if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", host_key):
            raise RuntimeError("Unexpected backend host key format.")
        host_keys.append(f"{name(role)} {host_key}\n")
        auth = (f'from="{private["gateway"]}",restrict,port-forwarding,command="/usr/bin/false",'
                f'permitopen="127.0.0.1:18080",permitlisten="127.0.0.1:{PG_PORT}" {pub}')
        argument = shlex.quote(auth)
        remote(role, lab, f"grep -Fqx -- {argument} ~/.ssh/authorized_keys || printf '%s\\n' "
               f"{argument} >> ~/.ssh/authorized_keys")
        options = (f"-o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes "
                   f"-o UserKnownHostsFile={LAB_HOSTS} -o HostKeyAlias={name(role)} -o ConnectTimeout=4 "
                   "-o ServerAliveInterval=2 -o ServerAliveCountMax=2")
        units[f"notice-fo-{role}.service"] = (
            "[Unit]\nDescription=Notice failover lab backend tunnel\nWants=network-online.target\n"
            "After=network-online.target\n[Service]\nUser=ubuntu\n"
            f"ExecStart=/usr/bin/ssh -N {options} -i {LAB_KEY} "
            f"-L 127.0.0.1:{port}:127.0.0.1:18080 -R 127.0.0.1:{PG_PORT}:127.0.0.1:{PG_PORT} "
            f"ubuntu@{private[role]}\nRestart=always\nRestartSec=1\n[Install]\nWantedBy=multi-user.target\n"
        )
    bundle = {"known-hosts": "".join(host_keys), "haproxy.cfg": HAPROXY, **units}
    remote("gateway", lab, APP + " && tar -xf - && install -m 600 known-hosts " + LAB_HOSTS +
           " && sudo -n install -m 644 notice-fo-api-*.service /etc/systemd/system/ && sudo -n systemctl daemon-reload"
           " && sudo -n systemctl enable --now notice-fo-api-a.service notice-fo-api-b.service"
           " && sudo -n haproxy -c -f haproxy.cfg && sudo -n install -m 644 haproxy.cfg /etc/haproxy/haproxy.cfg"
           " && sudo -n systemctl enable haproxy && sudo -n systemctl restart haproxy", payload=archive(bundle))


def http(path):
    start = time.monotonic()
    connection = HTTPConnection("127.0.0.1", PORT, timeout=2.5)
    result = {"sent_at": timestamp(), "path": path}
    try:
        connection.request("GET", path, headers={"Connection": "close"})
        with connection.getresponse() as response:
            result.update(status=response.status, backend=response.getheader("X-Notice-Backend"),
                          request_id=response.getheader("X-Request-ID"))
            response.read()
    except (OSError, HTTPException) as exc:
        result.update(status=None, error=type(exc).__name__)
    finally:
        connection.close()
    result.update(at=timestamp(), ms=round((time.monotonic() - start) * 1000, 3))
    return result


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def wait_backends(lab, deadline_s=40):
    deadline = time.monotonic() + deadline_s
    seen = set()
    while time.monotonic() < deadline:
        result = http("/health/ready")
        if result["status"] == 200 and result.get("backend") in BACKENDS:
            seen.add(result["backend"])
            if seen == set(BACKENDS):
                return sorted(seen)
        time.sleep(0.3)
    flags = {role: remote("gateway", lab,
                          f"systemctl show -p ActiveState --value notice-fo-{role}.service")
             for role in BACKENDS}
    raise RuntimeError(f"Both API backends did not become ready ({flags}).")


def deploy(lab):
    secret = LOCAL / "lab-db-password"
    if not secret.exists():
        with secret.open("x", encoding="ascii") as handle:
            handle.write(secrets.token_hex(32))
    password = secret.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[a-f0-9]{64}", password):
        raise RuntimeError("Invalid lab DB credential file.")
    # Trust-on-first-use writes to one Windows known-hosts file. Do those writes serially.
    for role in ROLES:
        wait_ssh(connection(role, lab, first=True), seconds=145)
    parallel(ROLES, lambda role: stage(role, lab, password))
    tunnel_files(lab)
    tunnel = open_tunnel(connection("gateway", lab), PORT)
    try:
        print(json.dumps({"ready_backends": wait_backends(lab)}))
    finally:
        close_tunnel(tunnel)


def user_tunnel(lab):
    tunnel = open_tunnel(connection("gateway", lab), PORT)
    try:
        print(f"Open http://127.0.0.1:{PORT}/docs. Press Ctrl+C to close.", flush=True)
        tunnel.wait()
    except KeyboardInterrupt:
        pass
    finally:
        close_tunnel(tunnel)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["deploy"]:
            deploy(nodes())
        elif sys.argv[1:] == ["tunnel"]:
            user_tunnel(nodes())
        else:
            raise RuntimeError("Use deploy or tunnel.")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        detail = f" {exc}" if isinstance(exc, RuntimeError) else ""
        print(f"Lab operation stopped ({type(exc).__name__}).{detail}", file=sys.stderr)
        raise SystemExit(1)

