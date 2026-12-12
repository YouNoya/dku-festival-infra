"""Run the existing isolated S1 experiment from a loopback-only operator screen."""
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from queue import Queue
import re
import secrets
import shlex
import subprocess
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

from deploy_notice_vm import ROOT, run_remote, ssh_args
from measure_notice_baseline import close_tunnel, listener_exists
import notice_failover as initial
from verify_notice_auto_failover_cloud import EDGE_PORT, main as run_cloud_s1


OPERATOR_PORT = 18767
TUNNEL_PORT = 18112
PUBLIC_URL = "https://dku-festival-review-2026.vercel.app"
STATIC = ROOT / "review-site" / "public"
PROXY_PATH = re.compile(r"/notices(?:/[1-9]\d{0,18})?")
RELAY = r"""
import sys, urllib.request
from pathlib import Path
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None
token = Path('/etc/notice-review-sync/token').read_text(encoding='ascii').strip()
r = urllib.request.Request(
    'https://dku-festival-review-2026.vercel.app/api/s1-live',
    data=sys.stdin.buffer.read(), method='PUT',
    headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
with urllib.request.build_opener(NoRedirect()).open(r,timeout=10) as reply:
    if reply.status != 200:
        raise SystemExit(1)
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class LiveRun:
    def __init__(self):
        self.lock = Lock()
        self.running = False
        self.publishing_final = False
        self.run_id = None
        self.notice_id = None
        self.events = []
        self.relay_error = False

    def begin(self):
        with self.lock:
            if self.running or self.publishing_final:
                return False
            self.running = True
            self.run_id = secrets.token_hex(8)
            self.notice_id = None
            self.relay_error = False
            self.events = [{"phase": "preparing", "at": timestamp()}]
            return True

    def _add(self, phase, fields):
        self.events.append({"phase": phase, "at": timestamp(), **fields})
        if "notice_id" in fields:
            self.notice_id = fields["notice_id"]

    def record(self, phase, **fields):
        with self.lock:
            self._add(phase, fields)

    def finish(self, succeeded, *, publishing=False):
        with self.lock:
            self._add("complete" if succeeded else "failed", {})
            self.running = False
            self.publishing_final = publishing

    def release(self):
        with self.lock:
            self.publishing_final = False

    def snapshot(self):
        with self.lock:
            return {
                "running": self.running, "run_id": self.run_id, "notice_id": self.notice_id,
                "phase": self.events[-1]["phase"] if self.events else "idle",
                "events": [dict(event) for event in self.events], "relay_error": self.relay_error,
                "busy": self.running or self.publishing_final,
            }

    def relay_status(self, failed):
        with self.lock:
            self.relay_error = failed


def send_snapshot(connection, state):
    keys = ("running", "run_id", "notice_id", "phase", "events")
    payload = json.dumps({key: state[key] for key in keys}, separators=(",", ":")).encode("utf-8")
    run_remote(connection, "sudo -n /usr/bin/python3 -I -c " + shlex.quote(RELAY),
               payload=payload, capture=True, timeout=17)


@contextmanager
def witness_tunnel():
    if listener_exists(TUNNEL_PORT):
        raise RuntimeError("S1 trial forwarding port is already in use.")
    options, target = initial.connection("gateway", initial.nodes())
    proc = subprocess.Popen(
        [*options, "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=3",
         "-o", "ServerAliveCountMax=2", "-L", f"127.0.0.1:{TUNNEL_PORT}:127.0.0.1:{EDGE_PORT}", target],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = monotonic() + 12
        while proc.poll() is None and monotonic() < deadline:
            if listener_exists(TUNNEL_PORT):
                yield
                return
            sleep(0.15)
        raise RuntimeError("S1 browser SSH forwarding did not open.")
    finally:
        close_tunnel(proc)


def execute(run):
    queue = Queue()
    relay_thread = None
    connection = None
    ok = False
    try:
        connection = ssh_args()
        # Check relay authorization and the private Blob write before a trial can start.
        send_snapshot(connection, run.snapshot())

        def relay():
            while (state := queue.get()) is not None:
                try:
                    send_snapshot(connection, state)
                    run.relay_status(False)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    run.relay_status(True)

        relay_thread = Thread(target=relay, daemon=True)
        relay_thread.start()

        def emit(phase, **fields):
            run.record(phase, **fields)
            queue.put(run.snapshot())

        with witness_tunnel():
            ok = run_cloud_s1(emit=emit, lead_in_s=12, hold_s=18) == 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"S1 live demonstration stopped: {type(error).__name__}", flush=True)
    finally:
        run.finish(ok, publishing=True)
        if relay_thread:
            queue.put(run.snapshot())
            queue.put(None)
            relay_thread.join()
        elif connection:
            try:
                send_snapshot(connection, run.snapshot())
            except (OSError, RuntimeError, subprocess.SubprocessError):
                run.relay_status(True)
        run.release()


def operator_server(*, port=OPERATOR_PORT, runner=execute):
    run = LiveRun()
    nonce = secrets.token_hex(24)
    get_files = {
        "/": ("demo/live.html", "text/html; charset=utf-8"),
        "/demo/live.html": ("demo/live.html", "text/html; charset=utf-8"),
        "/demo/live.js": ("demo/live.js", "text/javascript; charset=utf-8"),
        "/demo/live.css": ("demo/live.css", "text/css; charset=utf-8"),
        "/assets/review.css": ("assets/review.css", "text/css; charset=utf-8"),
        "/festival": (ROOT / "notice-api" / "festival" / "index.html", "text/html; charset=utf-8"),
        "/festival/assets/festival.css": (ROOT / "notice-api" / "festival" / "assets" / "festival.css", "text/css; charset=utf-8"),
        "/festival/assets/campus-stage.webp": (ROOT / "notice-api" / "festival" / "assets" / "campus-stage.webp", "image/webp"),
        "/festival/assets/festival.js": (ROOT / "notice-api" / "festival" / "assets" / "festival.js", "text/javascript; charset=utf-8"),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def same_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def send(self, status, data, content_type="application/json; charset=utf-8"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass

        def do_GET(self):
            if not self.same_host():
                return self.send(403, {"detail": "Forbidden"})
            path = urlsplit(self.path).path
            if path == "/api/operator":
                return self.send(200, {"nonce": nonce, "url": PUBLIC_URL + "/demo/live.html"})
            if path == "/api/s1-live":
                return self.send(200, run.snapshot())
            if path in get_files:
                file, content_type = get_files[path]
                return self.send(200, (STATIC / file).read_bytes(), content_type)
            if PROXY_PATH.fullmatch(path):
                if run.snapshot()["notice_id"] is None or not run.snapshot()["running"]:
                    return self.send(503, {"detail": "The isolated trial is not ready."})
                conn = HTTPConnection("127.0.0.1", TUNNEL_PORT, timeout=5)
                try:
                    conn.request("GET", self.path)
                    with conn.getresponse() as response:
                        ceiling = 1024 * 1024
                        data = response.read(ceiling + 1)
                        if len(data) <= ceiling:
                            return self.send(response.status, data, response.getheader(
                                "Content-Type", "application/octet-stream"))
                except (OSError, HTTPException):
                    pass
                finally:
                    conn.close()
                return self.send(502, {"detail": "The isolated trial was unreachable."})
            return self.send(404, {"detail": "Not found"})

        def do_POST(self):
            if (not self.same_host() or self.headers.get("Origin") != f"http://{self.headers['Host']}"
                    or not secrets.compare_digest(self.headers.get("X-S1-Nonce", ""), nonce)):
                return self.send(403, {"detail": "Forbidden"})
            if self.path != "/api/start" or self.headers.get("Content-Length", "0") != "0":
                return self.send(404, {"detail": "Not found"})
            if not run.begin():
                return self.send(409, {"detail": "이미 S1 실험이 진행 중입니다."})
            Thread(target=runner, args=(run,), name="s1-trial", daemon=False).start()
            return self.send(202, run.snapshot())

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    with operator_server() as server:
        print(f"S1 operator console: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
