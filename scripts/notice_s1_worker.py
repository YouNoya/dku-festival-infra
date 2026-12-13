"""Run one approved demo at a time and carry the real festival reads during it."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
from pathlib import Path
import ipaddress
import json
from queue import Empty, Queue
import re
import secrets
import subprocess
from threading import Event, Thread
from time import monotonic, sleep, time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from notice_festival_relay import public_connection, trial_tunnel
from verify_notice_auto_failover_cloud import EDGE_PORT, main as run_trial


ORIGIN = "https://dku-festival-review-2026.vercel.app"
EXPECTED = {
    "a": "infra-notices-ha-primary",
    "b": "infra-notices-ha-standby",
    "w": "infra-notices-fo-gateway",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def call(token, path, method, body):
    data = json.dumps(body, separators=(",", ":")).encode()
    request = Request(ORIGIN + path, data=data, method=method,
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 409 and body.get("op") == "claim":
            return {"id": None}
        raise RuntimeError(f"Review service returned HTTP {error.code}.") from None


def transport(directory):
    values = json.loads((directory / "hosts.json").read_text())
    if set(values) != set(EXPECTED):
        raise RuntimeError("Unexpected cloud trial roles.")
    hosts = {role: str(ipaddress.IPv4Address(addr)) for role, addr in values.items()}
    if len(set(hosts.values())) != len(EXPECTED):
        raise RuntimeError("Cloud trial roles must use separate hosts.")

    def run(role, command, payload=None, timeout=60):
        if role == "w":
            args = ["/bin/bash", "-c", command]
        else:
            args = ["ssh", "-i", str(directory / "trial_ed25519"),
                    "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=6",
                    "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={directory / 'known_hosts'}",
                    f"ubuntu@{hosts[role]}", command]
        result = subprocess.run(args, input=payload, timeout=timeout, capture_output=True)
        if result.returncode:
            raise RuntimeError(f"Cloud trial role {role} returned exit {result.returncode}.")
        return result.stdout.decode(errors="replace").strip()

    for role, name in EXPECTED.items():
        if run(role, "hostname -s") != name:
            raise RuntimeError("Unexpected trial target.")
    return run, hosts


def published_notices():
    request = Request(ORIGIN + "/notices?page=1&page_size=100", headers={"Accept": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        if response.headers.get("X-Notice-Source") not in {"solid-cloud-live", "solid-cloud-publication"}:
            raise RuntimeError("Could not read the published data for the isolated trial.")
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise RuntimeError("The published fixture is too large.")
    data = json.loads(raw)
    if data["has_next"] or not data["items"]:
        raise RuntimeError("The isolated trial needs a bounded, nonempty set of published notices.")
    return data["items"]


def execute(token, run_id, channel, root):
    if not re.fullmatch(r"[a-f0-9]{16}", run_id):
        raise RuntimeError("Invalid assigned run ID.")
    history = []
    pending = Queue()
    succeeded = False
    disruption_requested = False
    abort_reason = "read-route"

    def snapshot(phase, fields):
        history.append({"phase": phase, "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **fields})
        return {"running": phase not in {"complete", "failed", "aborted"}, "run_id": run_id,
                "phase": phase, "events": list(history)}

    def publish(state):
        call(token, "/api/s1-live", "PUT", state)

    def flush():
        while (state := pending.get()) is not None:
            try:
                publish(state)
            except (RuntimeError, OSError, ValueError):
                print("Observation delivery failed. Subsequent events can resend the timeline.", flush=True)

    def emit(phase, **fields):
        pending.put(snapshot(phase, fields))

    try:
        publish(snapshot("preparing", {}))
    except (RuntimeError, OSError, ValueError):
        call(token, "/api/s1-control", "POST", {"op": "finish", "id": run_id})
        raise
    relay = Thread(target=flush, daemon=True)
    relay.start()
    try:
        fixtures = published_notices()
        with trial_tunnel(root / "localhost-run.known_hosts", token, run_id, EDGE_PORT) as host:
            switching_attempted = False

            def emit_with_routing(phase, **fields):
                nonlocal switching_attempted, disruption_requested, abort_reason
                if phase == "ready":
                    switching_attempted = True
                    abort_reason = "read-route"
                    activation = {"op": "relay-on", "id": run_id, "host": host, "notice_id": fields["notice_id"]}
                    for attempt in range(6):
                        try:
                            call(token, "/api/s1-control", "POST", activation)
                        except (OSError, RuntimeError):
                            if attempt == 5:
                                raise RuntimeError("The real public read route did not become reachable.") from None
                            print("Waiting for the public read route to become reachable.", flush=True)
                            sleep(4)
                        else:
                            abort_reason = "preflight"
                            break
                if phase == "stopping":
                    call(token, "/api/s1-control", "POST", {"op": "fault-start", "id": run_id})
                    disruption_requested = True
                emit(phase, **fields)

            def detach():
                if switching_attempted:
                    call(token, "/api/s1-control", "POST", {"op": "relay-off", "id": run_id})

            abort_reason = "preflight"
            succeeded = run_trial(emit=emit_with_routing, lead_in_s=18, hold_s=18, transport=channel,
                                  evidence_root=root / "runs", run_id=run_id, public_notices=fixtures,
                                  before_cleanup=detach) == 0
    finally:
        if succeeded:
            emit("complete")
        elif disruption_requested:
            emit("failed")
        else:
            emit("aborted", reason=abort_reason)
        pending.put(None)
        relay.join()
        call(token, "/api/s1-control", "POST", {"op": "finish", "id": run_id})


def serve(root, minutes):
    import fcntl

    token = (root / "token").read_text(encoding="ascii").strip()
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        channel = transport(root)
        deadline = monotonic() + minutes * 60
        if not (root / "localhost-run.known_hosts").is_file():
            raise RuntimeError("The authenticated test read tunnel is not installed.")
        call(token, "/api/s1-control", "POST",
             {"op": "arm", "until": int((time() + minutes * 60) * 1000), "live": True, "accounting": True})
        print("Hosted S1 worker ready.", flush=True)
        while monotonic() < deadline:
            try:
                result = call(token, "/api/s1-control", "POST", {"op": "claim"})
                if result["id"]:
                    execute(token, result["id"], channel, root)
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"Hosted S1 worker issue: {type(error).__name__}", flush=True)
            sleep(6)


def serve_assessment(root, until):
    import fcntl

    if time() >= until:
        return
    token = (root / "token").read_text(encoding="ascii").strip()
    wake_id = secrets.token_hex(8)
    credential = hmac.new(token.encode(), ("notice-s1-wake:" + wake_id).encode(), sha256).hexdigest()
    expected = ("Bearer " + credential).encode()
    wake = Event()

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            if self.path not in ("/probe", "/wake"):
                self.send_error(404)
                return
            if not hmac.compare_digest(expected, self.headers.get("Authorization", "").encode()):
                self.send_error(401)
                return
            if self.path == "/wake":
                wake.set()
            self.send_response(204)
            self.send_header("X-Trial-Response", wake_id)
            self.end_headers()

    with (root / "worker.lock").open("a") as lock, ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        channel = transport(root)
        http = Thread(target=server.serve_forever, daemon=True)
        http.start()
        known_hosts = root / "localhost-run.known_hosts"
        try:
            while time() < until:
                try:
                    with public_connection(server.server_port, known_hosts) as events:
                        host = events.get(timeout=35)
                        if not host:
                            raise RuntimeError("The assessment wake connection closed.")
                        registration_due = 0
                        retry_delay = 5
                        while time() < until:
                            try:
                                while (changed := events.get_nowait()) == host:
                                    pass
                                if not changed:
                                    raise RuntimeError("The assessment wake connection closed.")
                                host = changed
                                registration_due = 0
                                retry_delay = 5
                            except Empty:
                                pass
                            if monotonic() >= registration_due:
                                try:
                                    call(token, "/api/s1-control", "POST", {
                                        "op": "assessment", "until": until * 1000, "approval": True, "growth": True,
                                        "wake": {"host": host, "id": wake_id},
                                    })
                                except (RuntimeError, OSError, ValueError):
                                    registration_due = monotonic() + retry_delay
                                    retry_delay = min(retry_delay * 2, 300)
                                    wake.wait(timeout=5)
                                    continue
                                retry_delay = 5
                                print("Hosted assessment worker ready.", flush=True)
                                registration_due = monotonic() + 1800
                                wake.set()
                            if not wake.wait(timeout=min(5, max(0, until - time()))):
                                continue
                            wake.clear()
                            if time() >= until:
                                break
                            try:
                                result = call(token, "/api/s1-control", "POST", {"op": "claim"})
                                if result.get("kind") in {"approval", "growth"}:
                                    script = ("notice_s1_approval_trial.py" if result["kind"] == "approval"
                                              else "notice_s2_growth_trial.py")
                                    subprocess.run([str(root / "approval-venv/bin/python"), "-B",
                                                    str(root / "scripts" / script),
                                                    str(root), result["id"]], check=True, timeout=320)
                                elif result["id"]:
                                    execute(token, result["id"], channel, root)
                            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
                                print(f"Hosted assessment issue: {type(error).__name__}", flush=True)
                except (Empty, RuntimeError, OSError, subprocess.SubprocessError) as error:
                    print(f"Hosted assessment connection issue: {type(error).__name__}", flush=True)
                    sleep(8)
        finally:
            server.shutdown()
            http.join(timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("minutes", type=int, nargs="?", choices=range(5, 121), metavar="5..120")
    parser.add_argument("--until", type=int)
    args = parser.parse_args()
    if (args.minutes is None) == (args.until is None):
        parser.error("Provide either minutes or --until.")
    root = Path(__file__).resolve().parents[1]
    if args.until is not None:
        serve_assessment(root, args.until)
    else:
        serve(root, args.minutes)
