from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from notice_review_publish import collect_snapshot, publish_if_changed


BASE_ROW = {"id": 4, "body": "Demo body", "created_at": "2026-12-09T09:03:00Z"}


class NoticeReviewPublishTests(unittest.TestCase):
    def test_only_marked_titles_are_sent_and_marker_is_removed(self):
        pages = [
            {"items": [dict(BASE_ROW, title="Internal")], "has_next": True},
            {"items": [dict(BASE_ROW, id=3, title="[공개] [긴급] Demo")], "has_next": False},
        ]
        snapshot = collect_snapshot(lambda page: pages[page - 1])
        self.assertEqual([row["title"] for row in snapshot["notices"]], ["[긴급] Demo"])

    def test_failed_send_is_retried_and_identical_snapshots_are_skipped(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "snapshot.sha256"
            attempts = []

            def sender(data):
                attempts.append(data)
                if len(attempts) == 1:
                    raise OSError("temporary error")

            snapshot = {"notices": []}
            with self.assertRaises(OSError):
                publish_if_changed(snapshot, state, sender)
            self.assertFalse(state.exists())
            self.assertTrue(publish_if_changed(snapshot, state, sender))
            self.assertFalse(publish_if_changed(snapshot, state, sender))
            self.assertEqual(len(attempts), 2)

    def test_source_id_collision_does_not_produce_a_partial_snapshot(self):
        repeated = dict(BASE_ROW, title="[공개] Demo")
        with self.assertRaises(ValueError):
            collect_snapshot(lambda page: {"items": [repeated], "has_next": True})


if __name__ == "__main__":
    unittest.main()
