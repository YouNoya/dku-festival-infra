"""Verify automatic PostgreSQL failover in an isolated Compose project."""
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep


ROOT = Path(__file__).resolve().parents[1]
DOCKER = ["docker", "--context", "desktop-linux"]
ETCD = "quay.io/coreos/etcd:v3.5.24"
PROXY = "haproxy:3.2.12-alpine"
PATRONI = "notice-patroni-test:4.1.5-pg17.11"
NODES = ("a", "b")
DCS = ("etcd1", "etcd2", "etcd3")
LIST = "/notices?page=1&page_size=20"


def patroni_config(node, replication_password, app_password):
    database = "pg-" + node
    return {
        "scope": "notice-auto", "namespace": "/notice-auto/", "name": database,
        "restapi": {"listen": "0.0.0.0:8008", "connect_address": f"{database}:8008"},
        "etcd3": {"hosts": [f"{name}:2379" for name in DCS]},
        "bootstrap": {
            "dcs": {"ttl": 20, "loop_wait": 3, "retry_timeout": 5,
                    "maximum_lag_on_failover": 1048576,
                    "postgresql": {"use_pg_rewind": True, "parameters": {"wal_log_hints": "on"}}},
            "initdb": [{"encoding": "UTF8"}, "data-checksums"],
            "pg_hba": [
                "local all all trust",
                "host all all 0.0.0.0/0 scram-sha-256",
                "host replication replicator 0.0.0.0/0 scram-sha-256",
            ],
        },
        "postgresql": {
            "listen": "0.0.0.0:5432", "connect_address": f"{database}:5432",
            "data_dir": "/var/lib/postgresql/data/patroni",
            "authentication": {
                "replication": {"username": "replicator", "password": replication_password},
                "superuser": {"username": "postgres", "password": app_password},
            },
        },
    }


def prepare(directory):
    app_password = secrets.token_hex(24)
    replication_password = secrets.token_hex(24)
    project = "notice-auto-" + secrets.token_hex(5)
    peers = ",".join(f"{name}=http://{name}:2380" for name in DCS)
    services = {}
    volumes = {}
    for name in DCS:
        volume = name + "-data"
        volumes[volume] = {}
        services[name] = {
            "image": ETCD, "volumes": [f"{volume}:/etcd-data"],
            "environment": {
                "ETCD_NAME": name, "ETCD_DATA_DIR": "/etcd-data",
                "ETCD_LISTEN_CLIENT_URLS": "http://0.0.0.0:2379",
                "ETCD_ADVERTISE_CLIENT_URLS": f"http://{name}:2379",
                "ETCD_LISTEN_PEER_URLS": "http://0.0.0.0:2380",
                "ETCD_INITIAL_ADVERTISE_PEER_URLS": f"http://{name}:2380",
                "ETCD_INITIAL_CLUSTER": peers, "ETCD_INITIAL_CLUSTER_TOKEN": project,
                "ETCD_INITIAL_CLUSTER_STATE": "new",
            },
            "entrypoint": ["/usr/local/bin/etcd"],
        }
    for node in NODES:
        database = f"pg-{node}"
        volume = database + "-data"
        volumes[volume] = {}
        config = directory / f"{database}.json"
        config.write_text(json.dumps(patroni_config(node, replication_password, app_password)),
                          encoding="utf-8")
        services[database] = {
            "image": PATRONI, "command": ["/etc/patroni.json"],
            "volumes": [f"{volume}:/var/lib/postgresql/data", f"{config.as_posix()}:/etc/patroni.json:ro"],
        }
        services[f"api-{node}"] = {
            "build": (ROOT / "notice-api").as_posix(),
            "image": project + "-api",
            "environment": {"PGHOST": database, "PGDATABASE": "notices",
                            "PGUSER": "postgres", "PGPASSWORD": app_password,
                            "PGTARGETSESSIONATTRS": "read-write", "NOTICES_DB_POOL_SIZE": "4"},
        }
    haproxy = directory / "haproxy.cfg"
    haproxy.write_text("""defaults
    mode http
    timeout connect 1s
    timeout client 5s
    timeout server 4s

frontend notices
    bind :8080
    default_backend apis

backend apis
    option httpchk GET /health/ready
    http-check expect status 200
    default-server inter 1s fall 2 rise 2
    http-response set-header X-Notice-Backend %[srv_name]
    server a api-a:8000 check
    server b api-b:8000 check
""", encoding="ascii", newline="\n")
    services["entry"] = {"image": PROXY, "ports": ["127.0.0.1::8080"],
                         "volumes": [f"{haproxy.as_posix()}:/usr/local/etc/haproxy/haproxy.cfg:ro"]}
    config_file = directory / "compose.json"
    config_file.write_text(json.dumps({"services": services, "volumes": volumes}), encoding="utf-8")
    return project, config_file


def command(args, *, input_text=None, timeout=75):
    output = subprocess.run(args, input=input_text, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    if output.returncode:
        raise RuntimeError(f"{args[-1]} failed ({output.returncode}): {output.stderr[-750:]}")
    return output.stdout.strip()


def wait(check, label, timeout=65):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, RuntimeError, HTTPException, ValueError):
            pass
        sleep(0.4)
    raise RuntimeError(f"Timed out checking {label}.")


def request(port, path, payload=None):
    client = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        if payload is None:
            client.request("GET", path)
        else:
            client.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
        with client.getresponse() as response:
            body = response.read()
            return response.status, response.getheader("X-Notice-Backend"), body
    finally:
        client.close()


def sql(compose, node, statement, database="notices"):
    return command([*compose, "exec", "-T", f"pg-{node}", "psql", "-XAt", "-U", "postgres",
                    "-d", database, "-v", "ON_ERROR_STOP=1"], input_text=statement, timeout=8)


def pair_roles(compose):
    return {node: sql(compose, node, "SELECT pg_is_in_recovery();", "postgres") for node in NODES}


def read_fixture(port, notice_id, backend):
    code, actual_backend, body = request(port, f"/notices/{notice_id}")
    return code == 200 and actual_backend == backend and json.loads(body).get("id") == notice_id


def write_fixture(port, title):
    code, backend, body = request(port, "/notices", {"title": title, "body": "Synthetic failover fixture"})
    if code != 201:
        raise RuntimeError(f"Fixture registration returned HTTP {code}.")
    return backend, int(json.loads(body)["id"])


def cluster_ready(compose):
    output = command([*compose, "exec", "-T", "etcd1", "etcdctl", "endpoint", "health", "--cluster",
                      "-w", "json"], timeout=10)
    return len([row for row in json.loads(output) if row["health"]]) == 3


def run(compose, report):
    report["stage"] = "compose_up"
    command([*compose, "up", "-d", "--build"], timeout=180)
    wait(lambda: cluster_ready(compose), "the three etcd members")
    report["etcd_healthy_before_failure"] = 3
    report["stage"] = "database_bootstrap"

    report["before_roles"] = roles = wait(lambda: pair_roles(compose), "both PostgreSQL roles")
    if sorted(roles.values()) != ["f", "t"]:
        raise RuntimeError("Exactly one initial primary and one replica are required.")
    leader = next(node for node in NODES if roles[node] == "f")
    survivor = next(node for node in NODES if node != leader)
    sql(compose, leader, "CREATE DATABASE notices;", "postgres")
    sql(compose, leader, (ROOT / "notice-api" / "schema.sql").read_text(encoding="utf-8"))
    listener = command([*compose, "port", "entry", "8080"])
    if not listener.startswith("127.0.0.1:"):
        raise RuntimeError("The HTTP entry point must be loopback-only.")
    port = int(listener.rsplit(":", 1)[1])
    wait(lambda: request(port, "/health/ready")[:2] == (200, leader), "the frontend ready on primary")
    registered_by, fixture_id = write_fixture(port, "Original notice")
    if registered_by != leader:
        raise RuntimeError("Unexpected API handled the original write.")
    wait(lambda: sql(compose, survivor, f"SELECT count(*) FROM notices WHERE id={fixture_id};") == "1",
         "original notice replicated")
    report["before_notice_id"] = fixture_id
    report["original_record_preconfirmed_on_replica"] = True

    report["stage"] = "automatic_failover"
    start = monotonic()
    stopped = subprocess.Popen([*compose, "stop", "-t", "0", f"pg-{leader}", f"api-{leader}", "etcd1"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    samples = []
    confirmation = 0
    while monotonic() - start < 68:
        try:
            code, backend, body = request(port, f"/notices/{fixture_id}")
            good = code == 200 and backend == survivor and json.loads(body).get("id") == fixture_id
        except (OSError, HTTPException, ValueError):
            code, backend, good = None, None, False
        samples.append({"elapsed_s": round(monotonic() - start, 3), "status": code,
                        "backend": backend, "survivor_notice_verified": good})
        confirmation = confirmation + 1 if good else 0
        if confirmation == 3:
            break
        sleep(0.5)
    report["detail_samples"] = samples
    if stopped.wait(timeout=10) != 0 or confirmation != 3:
        raise RuntimeError("Automatic failover was not confirmed.")
    report["survivor"] = survivor
    report["automatic_promotion_without_operator"] = True
    report["stop_request_to_first_survivor_200_s"] = next(
        row["elapsed_s"] for row in samples if row["survivor_notice_verified"])
    report["stop_request_to_three_survivor_200_s"] = samples[-1]["elapsed_s"]
    report["routes_while_initial_leader_stopped"] = {
        path: list(request(port, path)[:2]) for path in (LIST, "/festival")
    }
    if any(result != [200, survivor] for result in report["routes_while_initial_leader_stopped"].values()):
        raise RuntimeError("All routes must continue serving through the survivor.")
    writer, new_id = write_fixture(port, "Notice after automatic failover")
    if writer != survivor or not read_fixture(port, new_id, survivor):
        raise RuntimeError("The new leader write was not visible through the same address.")
    report["new_notice_after_failover_id"] = new_id

    report["stage"] = "old_primary_rejoin"
    command([*compose, "start", "etcd1", f"pg-{leader}", f"api-{leader}"])
    report["after_roles"] = wait(
        lambda: roles if (roles := pair_roles(compose)) == {leader: "t", survivor: "f"} else None,
        "old primary rejoined as replica")
    wait(lambda: sql(compose, leader, f"SELECT count(*) FROM notices WHERE id={new_id};") == "1",
         "the new notice replicated back to the original VM")
    report["rejoined_replica_contains_new_record"] = True
    report["initial_primary_accepts_writes_after_rejoin"] = False
    print("Automatic promotion, recovery at the same address, and old-primary rejoin verified.", flush=True)
    report["stage"] = "complete"


@contextmanager
def isolated_trial():
    with TemporaryDirectory(prefix="notice-auto-") as name:
        project, config = prepare(Path(name))
        compose = [*DOCKER, "compose", "-p", project, "-f", str(config)]
        try:
            yield project, compose
        finally:
            command([*compose, "down", "--volumes", "--rmi", "local"], timeout=120)
            label = "label=com.docker.compose.project=" + project
            for kind, sub in (("containers", ["ps", "-aq"]), ("volumes", ["volume", "ls", "-q"]),
                              ("networks", ["network", "ls", "-q"])):
                if command([*DOCKER, *sub, "--filter", label]):
                    raise RuntimeError(f"Isolated trial left {kind} behind.")


def main():
    report = {"scope": "local-compose-only", "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "versions": {"patroni": "4.1.5", "postgres": "17.11", "etcd": "3.5.24", "haproxy": "3.2.12"},
              "verified": False}
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    evidence = ROOT / "evidence" / "notice-local" / "automatic-failover" / timestamp / "verification.json"
    evidence.parent.mkdir(parents=True)
    try:
        with isolated_trial() as (_, compose):
            run(compose, report)
        report["trial_resources_removed"] = True
        report["verified"] = True
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        report["failure_category"] = type(error).__name__
        print(error, file=sys.stderr)
        return 1
    finally:
        evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(evidence.relative_to(ROOT).as_posix(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
