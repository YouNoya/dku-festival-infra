"""Deploy and verify the existing notices application on its Terraform-managed VM."""
import argparse
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tarfile
import time
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
TF = ROOT / "terraform" / "notice-service"
APP_DIR = 'cd "$HOME/infra-notices"'
COMPOSE = "sudo -n docker compose --env-file .env.notices"
API_IMAGE_FILES = (
    "Dockerfile",
    "requirements.txt",
    "app.py",
    "festival/index.html",
    "festival/assets/campus-stage.webp",
    "festival/assets/festival.css",
    "festival/assets/festival.js",
)
RELEASE_FILES = (
    "compose.yaml",
    *(f"notice-api/{file}" for file in API_IMAGE_FILES),
    "notice-api/schema.sql",
    "deploy/bootstrap-notice-vm.sh",
    "deploy/start-notice-vm.sh",
)


def ssh_args(*, trust_new_host=False, tf=None, known_hosts=None):
    tf = TF if tf is None else tf
    known_hosts = LOCAL / "notice-service.known_hosts" if known_hosts is None else known_hosts
    result = subprocess.run(
        ["terraform", f"-chdir={tf}", "output", "-json"], check=True,
        capture_output=True, text=True, encoding="utf-8",
    )
    values = json.loads(result.stdout)
    vm_id = values["vm_id"]["value"]
    ip = values["private_ip"]["value"]
    return [
        "ssh", "-i", str(LOCAL / "notice-service_ed25519"),
        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=" + ("accept-new" if trust_new_host else "yes"),
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", f"HostKeyAlias=notice-{vm_id}",
    ], f"ubuntu@{ip}"


def run_remote(connection, command, *, payload=None, timeout=120, capture=False):
    ssh, target = connection
    result = subprocess.run(
        [*ssh, target, command], input=payload, timeout=timeout,
        capture_output=capture,
    )
    if result.returncode:
        if capture and result.stderr:
            print(result.stderr.decode("utf-8", errors="replace"))
        raise RuntimeError(f"Remote command failed (exit {result.returncode}).")
    return result.stdout.decode("utf-8", errors="replace") if capture else ""


def wait_ssh(connection, seconds=120):
    ssh, target = connection
    deadline = time.monotonic() + seconds
    while True:
        attempt = subprocess.run([*ssh, target, "true"], capture_output=True, timeout=15)
        if attempt.returncode == 0:
            return
        message = attempt.stderr.decode("utf-8", errors="replace").strip()
        retryable = ("Connection refused", "Connection timed out", "Connection reset")
        if not any(error in message for error in retryable) or time.monotonic() >= deadline:
            raise RuntimeError(f"SSH probe failed: {message}")
        time.sleep(3)


def release_payload(files):
    with io.BytesIO() as stream:
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for relative_path in files:
                archive.add(ROOT / relative_path, arcname=relative_path, recursive=False)
        return stream.getvalue()


def deploy(connection):
    wait_ssh(connection)
    run_remote(connection, "sudo -n cloud-init status --wait", timeout=180)
    run_remote(connection, 'install -d -m 0700 "$HOME/infra-notices" && '
               'tar -xzf - -C "$HOME/infra-notices"', payload=release_payload(RELEASE_FILES))
    run_remote(connection, f"{APP_DIR} && bash deploy/bootstrap-notice-vm.sh", timeout=600)
    run_remote(connection, f"{APP_DIR} && bash deploy/start-notice-vm.sh", timeout=600)


def update_api(connection, pool_size):
    folder = run_remote(connection, "mktemp -d /tmp/notice-api-release.XXXXXXXX", capture=True).strip()
    if not re.fullmatch(r"/tmp/notice-api-release\.[a-zA-Z0-9]{8}", folder):
        raise RuntimeError("Unexpected remote staging directory.")
    files = (
        "compose.yaml",
        *(f"notice-api/{file}" for file in API_IMAGE_FILES),
        "deploy/update-notice-api.sh",
    )
    run_remote(connection, f"tar -xzf - -C {shlex.quote(folder)}", payload=release_payload(files))
    script = f"{folder}/deploy/update-notice-api.sh"
    run_remote(connection, f"bash -n {script} && bash {script} {folder} {pool_size}", timeout=180)


def request(base, path, data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = Request(base + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return response.status, response.headers, json.load(response)


def wait_ready(base, tunnel, seconds=45):
    deadline = time.monotonic() + seconds
    while tunnel.poll() is None and time.monotonic() < deadline:
        try:
            status, _, _ = request(base, "/health/ready")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("Readiness did not return 200 over the SSH tunnel.")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(connection, port, *, fixture=None):
    with socket.socket() as check_port:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            check_port.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        check_port.bind(("127.0.0.1", port))
    ssh, target = connection
    forward = f"127.0.0.1:{port}:127.0.0.1:18080"
    base = f"http://127.0.0.1:{port}"
    tunnel = subprocess.Popen(
        [*ssh, "-N", "-o", "ExitOnForwardFailure=yes", "-L", forward, target],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_ready(base, tunnel)
        require(request(base, "/health/live")[0] == 200, "Unexpected liveness code.")
        version_status, _, version = request(base, "/version")
        require(version_status == 200, "Unexpected version code.")
        if fixture is None:
            fixture = {
                "title": "Solid Cloud 배포 검증 " + uuid4().hex[:8],
                "body": "VPN 및 SSH 터널을 통한 등록·조회 확인",
            }
        code, headers, notice = request(base, "/notices", fixture)
        require(code == 201, f"Expected POST 201, got {code}.")
        notice_path = f'/notices/{notice["id"]}'
        list_status, _, listing = request(base, "/notices")
        detail_status, _, detail = request(base, notice_path)
        require(list_status == 200 and notice in listing["items"], "Created notice missing from list.")
        require(detail_status == 200 and detail == notice, "Created notice detail differs.")
        request_id = headers["X-Request-ID"]
        logs = run_remote(connection, f"{APP_DIR} && {COMPOSE} logs --no-color --no-log-prefix --tail 100 api",
                          capture=True)
        entries = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
        matches = [entry for entry in entries if entry.get("request_id") == request_id]
        require(len(matches) == 1 and matches[0]["status_code"] == 201
                and matches[0]["method"] == "POST" and matches[0]["path"] == "/notices",
                "POST request ID did not match the VM log.")
        binding = run_remote(connection, f"{APP_DIR} && {COMPOSE} port api 8000", capture=True).strip()
        require(binding == "127.0.0.1:18080", f"Unexpected API binding: {binding}")
        db_ports = run_remote(connection, f'{APP_DIR} && sudo -n docker inspect --format '
                              f'\'{{{{json .NetworkSettings.Ports}}}}\' "$({COMPOSE} ps -q db)"', capture=True)
        require(not any((json.loads(db_ports) or {}).values()), "The database has a host port.")
        run_remote(connection, f"{APP_DIR} && {COMPOSE} restart api")
        wait_ready(base, tunnel)
        require(request(base, notice_path)[2] == notice, "Notice did not survive API restart.")

        result = {
            "verified_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "app_version": version["version"], "db_pool_size": version.get("db_pool_size"),
            "version_status": version_status, "local_tunnel_port": port,
            "list_status": list_status, "detail_status": detail_status,
            "create_status": code, "list_and_detail_match": True,
            "live_status": 200, "ready_status": 200, "request_id": request_id,
            "request_log": matches[0], "api_binding": binding, "db_host_ports": 0,
            "persisted_after_api_restart": True,
        }
        return result
    finally:
        if tunnel.poll() is None:
            tunnel.terminate()
            tunnel.wait(timeout=10)


def open_tunnel(connection, port):
    ssh, target = connection
    forward = f"127.0.0.1:{port}:127.0.0.1:18080"
    print(f"Open http://127.0.0.1:{port}/docs after SSH connects. Press Ctrl+C to close.", flush=True)
    try:
        return subprocess.call([*ssh, "-N", "-o", "ExitOnForwardFailure=yes", "-L", forward, target])
    except KeyboardInterrupt:
        return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["deploy", "update-api", "verify", "tunnel"])
    parser.add_argument("--pool-size", type=int, choices=(0, 4), default=4, help="DB pool size for update-api")
    parser.add_argument("--port", type=int, default=18081)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    connection = ssh_args(trust_new_host=args.step == "deploy")
    if args.step == "deploy":
        deploy(connection)
    elif args.step == "update-api":
        update_api(connection, args.pool_size)
    elif args.step == "verify":
        print(json.dumps(verify(connection, args.port), ensure_ascii=False, indent=2))
    else:
        return open_tunnel(connection, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
