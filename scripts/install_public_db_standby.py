"""Install a read-only public notice replica on the existing Solid Cloud standby VM."""
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
from time import monotonic, sleep

from deploy_notice_vm import ROOT, run_remote, ssh_args
from notice_failover import archive
from notice_ha_lab import nodes, remote

DIRECTORY = "/usr/local/lib/notice-public-standby"
SECRET_DIR = ROOT / ".local" / "public-db-standby"
SECRETS = ("relay-token", "replication-password", "reader-password")
IMAGE = "postgres:17.11"

PROXY = """#!/bin/bash
set -euo pipefail
while true; do
    address=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' infra-notices-db-1 2>/dev/null) || address=
    [[ "$address" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+$ ]] && break
    sleep 1
done
exec /usr/lib/systemd/systemd-socket-proxyd --exit-idle-time=2s "$address:5432"
"""
SOCKET = """[Unit]
Description=Loopback endpoint for public notice WAL replication
[Socket]
ListenStream=127.0.0.1:25450
TriggerLimitIntervalSec=0
[Install]
WantedBy=sockets.target
"""
PROXY_SERVICE = """[Unit]
Description=Forward the private WAL connection to the base DB container
After=docker.service
StartLimitIntervalSec=0
[Service]
ExecStart=/usr/local/lib/notice-public-standby/wal-proxy
NoNewPrivileges=yes
"""
RELAY_SERVICE = """[Unit]
Description=Public read-only route from the PostgreSQL standby
After=network-online.target docker.service
Wants=network-online.target
[Service]
Type=simple
DynamicUser=yes
StateDirectory=notice-public-standby
Environment=HOME=/var/lib/notice-public-standby FESTIVAL_STANDBY=1
LoadCredential=sync-token:/etc/notice-public-standby/relay-token
ExecStart=/usr/bin/python3 -B -s /usr/local/lib/notice-public-standby/serve_festival_public.py
Restart=on-failure
RestartSec=25
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
[Install]
WantedBy=multi-user.target
"""

def read_or_create(name):
    path = SECRET_DIR / name
    if not path.exists():
        with path.open("x", encoding="ascii") as handle:
            handle.write(secrets.token_hex(32) + "\n")
    value = path.read_text(encoding="ascii").strip()
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Unexpected credential format")
    return value

def source_sql(repl, reader):
    return f"""
BEGIN;
DO $provision$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'festival_public_repl') THEN
    CREATE ROLE festival_public_repl LOGIN REPLICATION PASSWORD '{repl}';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'festival_public_reader') THEN
    CREATE ROLE festival_public_reader LOGIN PASSWORD '{reader}';
  END IF;
END
$provision$;
CREATE SCHEMA IF NOT EXISTS festival_public_read;
CREATE OR REPLACE VIEW festival_public_read.notices WITH (security_barrier=true) AS
  SELECT id, title, body, created_at FROM public.notices WHERE title LIKE '[공개]%';
REVOKE ALL ON SCHEMA festival_public_read FROM PUBLIC;
GRANT CONNECT ON DATABASE notices TO festival_public_reader;
GRANT USAGE ON SCHEMA festival_public_read TO festival_public_reader;
GRANT SELECT ON festival_public_read.notices TO festival_public_reader;
ALTER ROLE festival_public_reader IN DATABASE notices SET search_path TO festival_public_read, pg_catalog;
ALTER ROLE festival_public_reader IN DATABASE notices SET default_transaction_read_only TO on;
COMMIT;
"""

def primary_setup(connection, public_key, standby_ip, sql):
    auth = (f'from="{standby_ip}",restrict,port-forwarding,command="/usr/bin/false",'
            f'permitopen="127.0.0.1:25450" {public_key}')
    installer = rf"""set -eu
test "$(hostname -s)" = infra-notices-vm
test -x /usr/lib/systemd/systemd-socket-proxyd
umask 077
stage=$(mktemp -d)
trap 'rm -f "$stage"/wal-proxy "$stage"/notice-public-wal.socket "$stage"/notice-public-wal.service "$stage"/roles.sql; rmdir "$stage"' EXIT
tar -xf - -C "$stage"
sudo -n install -d -m 755 {DIRECTORY}
sudo -n install -m 755 "$stage/wal-proxy" {DIRECTORY}/wal-proxy
sudo -n install -m 644 "$stage"/notice-public-wal.* /etc/systemd/system/
sudo -n docker exec -i infra-notices-db-1 psql -Xq -U notices -d notices -v ON_ERROR_STOP=1 < "$stage/roles.sql"
sudo -n docker exec -u postgres infra-notices-db-1 sh -ec '
    hba="$PGDATA/pg_hba.conf"
    rule="host replication festival_public_repl all scram-sha-256"
    if ! grep -Fxq "$rule" "$hba"; then
        temp=$(mktemp "$PGDATA/public-repl-hba.XXXXXXXX")
        {{ printf "%s\n" "$rule"; cat "$hba"; }} > "$temp"
        mv "$temp" "$hba"
    fi
'
sudo -n docker exec infra-notices-db-1 psql -XAtq -U notices -d notices -v ON_ERROR_STOP=1 -c "SELECT pg_reload_conf()" | grep -Fxq t
grep -Fqx -- {shlex.quote(auth)} ~/.ssh/authorized_keys || printf '%s\n' {shlex.quote(auth)} >> ~/.ssh/authorized_keys
sudo -n systemctl daemon-reload
sudo -n systemctl enable --now notice-public-wal.socket >/dev/null
systemctl is-active --quiet notice-public-wal.socket
"""
    ssh, host = connection
    subprocess.run([*ssh, host, "bash -c " + shlex.quote(installer)], input=archive({
        "wal-proxy": PROXY, "notice-public-wal.socket": SOCKET,
        "notice-public-wal.service": PROXY_SERVICE, "roles.sql": sql,
    }), timeout=40, capture_output=True, check=True)

def standby_tunnel(address):
    return f"""[Unit]
Description=Private WAL connection from public notice standby to primary
After=network-online.target
Wants=network-online.target
[Service]
User=ubuntu
ExecStart=/usr/bin/ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o HostKeyAlias=notice-public-origin -o UserKnownHostsFile=/home/ubuntu/.ssh/notice-public-origin.host -o ServerAliveInterval=3 -o ServerAliveCountMax=2 -o ConnectTimeout=5 -i /home/ubuntu/.ssh/notice-public-wal -L 127.0.0.1:25453:127.0.0.1:25450 ubuntu@{address}
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
"""

def standby_setup(lab, address, fingerprint, relay, repl, reader):
    script = rf"""set -eu
test "$(hostname -s)" = infra-notices-ha-standby
umask 077
sudo -n install -d -m 755 {DIRECTORY}
sudo -n install -d -m 700 /etc/notice-public-standby
stage=$(mktemp -d)
trap 'rm -f "$stage"/*; rmdir "$stage"' EXIT
tar -xf - -C "$stage"
install -m 600 "$stage/origin.host" ~/.ssh/notice-public-origin.host
sudo -n install -m 600 "$stage/relay-token" "$stage/repl.env" "$stage/reader.env" /etc/notice-public-standby/
sudo -n install -m 644 "$stage/"*.py {DIRECTORY}/
sudo -n install -m 644 "$stage/"*.service /etc/systemd/system/
ssh-keyscan -T 6 -t ed25519 localhost.run > "$stage/localhost-run.known_hosts" 2>/dev/null
test "$(ssh-keygen -E sha256 -lf "$stage/localhost-run.known_hosts" | awk '{{print $2}}' | sort -u)" = 'SHA256:pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM'
sudo -n install -m 644 "$stage/localhost-run.known_hosts" {DIRECTORY}/
sudo -n systemctl daemon-reload
sudo -n systemctl enable --now notice-public-wal-link.service >/dev/null
for wait in $(seq 1 12); do
    ss -Hlnt 'sport = :25453' | grep -q '127.0.0.1' && break
    sleep 1
done
ss -Hlnt 'sport = :25453' | grep -q '127.0.0.1'
if ! sudo -n docker container inspect notice-public-replica >/dev/null 2>&1; then
    store=notice-public-replica-data
    sudo -n docker run --rm --network host --env-file /etc/notice-public-standby/repl.env \
        -v "$store:/replica" {IMAGE} bash -ec '
          chown postgres:postgres /replica
          chmod 700 /replica
          test -f /replica/standby.signal && exit 0
          test -z "$(ls -A /replica)"
          export PGCONNECT_TIMEOUT=5 PGPASSWORD="$WAL_PASSWORD"
          gosu postgres pg_basebackup -h 127.0.0.1 -p 25453 -U festival_public_repl -D /replica -X stream -w
          printf "%s\n" "127.0.0.1:25453:replication:festival_public_repl:$WAL_PASSWORD" > /replica/.walpass
          chown postgres:postgres /replica/.walpass
          chmod 600 /replica/.walpass
          printf "%s\n" "local all notices trust" "host notices festival_public_reader 127.0.0.1/32 scram-sha-256" > /replica/pg_hba.conf
          touch /replica/standby.signal
        '
    sudo -n docker run -d --restart unless-stopped --network host --name notice-public-replica \
        -v "$store:/var/lib/postgresql/data" {IMAGE} postgres -p 25454 \
        -c listen_addresses=127.0.0.1 -c hot_standby=on \
        -c 'primary_conninfo=host=127.0.0.1 port=25453 user=festival_public_repl passfile=/var/lib/postgresql/data/.walpass application_name=festival_public_standby' >/dev/null
fi
if ! sudo -n docker container inspect notice-public-replica-api >/dev/null 2>&1; then
    app=$(sudo -n docker inspect --format '{{{{.Config.Image}}}}' notices-ha-api-1)
    test -n "$app"
    sudo -n docker run -d --restart unless-stopped --network host --name notice-public-replica-api \
      --env-file /etc/notice-public-standby/reader.env "$app" \
      python -m uvicorn app:app --host 127.0.0.1 --port 18112 --no-access-log >/dev/null
fi
"""
    files = {name: (ROOT / "scripts" / name).read_bytes() for name in (
        "serve_festival_public.py", "notice_festival_relay.py", "festival_notice_write.py", "notice_review_publish.py",
    )}
    files.update({
        "notice-public-wal-link.service": standby_tunnel(address),
        "notice-public-standby.service": RELAY_SERVICE,
        "origin.host": f"notice-public-origin {fingerprint}\n",
        "relay-token": relay + "\n",
        "repl.env": f"WAL_PASSWORD={repl}\n",
        "reader.env": "PGHOST=127.0.0.1\nPGPORT=25454\nPGUSER=festival_public_reader\n"
                      f"PGPASSWORD={reader}\nPGDATABASE=notices\nNOTICES_DB_POOL_SIZE=2\n",
    })
    remote("standby", lab, "bash -c " + shlex.quote(script), payload=archive(files), timeout=145)

def confirm(lab):
    check = """sudo -n docker exec notice-public-replica psql -XAt -U notices -d notices -p 25454 -c 'select pg_is_in_recovery(), status from pg_stat_wal_receiver' | grep -Fxq 't|streaming'
curl -fsS --max-time 3 http://127.0.0.1:18112/health/ready >/dev/null
"""
    deadline = monotonic() + 50
    while monotonic() < deadline:
        try:
            remote("standby", lab, "set -e; " + check, timeout=9)
            print("Standby is in read-only recovery, WAL receiver is streaming, and its API is ready.", flush=True)
            return
        except RuntimeError:
            sleep(2)
    raise RuntimeError("The standby did not confirm streaming and API readiness.")

def main():
    target = sys.argv[1] if len(sys.argv) == 2 else "prepare"
    lab = nodes()
    if target == "confirm":
        confirm(lab)
        return
    if target == "expose":
        confirm(lab)
        remote("standby", lab, "test $(hostname -s) = infra-notices-ha-standby && "
               "sudo -n systemctl enable --now notice-public-standby.service", timeout=15)
        print("The read-only standby registration service is active.", flush=True)
        return
    if target != "prepare":
        raise ValueError("Use prepare, expose, or confirm.")
    SECRET_DIR.mkdir(parents=True, exist_ok=True)
    relay, repl, reader = (read_or_create(name) for name in SECRETS)
    source = ssh_args()
    primary = source[1].split("@")[1]
    fingerprint = run_remote(source, "cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub",
                             capture=True, timeout=10).strip()
    public_key = remote("standby", lab, "test $(hostname -s) = infra-notices-ha-standby && "
                        "(test -s ~/.ssh/notice-public-wal.pub || "
                        "ssh-keygen -qt ed25519 -N '' -C notice-public-wal -f ~/.ssh/notice-public-wal) && "
                        "cat ~/.ssh/notice-public-wal.pub")
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", fingerprint) or not re.fullmatch(
        r"ssh-ed25519 [A-Za-z0-9+/=]+ notice-public-wal", public_key
    ):
        raise RuntimeError("Unexpected SSH public key format.")
    primary_setup(source, public_key, lab["standby"]["private_ip"], source_sql(repl, reader))
    print("Primary is live and the separate WAL socket has been set up.", flush=True)
    standby_setup(lab, primary, fingerprint, relay, repl, reader)
    confirm(lab)

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"{type(error).__name__}: {error}" if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__,
              file=sys.stderr)
        raise SystemExit(1)
