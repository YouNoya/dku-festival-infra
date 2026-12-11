"""Run HTTP and lifecycle checks against the local notices Compose stack."""
import json
from pathlib import Path
import subprocess
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4


ROOT = Path(__file__).resolve().parents[1]



def compose(*args):
    return subprocess.run(
        ["docker", "compose", "--env-file", ".env.notices", *args],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=60,
        encoding="utf-8", errors="replace",
    ).stdout


def setUpModule():
    global PORT, BASE_URL
    host, port = compose("port", "api", "8000").strip().rsplit(":", 1)
    if host != "127.0.0.1":
        raise AssertionError(f"Expected loopback binding, observed {host}")
    PORT = int(port)
    BASE_URL = f"http://127.0.0.1:{PORT}"


def request(path, data=None):
    body = None if data is None else json.dumps(data).encode("utf-8")
    req = Request(BASE_URL + path, data=body, headers={"Content-Type": "application/json"})
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, json.load(response)


def wait_ready(expected=200, seconds=45):
    deadline = time.monotonic() + seconds
    while True:
        try:
            status, _, _ = request("/health/ready")
            if status == expected:
                return
            observed = f"HTTP {status}"
        except OSError as error:
            observed = str(error)
        if time.monotonic() >= deadline:
            raise AssertionError(f"Expected readiness HTTP {expected}; observed {observed}")
        time.sleep(0.5)


class NoticeApiTests(unittest.TestCase):
    def create_notice(self, title="테스트 공지", body="로컬 통합 시험"):
        code, headers, result = request("/notices", {"title": title, "body": body})
        self.assertEqual(code, 201)
        self.assertIsInstance(result["id"], int)
        self.assertRegex(result["created_at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual((result["title"], result["body"]), (title, body))
        return result, headers["X-Request-ID"]

    def test_health_and_version(self):
        wait_ready(seconds=5)
        self.assertEqual(request("/health/live")[0], 200)
        status, _, body = request("/version")
        self.assertEqual(status, 200)
        self.assertRegex(body["version"], r"^\d+\.\d+\.\d+")

    def test_create_detail_and_newest_first_pages(self):
        first, _ = self.create_notice()
        second, _ = self.create_notice(title="두 번째 테스트 공지")
        status, _, detail = request(f'/notices/{first["id"]}')
        self.assertEqual((status, detail), (200, first))
        for page, item in [(1, second), (2, first)]:
            status, _, result = request(f"/notices?page={page}&page_size=1")
            self.assertEqual(status, 200)
            self.assertEqual(result["items"], [item])
            self.assertEqual((result["page"], result["page_size"]), (page, 1))
        self.assertTrue(request("/notices?page_size=1")[2]["has_next"])

    def test_bad_input_and_missing_notice(self):
        invalid = [
            {"title": "\t \u3000", "body": "ok"},
            {"title": "ok", "body": "\n  "},
            {"title": "a" * 121, "body": "ok"},
            {"title": "ok", "body": "a" * 5001},
            {"title": "ok", "body": "a\u0000b"},
            {"title": 3, "body": "ok"},
            {"title": "ok"},
            {"title": "ok", "body": "ok", "id": 1},
        ]
        for body in invalid:
            with self.subTest(fields=list(body), title_type=type(body.get("title")).__name__):
                self.assertEqual(request("/notices", body)[0], 422)
        self.assertEqual(request("/notices?page=0")[0], 422)
        self.assertEqual(request("/notices?page_size=101")[0], 422)
        self.assertEqual(request("/notices/9223372036854775807")[0], 404)

    def test_request_id_correlates_with_log_and_hides_body_and_query(self):
        marker = uuid4().hex
        status, headers, notice = request(f"/notices?sample={marker}", {"title": "Log check", "body": marker})
        self.assertEqual(status, 201)
        request_id = headers["X-Request-ID"]
        detail_path = f'/notices/{notice["id"]}'
        status, headers, _ = request(detail_path)
        self.assertEqual(status, 200)
        detail_id = headers["X-Request-ID"]
        self.assertEqual(UUID(request_id).hex, request_id.replace("-", ""))
        deadline = time.monotonic() + 5
        while True:
            logs = compose("logs", "--no-color", "--no-log-prefix", "--tail", "100", "api")
            records = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
            matches = [row for row in records if row.get("request_id") == request_id]
            details = [row for row in records if row.get("request_id") == detail_id]
            if (matches and details) or time.monotonic() >= deadline:
                break
            time.sleep(0.2)
        self.assertEqual(len(matches), 1)
        row = matches[0]
        self.assertEqual((row["method"], row["path"], row["status_code"]), ("POST", "/notices", 201))
        self.assertTrue(row["timestamp"])
        self.assertGreaterEqual(row["duration_ms"], 0)
        self.assertEqual(len(details), 1)
        self.assertEqual((details[0]["method"], details[0]["path"], details[0]["status_code"]),
                         ("GET", detail_path, 200))
        self.assertNotIn(marker, logs)

    def test_api_restart_keeps_notice(self):
        notice, _ = self.create_notice()
        compose("restart", "api")
        wait_ready()
        self.assertEqual(request(f'/notices/{notice["id"]}')[2], notice)

    def test_db_stop_changes_readiness_and_restart_restores_it(self):
        wait_ready()
        notice, _ = self.create_notice()
        try:
            compose("stop", "db")
            wait_ready(expected=503)
            self.assertEqual(request("/health/live")[0], 200)
            self.assertEqual(request("/notices")[0], 503)

            compose("stop", "api")
            compose("up", "-d", "--no-deps", "api")
            wait_ready(expected=503)
            self.assertEqual(request("/health/live")[0], 200)
        finally:
            compose("start", "db")
            wait_ready()
        self.assertEqual(request(f'/notices/{notice["id"]}')[2], notice)

    def test_only_api_port_is_published_on_loopback(self):
        for service, expected in [
            ("api", [{"HostIp": "127.0.0.1", "HostPort": str(PORT)}]),
            ("db", []),
        ]:
            container = compose("ps", "-q", service).strip()
            self.assertTrue(container)
            result = subprocess.run(
                ["docker", "inspect", "--format", "{{json .NetworkSettings.Ports}}", container],
                check=True, capture_output=True, text=True, timeout=10,
            )
            ports = json.loads(result.stdout)
            published = [entry for bindings in (ports or {}).values() for entry in bindings or []]
            self.assertEqual(published, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
