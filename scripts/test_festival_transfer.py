"""Exercise the real loopback relay with generated credentials and no remote DB."""
import gzip
from hashlib import sha256
import hmac
from http.client import HTTPConnection
import secrets
from threading import Thread
import unittest

from notice_festival_relay import read_server


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.secret = secrets.token_hex(32)
        self.run_id = secrets.token_hex(8)
        self.calls = 0
        self.status = 200
        self.raw = b'{"items":["' + b'a' * 1500 + b'"]}'

    def start(self, purpose="festival-live-read:", backend=None):
        self.auth = hmac.new(self.secret.encode(), (purpose + self.run_id).encode(), sha256).hexdigest()

        def reader(path):
            self.calls += 1
            return self.status, self.raw, backend

        self.server = read_server(self.secret, self.run_id, 0, purpose=purpose, reader=reader)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, digest="", authenticated=True):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            headers = {"X-Notice-Transfer": "gzip-v1", "X-Notice-Digest": digest, "Accept-Encoding": "gzip"}
            if authenticated:
                headers["Authorization"] = "Bearer " + self.auth
            conn.request("GET", "/notices?page=1&page_size=20", headers=headers)
            with conn.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_full_then_unchanged_then_updated(self):
        self.start()
        status, headers, raw = self.get()
        self.assertEqual((status, headers.get("Content-Encoding")), (200, "gzip"))
        self.assertEqual(gzip.decompress(raw), self.raw)
        digest = sha256(self.raw).hexdigest()
        status, headers, raw = self.get(digest)
        self.assertEqual((status, headers.get("X-Notice-Match"), raw), (204, digest, b""))
        self.raw = b'{"items":[]}'
        self.assertEqual(self.get(digest)[2], self.raw)
        self.assertEqual(self.calls, 3)

    def test_auth_and_failure_cannot_reuse_previous_body(self):
        self.start()
        digest = sha256(self.raw).hexdigest()
        self.assertEqual(self.get(digest, False)[0], 401)
        self.status = 503
        self.assertEqual(self.get(digest)[0], 503)
        self.assertEqual(self.calls, 1)

    def test_growth_gzip_always_reads_and_transfers_the_current_response(self):
        self.start("notice-trial-read:", backend="s2-4")
        for _ in range(2):
            status, headers, raw = self.get(sha256(self.raw).hexdigest())
            self.assertEqual((status, headers.get("X-Notice-Backend")), (200, "s2-4"))
            self.assertEqual(gzip.decompress(raw), self.raw)
        self.assertEqual(self.calls, 2)
        self.status = 503
        self.assertEqual(self.get()[0], 503)

    def test_trial_does_not_use_digest(self):
        self.start("notice-trial-read:")
        self.assertEqual(self.get(sha256(self.raw).hexdigest())[2], self.raw)
