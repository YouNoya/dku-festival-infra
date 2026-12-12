"""Run in the API container, with no network or live database needed."""
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import unittest
from unittest.mock import patch

os.environ["NOTICES_LIST_CACHE_SECONDS"] = "2"
sys.path.insert(0, "/app")
import app


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.cache = app.FirstPageCache()

    def test_first_page_only(self):
        with patch.object(app, "read_page", return_value={}) as query:
            app.first_page.invalidate()
            for page, size, outcome in [(1,20,"MISS"),(1,20,"HIT"),(2,20,"BYPASS"),(1,5,"BYPASS")]:
                res = app.Response()
                app.list_notices(res, page, size)
                self.assertEqual(res.headers["X-Notice-Cache"], outcome)
            self.assertEqual(query.call_count,3)

    def test_ttl_is_not_extended_by_hits(self):
        with patch.object(app, "monotonic", side_effect=[0,1.99,2,2]):
            self.assertEqual(self.cache.read(lambda:1), (1,"MISS"))
            self.assertEqual(self.cache.read(lambda:2), (1,"HIT"))
            self.assertEqual(self.cache.read(lambda:3), (3,"MISS"))

    def test_failed_refresh_is_not_cached(self):
        def fail():
            raise app.Error()
        with patch.object(app,"monotonic",side_effect=[0,2,3,3]):
            self.cache.read(lambda:1)
            with self.assertRaises(app.Error):
                self.cache.read(fail)
            self.assertEqual(self.cache.read(lambda:2), (2,"MISS"))

    def test_concurrent_miss(self):
        with patch.object(app,"monotonic",return_value=1), ThreadPoolExecutor(8) as pool:
            outcomes = list(pool.map(lambda _:self.cache.read(lambda:1)[1],range(32)))
            self.assertEqual(outcomes.count("MISS"),1)
            self.assertEqual(outcomes.count("HIT"),31)

    def test_only_successful_commit_invalidates(self):
        from unittest.mock import MagicMock
        app.first_page.invalidate()
        app.first_page.read(lambda:1)
        connection = MagicMock()
        with patch.object(app, "database",return_value=connection):
            item = app.NoticeInput(title="test",body="test")
            connection.__exit__.side_effect = app.Error()
            with self.assertRaises(app.Error):
                app.create_notice(item)
            self.assertEqual(app.first_page.read(lambda:2),(1,"HIT"))
            connection.__exit__.side_effect = None
            connection.__exit__.return_value = False
            app.create_notice(item)
            self.assertEqual(app.first_page.read(lambda:2),(2,"MISS"))


if __name__=="__main__":
    unittest.main(verbosity=2)
