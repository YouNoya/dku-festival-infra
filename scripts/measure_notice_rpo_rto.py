"""Measure a logical PostgreSQL restore in two disposable local databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from verify_notice_backup import IMAGE, PSQL, docker, wait_for_postgres

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = "/var/lib/postgresql/data"
LABEL = "notice-rpo-rto"


def summarize_durations(ticks):
    def seconds(start, end):
        return round((end - start) / 1_000_000_000, 6)

    left, right = ticks["snapshot_requested"], ticks["snapshot_confirmed"]
    point = (left + right) // 2
    fault = ticks["failure_declared"]
    return {
        "rpo_s": seconds(point, fault),
        "rpo_bounds_s": [seconds(right, fault), seconds(left, fault)],
        "rto_s": seconds(fault, ticks["recovery_verified"]),
        "target_prepare_s": seconds(fault, ticks["target_ready"]),
        "archive_stage_s": seconds(ticks["target_ready"], ticks["restore_started"]),
        "pg_restore_s": seconds(ticks["restore_started"], ticks["restore_finished"]),
        "sql_verification_s": seconds(ticks["restore_finished"], ticks["recovery_verified"]),
    }


def preflight():
    if os.environ.get("DOCKER_HOST"):
        raise RuntimeError("Use the local Docker context without a DOCKER_HOST override.")
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").decode().strip()
    if not endpoint.startswith("npipe:////./pipe/"):
        raise RuntimeError("The active Docker context must use a local Windows named pipe.")
    if docker("info", "--format", "{{.OSType}}").strip() != b"linux":
        raise RuntimeError("A local Linux Docker engine is required.")
    docker("image", "inspect", IMAGE)


def owned(kind, name):
    extra = ["--all"] if kind == "container" else []
    field = "{{.ID}}" if kind == "container" else "{{.Name}}"
    return docker(kind, "ls", *extra, "--filter", f"label={LABEL}={name}", "--format", field
                  ).decode().splitlines()


@contextmanager
def isolated_db(role, run_id, report):
    name = f"notice-dr-{run_id.lower()}-{role}"
    volume = name + "-data"
    info = report["isolation"][role] = {"network_none": False, "fresh_volume": False, "cleaned": False}
    if volume in docker("volume", "ls", "--format", "{{.Name}}").decode().splitlines() or owned("container", name):
        raise RuntimeError("An experiment resource name is already in use.")
    try:
        docker("volume", "create", "--label", f"{LABEL}={name}", volume)
        container = docker(
            "run", "-d", "--pull", "never", "--name", name, "--label", f"{LABEL}={name}", "--network", "none",
            "--env", "POSTGRES_DB=notices", "--env", "POSTGRES_USER=notices",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust",
            "--mount", f"type=volume,source={volume},target={DATA_DIR}", IMAGE,
        ).decode().strip()
        wait_for_postgres(container)
        mode = docker("inspect", "--format", "{{.HostConfig.NetworkMode}}", container).strip()
        ports = json.loads(docker("inspect", "--format", "{{json .HostConfig.PortBindings}}", container))
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", container))
        if mode != b"none" or ports or [(m.get("Name"), m["Destination"]) for m in mounts] != [(volume, DATA_DIR)]:
            raise RuntimeError("An experiment container has unexpected networking or storage.")
        info.update(network_none=True, fresh_volume=True)
        yield container
    finally:
        for container_id in owned("container", name):
            docker("rm", "-f", container_id)
        if volume in owned("volume", name):
            docker("volume", "rm", volume)
        info["cleaned"] = not owned("container", name) and not owned("volume", name)


def sql(container, statement):
    return docker("exec", "-i", container, *PSQL, payload=statement.encode("utf-8")).strip()


def insert_fixture(container, marker):
    return int(sql(container, "INSERT INTO public.notices (title, body) "
                   f"VALUES ('Fixture {marker}', 'Local drill') RETURNING id;"))


def read_notice(container, notice_id):
    output = sql(container, f"SELECT row_to_json(n) FROM public.notices AS n WHERE id={notice_id};")
    return json.loads(output) if output else None


def notice_ids(container):
    return json.loads(sql(container, "SELECT coalesce(json_agg(id ORDER BY id),'[]'::json) FROM public.notices;"))


def snapshot_dump(container, archive, mark):
    # The read-only transaction must remain open while pg_dump imports its snapshot.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with subprocess.Popen(["docker", "exec", "-i", container, *PSQL], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as holder:
            try:
                mark("snapshot_requested")
                holder.stdin.write(
                    b"BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT pg_export_snapshot();\n"
                )
                holder.stdin.flush()
                snapshot = pool.submit(holder.stdout.readline).result(timeout=15).strip().decode("ascii")
                mark("snapshot_confirmed")
                if not re.fullmatch(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+", snapshot):
                    raise RuntimeError("PostgreSQL did not return a valid snapshot identifier.")
                with archive.open("xb") as stream:
                    docker("exec", container, "pg_dump", "-U", "notices", "-d", "notices",
                           "--format=custom", f"--snapshot={snapshot}", stdout=stream, timeout=50)
                with archive.open("rb") as stream:
                    if stream.read(5) != b"PGDMP":
                        raise RuntimeError("The dump does not have a PostgreSQL archive signature.")
                mark("backup_completed")
            finally:
                holder.stdin.close()
                try:
                    holder.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    holder.kill()
                    holder.wait()


def main():
    epoch = datetime.now(timezone.utc)
    tick_zero = time.perf_counter_ns()
    run_id = epoch.strftime("%Y%m%dT%H%M%S%fZ")
    evidence = ROOT / "evidence" / "notice-local" / "rpo-rto" / run_id / "measurement.json"
    evidence.parent.mkdir(parents=True, exist_ok=False)
    ticks = {}
    result = {"verified": False, "scope": "local PostgreSQL logical restore, single run", "isolation": {}}

    def mark(name):
        ticks[name] = time.perf_counter_ns()

    def utc(tick):
        return (epoch + timedelta(microseconds=(tick - tick_zero) / 1000)).isoformat(timespec="microseconds")

    try:
        preflight()
        with TemporaryDirectory(prefix="notice-rpo-rto-") as folder:
            archive = Path(folder) / "notices.dump"
            with isolated_db("source", run_id, result) as source:
                sql(source, (ROOT / "notice-api" / "schema.sql").read_text(encoding="utf-8"))
                a = insert_fixture(source, "A")
                mark("a_commit_acknowledged")
                a_before = read_notice(source, a)
                if not a_before or notice_ids(source) != [a]:
                    raise RuntimeError("Fixture A was not the sole committed notice before the snapshot.")
                snapshot_dump(source, archive, mark)
                b = insert_fixture(source, "B")
                mark("b_commit_acknowledged")
                before_fault = notice_ids(source)
                if not read_notice(source, b) or before_fault != [a, b]:
                    raise RuntimeError("Fixture B was not readable after its commit.")
                mark("b_read_confirmed")
                mark("failure_declared")

                with isolated_db("target", run_id, result) as target:
                    if sql(target, "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN "
                                   "('pg_catalog', 'information_schema');") != b"0":
                        raise RuntimeError("The restore target was not empty.")
                    result["isolation"]["target"]["empty_schema_before_restore"] = True
                    mark("target_ready")
                    archive_path = "/tmp/notice-dr.dump"
                    docker("cp", str(archive), f"{target}:{archive_path}")
                    if b"TABLE DATA public notices " not in docker("exec", target, "pg_restore", "--list", archive_path):
                        raise RuntimeError("The archive does not contain notice data.")
                    mark("restore_started")
                    docker("exec", target, "pg_restore", "--single-transaction", "--no-owner", "--no-acl",
                           "-U", "notices", "-d", "notices", archive_path, timeout=50)
                    mark("restore_finished")
                    a_after, b_after, restored = read_notice(target, a), read_notice(target, b), notice_ids(target)
                    result["notices"] = {
                        "fixture_a_id": a, "fixture_b_id": b, "source_at_backup_count": 1,
                        "source_at_fault_count": len(before_fault), "restored_count": len(restored),
                        "a_readable_and_matches": a_after == a_before, "b_readable": b_after is not None,
                        "not_restored_count": len(set(before_fault) - set(restored)),
                    }
                    if a_after != a_before or b_after is not None or restored != [a]:
                        raise RuntimeError("The restored notices do not match the expected recovery point.")
                    mark("recovery_verified")
                    result["measurements"] = summarize_durations(ticks)
                    result["backup_data_reference_at_utc"] = utc(
                        (ticks["snapshot_requested"] + ticks["snapshot_confirmed"]) // 2
                    )
        result["verified"] = all(info["cleaned"] for info in result["isolation"].values())
        if not result["verified"]:
            raise RuntimeError("Experiment resources were not fully removed.")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        result["error"] = type(error).__name__
        if isinstance(error, RuntimeError):
            result["reason"] = str(error)
        print(f"Measurement stopped ({type(error).__name__}).", flush=True)
    finally:
        result["clock"] = "PC perf_counter_ns, UTC display anchored once at run start"
        result["events_utc"] = {name: utc(tick) for name, tick in ticks.items()}
        evidence.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(evidence.relative_to(ROOT), flush=True)
    if result["verified"]:
        print(json.dumps(result["measurements"]), flush=True)
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
