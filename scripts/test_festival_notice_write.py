from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from festival_notice_write import create_writer
from notice_festival_relay import read_server


class FestivalWriteTest(unittest.TestCase):
    def test_only_signed_requests_reach_the_base_api_and_retries_are_deduplicated(self):
        received = []

        class Upstream(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(201)
                self.end_headers()
                self.wfile.write(b'{"id":7}')

            def log_message(self, *_args):
                pass

        token, route_id = "key" * 20, "1234567890abcdef"
        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as base:
            ledger = Path(tmp) / "writes.sqlite3"
            writer = create_writer(ledger, base.server_port, 1_000_000, "[public]")
            with read_server(token, route_id, base.server_port, writer=writer) as relay:
                servers = [base, relay]
                threads = [Thread(target=server.serve_forever, daemon=True) for server in servers]
                for thread in threads:
                    thread.start()
                try:
                    draft = {"submission_id": str(uuid4()), "title": "Notice", "body": "Body", "urgent": False}
                    url = f"http://127.0.0.1:{relay.server_port}/write-notice"
                    def attempt(signed, tamper=False, legacy=False):
                        raw = json.dumps(draft).encode()
                        stamp = str(time.time_ns() // 1_000_000)
                        purpose = "festival-live-write" if legacy else "festival-owner-write"
                        scope = f"{purpose}:{route_id}.{stamp}."
                        mac = hmac.new(token.encode(), scope.encode() + raw, sha256).hexdigest()
                        headers = {"Authorization": f"Bearer {stamp}.{mac}"} if signed else {}
                        if tamper:
                            raw = raw.replace(b"Notice", b"Edited")
                        try:
                            with urlopen(Request(url, data=raw, headers=headers), timeout=5) as response:
                                return response.status, json.load(response)
                        except HTTPError as error:
                            return error.code, None

                    self.assertEqual(attempt(False)[0], 401)
                    self.assertEqual(attempt(True, legacy=True)[0], 401)
                    self.assertEqual(attempt(True, tamper=True)[0], 401)
                    with ThreadPoolExecutor(2) as pool:
                        first, other = [item.result() for item in (pool.submit(attempt, True), pool.submit(attempt, True))]
                    self.assertIn(201, [first[0], other[0]])
                    self.assertEqual(attempt(True), (201, {"id": 1000007}))
                    reopened = create_writer(ledger, base.server_port, 1_000_000, "[public]")
                    self.assertEqual(reopened(json.dumps(draft)), (201, {"id": 1000007}))
                    self.assertEqual(reopened(json.dumps({**draft, "title": "Changed"}))[0], 409)
                    self.assertEqual(received, [("/notices", {"title": "[public] Notice", "body": "Body"})])
                finally:
                    for server in reversed(servers):
                        server.shutdown()
                    for thread in threads:
                        thread.join()
