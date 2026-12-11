"""Regression checks for read-only entry point failover."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest

from notice_ha_entry import entry_point


@contextmanager
def mock_api(ready, status=200):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            response = 200 if ready else 503
            if self.path != "/health/ready":
                response = status
            self.send_response(response)
            self.end_headers()
            self.wfile.write(b"reply")

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class EntryTests(unittest.TestCase):
    def request(self, address, path, method="GET"):
        with entry_point(0, address) as gateway:
            thread = Thread(target=gateway.serve_forever, daemon=True)
            thread.start()
            conn = HTTPConnection("127.0.0.1", gateway.server_port, timeout=3)
            try:
                conn.request(method, path)
                with conn.getresponse() as response:
                    return response.status, response.getheader("X-Notice-HA-Route"), response.read()
            finally:
                conn.close()
                gateway.shutdown()
                thread.join()

    def test_second_path_serves_when_first_is_unreachable(self):
        with mock_api(True) as back:
            with mock_api(True) as removed:
                pass
            self.assertEqual(self.request((removed, back), "/notices"), (200, "b", b"reply"))

    def test_unready_standby_does_not_serve_even_when_its_festival_is_ok(self):
        with mock_api(False) as first, mock_api(False) as second:
            self.assertEqual(self.request((first, second), "/festival")[0], 503)

    def test_404_is_terminal_and_post_is_rejected(self):
        with mock_api(True, 404) as first, mock_api(True) as second:
            self.assertEqual(self.request((first, second), "/notices/42")[:2], (404, "a"))
            self.assertEqual(self.request((first, second), "/notices", "POST")[0], 405)


if __name__ == "__main__":
    unittest.main()
