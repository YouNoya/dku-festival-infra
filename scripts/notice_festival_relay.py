"""Authenticate small read-only HTTPS connections to a Solid Cloud notice API."""
from contextlib import contextmanager
from hashlib import sha256
import gzip
import hmac
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from queue import Empty, Queue
import re
import subprocess
from threading import Thread
from time import perf_counter, time_ns


SSH_HOSTNAME = re.compile(r"https://((?:[a-z0-9-]{1,63}\.){1,3}lhr\.life)")
DETAIL = re.compile(r"/notices/[1-9][0-9]{0,18}")
LIST = re.compile(r"/notices\?page=[1-9][0-9]{0,6}&page_size=(?:[1-9][0-9]?|100)")
MAX_BODY = 1024 * 1024


def request_upstream(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        with connection.getresponse() as upstream:
            raw = upstream.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise ValueError("Oversize source response.")
            return upstream.status, raw, upstream.getheader("X-Notice-Backend")
    finally:
        connection.close()


def read_server(token, run_id, upstream_port, *, reader=None, purpose="notice-trial-read:", writer=None):
    credential = hmac.new(token.encode(), (purpose + run_id).encode(), sha256).hexdigest()
    expected = ("Bearer " + credential).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send(self, status, body, *, upstream=False, backend=None, transfer=False, elapsed=None):
            match = None
            compressed = False
            if transfer and self.headers.get("X-Notice-Transfer") == "gzip-v1":
                # Compute only after a successful, authenticated read of the current public data.
                digest = sha256(body).hexdigest()
                if purpose == "festival-live-read:" and self.headers.get("X-Notice-Digest") == digest:
                    status, body, match = 204, b"", digest
                elif len(body) >= 768:
                    packed = gzip.compress(body, compresslevel=3, mtime=0)
                    if len(packed) < len(body):
                        body, compressed = packed, True
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if match:
                self.send_header("X-Notice-Match", match)
            else:
                self.send_header("Content-Length", str(len(body)))
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Cache-Control", "no-store")
            if upstream:
                self.send_header("X-Trial-Response", run_id)
            if backend in ("s2-0", "s2-4") and elapsed is not None:
                self.send_header("X-Notice-VM-Ms", f"{elapsed:.3f}")
            if backend in ("a", "b", "s2-0", "s2-4"):
                self.send_header("X-Notice-Backend", backend)
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def do_GET(self):
            supplied = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(expected, supplied):
                return self.send(401, b'{"detail":"Unauthorized"}')
            if not (DETAIL.fullmatch(self.path) or LIST.fullmatch(self.path)):
                return self.send(404, b'{"detail":"Unknown trial route"}')
            try:
                started = perf_counter()
                status, raw, backend = reader(self.path) if reader else request_upstream(upstream_port, self.path)
                elapsed = (perf_counter() - started) * 1000
                if len(raw) > MAX_BODY:
                    return self.send(502, b'{"detail":"Oversize notice response"}')
                if status >= 500:
                    raw = b'{"detail":"The Solid Cloud notice API returned an error"}'
                else:
                    json.loads(raw)
                return self.send(status, raw, upstream=True, backend=backend, elapsed=elapsed,
                                 transfer=(status == 200 and (purpose == "festival-live-read:" or backend in ("s2-0", "s2-4"))))
            except (OSError, HTTPException, ValueError, KeyError, TypeError):
                return self.send(502, b'{"detail":"The read connection could not process the notice response"}')

        def do_POST(self):
            if writer is None:
                return self.send(405, b'{"detail":"Trial API is read-only"}')
            if self.path != "/write-notice":
                return self.send(404, b'{"detail":"Unknown write route"}')
            supplied = self.headers.get("Authorization", "")
            auth = re.fullmatch(r"Bearer ([0-9]{13})\.([0-9a-f]{64})", supplied)
            length = self.headers.get("Content-Length", "")
            if not auth or abs(time_ns() // 1_000_000 - int(auth[1])) > 30_000:
                return self.send(401, b'{"detail":"Unauthorized"}')
            if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[1-9][0-9]{0,4}", length) or int(length) > 32768:
                return self.send(400, b'{"detail":"Invalid write request length"}')
            self.connection.settimeout(5)
            try:
                raw = self.rfile.read(int(length))
                scope = f"festival-owner-write:{run_id}.{auth[1]}.".encode()
                mac = hmac.new(token.encode(), scope + raw, sha256).hexdigest()
                if not hmac.compare_digest(mac, auth[2]):
                    return self.send(401, b'{"detail":"Unauthorized"}')
                status, result = writer(raw)
                return self.send(status, json.dumps(result).encode(), upstream=True)
            except (OSError, ValueError):
                return self.send(502, b'{"detail":"Write result unavailable"}')

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


@contextmanager
def public_connection(port, known_hosts):
    events = Queue()
    with subprocess.Popen(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
         "-o", f"UserKnownHostsFile={known_hosts}", "-o", "HostKeyAlgorithms=ssh-ed25519",
         "-o", "ForwardAgent=no", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=25",
         "-o", "ServerAliveCountMax=3", "-R", f"80:127.0.0.1:{port}", "nokey@localhost.run"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    ) as process:
        def capture():
            try:
                for line in process.stdout:
                    if found := SSH_HOSTNAME.search(line):
                        events.put(found.group(1))
            finally:
                events.put(None)

        Thread(target=capture, daemon=True).start()
        try:
            yield events
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)



@contextmanager
def trial_tunnel(known_hosts, token, run_id, upstream_port, *, reader=None):
    with read_server(token, run_id, upstream_port, reader=reader) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with public_connection(server.server_port, known_hosts) as events:
                try:
                    host = events.get(timeout=28)
                except Empty:
                    raise RuntimeError("The test read connection did not receive an HTTPS address.") from None
                if not host:
                    raise RuntimeError("The test read connection closed before registration.")
                yield host
        finally:
            server.shutdown()
            thread.join(timeout=3)
