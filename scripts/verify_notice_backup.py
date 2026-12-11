"""Back up the Solid Cloud notice DB and verify an isolated local restore."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import re
import shlex
import subprocess
import time
from uuid import uuid4

from deploy_notice_vm import APP_DIR, COMPOSE, ROOT, ssh_args
from measure_notice_baseline import PATH, close_tunnel, get, open_tunnel, succeeded
from measure_notice_db_drill import prepare_services


IMAGE = "postgres:17.11"
PSQL = ("psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "notices", "-d", "notices")
SOURCE_PORT = 18093
NOTICE_ID = 1
SQL_FIELDS = """
WITH checks AS (
    SELECT count(*) AS count, coalesce(bool_and(
        (title ~ '^Solid Cloud 배포 검증 [0-9a-f]{{8}}$'
         AND body = 'VPN 및 SSH 터널을 통한 등록·조회 확인')
        OR (title ~ '^S2 배포 검증 [0-9a-f]{{8}}$'
         AND body = '연결 풀 등록·조회 검증용 더미')
    ), false) AS fixture_only
    FROM public.notices
)
SELECT json_build_object(
    'snapshot', {snapshot},
    'reference_at_utc', to_char(statement_timestamp() AT TIME ZONE 'UTC',
                                'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'server_version', current_setting('server_version'),
    'server_version_num', current_setting('server_version_num'),
    'tables_expected', (
        SELECT array_agg(schemaname || '.' || tablename ORDER BY schemaname, tablename)
        FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
    ) = ARRAY['public.notices'],
    'count', checks.count,
    'fixture_only', checks.fixture_only,
    'notice', (SELECT json_build_object(
        'id', id,
        'title', encode(sha256(convert_to(title, 'UTF8')), 'hex'),
        'body', encode(sha256(convert_to(body, 'UTF8')), 'hex'),
        'created_at', extract(epoch FROM created_at)::text
    ) FROM public.notices WHERE id = {notice_id})
) FROM checks;
"""


def run(args, *, payload=None, stdout=subprocess.PIPE, timeout=20):
    return subprocess.run(
        args, input=payload, stdout=stdout, stderr=subprocess.PIPE,
        check=True, timeout=timeout,
    ).stdout


def docker(*args, **kwargs):
    return run(["docker", *args], **kwargs)


def vm_db(connection, *args):
    ssh, target = connection
    return [*ssh, target, f"{APP_DIR} && {COMPOSE} exec -T db {shlex.join(args)}"]


def comparison_sql(snapshot):
    # The doubled regex braces in SQL_FIELDS survive Python's template substitution.
    return SQL_FIELDS.format(snapshot=snapshot, notice_id=NOTICE_ID).encode("utf-8")


def backup(connection, archive, report):
    # The exporting transaction must stay open until pg_dump imports its snapshot.
    prepared = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n".encode()
    temporary_archive = archive.with_suffix(".partial")
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with subprocess.Popen(vm_db(connection, *PSQL), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as holder:
            try:
                holder.stdin.write(prepared + comparison_sql("pg_export_snapshot()"))
                holder.stdin.flush()
                line = pool.submit(holder.stdout.readline).result(timeout=20)
                source = json.loads(line)
                if not source["tables_expected"] or not source["fixture_only"] or not source["notice"]:
                    raise RuntimeError("Source includes data outside the known assignment fixtures.")
                if source["server_version_num"] != "170011":
                    raise RuntimeError("The source version differs from the local restore image.")
                snapshot = source["snapshot"]
                if not re.fullmatch(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+", snapshot):
                    raise RuntimeError("The database did not export an expected snapshot identifier.")
                report["source"] = {key: source[key] for key in (
                    "count", "reference_at_utc", "server_version", "fixture_only",
                )}
                report["stage"] = "pg_dump"
                with temporary_archive.open("xb") as stream:
                    run(vm_db(connection, "pg_dump", "-U", "notices", "-d", "notices", "--format=custom",
                              f"--snapshot={snapshot}"), stdout=stream, timeout=60)
                with temporary_archive.open("rb") as stream:
                    if stream.read(5) != b"PGDMP":
                        raise RuntimeError("The dump is missing the PostgreSQL archive signature.")
                temporary_archive.replace(archive)
                report["archive"] = {
                    "format": "custom", "relative_path": archive.relative_to(ROOT).as_posix(),
                    "bytes": archive.stat().st_size, "pg_dump_exit_code": 0,
                }
            finally:
                # Closing the session ends its read-only transaction.
                holder.stdin.close()
                try:
                    holder.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    holder.kill()
                    holder.wait()
    finally:
        pool.shutdown()
        temporary_archive.unlink(missing_ok=True)
    return source


def wait_for_postgres(container):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        try:
            docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "notices", "-d", "notices")
            return
        except subprocess.CalledProcessError:
            time.sleep(1)
    raise RuntimeError("The isolated PostgreSQL did not become ready.")


def restore(archive, source, report):
    name = "notice-restore-" + uuid4().hex[:12]
    volume = name + "-data"
    container = None
    volume_created = False
    report["isolation"] = {"container": name, "volume": volume}
    try:
        if docker("volume", "ls", "--format", "{{.Name}}").decode().splitlines().count(volume):
            raise RuntimeError("The generated restore volume name already exists.")
        docker("volume", "create", "--label", f"notice-restore={name}", volume)
        volume_created = True
        container = docker(
            "run", "-d", "--pull", "never", "--name", name, "--network", "none",
            "--env", "POSTGRES_DB=notices", "--env", "POSTGRES_USER=notices",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust",
            "--mount", f"type=volume,source={volume},target=/var/lib/postgresql/data", IMAGE,
        ).decode().strip()
        wait_for_postgres(container)
        config = json.loads(docker("inspect", "--format", "{{json .HostConfig}}", container))
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", container))
        isolation = config["NetworkMode"] == "none" and not config["PortBindings"] and [
            (item.get("Name"), item["Destination"]) for item in mounts
        ] == [(volume, "/var/lib/postgresql/data")]
        empty = docker("exec", container, *PSQL, "-c",
                       "SELECT current_setting('server_version_num') || ':' || count(*) "
                       "FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema');"
                       ).decode().strip() == f"{source['server_version_num']}:0"
        if not isolation or not empty:
            raise RuntimeError("Restore target isolation, version, or empty schema check failed.")
        report["isolation"].update(network_none=True, host_ports=0, empty_schema_before=True)

        report["stage"] = "pg_restore_list"
        dump_path = "/tmp/notice-restore.dump"
        docker("cp", str(archive), f"{container}:{dump_path}")
        listing = docker("exec", container, "pg_restore", "--list", dump_path)
        if b"TABLE DATA public notices " not in listing:
            raise RuntimeError("Notice table data is missing from the archive catalog.")
        report["archive"]["pg_restore_list_exit_code"] = 0

        report["stage"] = "pg_restore"
        docker("exec", container, "pg_restore", "--single-transaction", "--no-owner", "--no-acl",
               "-U", "notices", "-d", "notices", dump_path, timeout=60)
        report["restore_exit_code"] = 0
        restored = json.loads(docker("exec", "-i", container, *PSQL, payload=comparison_sql("NULL")))
        report["restored"] = {"count": restored["count"], "server_version": restored["server_version"]}
        report["notice_id"] = NOTICE_ID
        report["matching_fields"] = {
            key: restored["notice"] is not None and source["notice"][key] == restored["notice"][key]
            for key in ("id", "title", "body", "created_at")
        }
        if restored["count"] != source["count"] or not all(report["matching_fields"].values()):
            raise RuntimeError("Restored notice data did not match the source snapshot.")
    finally:
        if container:
            docker("rm", "-f", container)
            report["isolation"]["container_removed"] = True
        if volume_created:
            docker("volume", "rm", volume)
            report["isolation"]["volume_removed"] = True


def source_health(connection):
    _, services = prepare_services(connection)
    tunnel = open_tunnel(connection, SOURCE_PORT)
    try:
        routes = {"live": "/health/live", "ready": "/health/ready", "list": PATH, "version": "/version"}
        checks = {key: get(SOURCE_PORT, path, read_version=key == "version") for key, path in routes.items()}
        if not all(map(succeeded, checks.values())):
            raise RuntimeError("Source API failed a health or notice list check.")
        return {
            "container_health": {key: row["health"] for key, row in services.items()},
            "http_status": {key: row["status"] for key, row in checks.items()},
            "api_version": checks["version"]["version"],
        }, services
    finally:
        close_tunnel(tunnel)


def main():
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / "evidence" / "notice-service-vm" / "backup-restore" / run_id / "verification.json"
    archive = ROOT / ".local" / "notice-backups" / run_id / "notices.dump"
    output.parent.mkdir(parents=True, exist_ok=False)
    report = {"verified": False, "stage": "preflight"}
    try:
        docker("image", "inspect", IMAGE)
        connection = ssh_args()
        report["source_before"], before = source_health(connection)
        archive.parent.mkdir(parents=True, exist_ok=False)
        report["stage"] = "source_snapshot"
        source = backup(connection, archive, report)
        with archive.open("rb") as stream:
            report["archive"]["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        print("Source backup captured. Restoring to a new local PostgreSQL instance.", flush=True)
        report["stage"] = "empty_restore_target"
        try:
            restore(archive, source, report)
        finally:
            report["source_after"], after = source_health(connection)
            report["source_unchanged"] = {
                f"{service}_{field}": before[service][field] == after[service][field]
                for service in before for field in ("id", "started_at", "volumes")
            }
        if not all(report["source_unchanged"].values()):
            raise RuntimeError("Source containers or mounts changed during the drill.")
        report.update(verified=True, stage="completed")
        print(f"Notice count: {source['count']} -> {report['restored']['count']}; notice {NOTICE_ID} verified.")
    except (OSError, RuntimeError, ValueError, TimeoutError, subprocess.SubprocessError) as error:
        report["error"] = type(error).__name__
        if isinstance(error, subprocess.CalledProcessError):
            report["exit_code"] = error.returncode
        elif isinstance(error, RuntimeError):
            report["reason"] = str(error)
        print(f"Verification stopped at {report['stage']} ({report['error']}).", flush=True)
    finally:
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(output.relative_to(ROOT), flush=True)
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
