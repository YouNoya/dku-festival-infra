import unittest

from notice_s1_live import LiveRun


class LiveRunTests(unittest.TestCase):
    def test_concurrent_start_is_rejected_until_worker_ends(self):
        run = LiveRun()
        self.assertTrue(run.begin())
        self.assertFalse(run.begin())
        run.record("ready", http=200, notice_id=1, backend="a")
        run.record("outage", http=503)
        run.record("recovering", http=200, backend="b")
        run.record("recovered", http=200, backend="b", elapsed_s=22.5)
        self.assertEqual([e["http"] for e in run.snapshot()["events"] if "http" in e], [200, 503, 200, 200])
        self.assertEqual(run.snapshot()["notice_id"], 1)
        self.assertTrue(run.snapshot()["running"])
        run.finish(True)
        self.assertFalse(run.snapshot()["running"])
        self.assertTrue(run.begin())
        self.assertEqual(run.snapshot()["phase"], "preparing")

    def test_failed_observation_does_not_invent_a_status(self):
        run = LiveRun()
        run.begin()
        run.record("stopping")
        run.finish(False)
        data = run.snapshot()
        self.assertEqual(data["phase"], "failed")
        self.assertNotIn("http", data["events"][-1])


if __name__ == "__main__":
    unittest.main()
