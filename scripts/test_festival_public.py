import json
import unittest

from serve_festival_public import read_public


PUBLIC = {"id": 1, "title": "[공개] 축제 안내", "body": "Synthetic", "created_at": "2026-12-09T01:00:00Z"}
PRIVATE = {"id": 2, "title": "내부 확인용", "body": "Synthetic private", "created_at": "2026-12-09T02:00:00Z"}


class FestivalPublicTests(unittest.TestCase):
    def test_filters_private_rows_and_matches_the_live_detail(self):
        def upstream(path):
            if path == "/notices/1":
                data = PUBLIC
            elif path == "/notices/2":
                data = PRIVATE
            else:
                self.assertEqual(path, "/notices?page=1&page_size=100")
                data = {"items": [PRIVATE, PUBLIC], "has_next": False}
            return 200, json.dumps(data).encode(), None

        status, body, _ = read_public("/notices?page=1&page_size=20", upstream)
        self.assertEqual(status, 200)
        notices = json.loads(body)["items"]
        self.assertEqual([row["id"] for row in notices], [1000001])
        self.assertEqual(notices[0]["title"], "축제 안내")
        status, body, _ = read_public("/notices/1000001", upstream)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), notices[0])
        self.assertEqual(read_public("/notices/1000002", upstream)[0], 404)

    def test_forwards_upstream_unavailable_instead_of_an_empty_list(self):
        failed = lambda _path: (503, b'{}', None)
        self.assertEqual(read_public("/notices?page=1&page_size=20", failed)[0], 503)
        self.assertEqual(read_public("/notices/1000001", failed)[0], 503)
