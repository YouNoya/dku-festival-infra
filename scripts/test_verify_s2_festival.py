"""No requests are generated. Exercise submitted measurements and synthetic counterexamples."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from verify_s2_festival import comparison, verify, verify_public


class S2VerdictTests(unittest.TestCase):
    def setUp(self):
        self.a = dict(visitors=100, sent=300, ok=300, matched=300, actual=20, stop=None,
                      db_sessions=300, vm_p95=30)
        self.b = dict(self.a, db_sessions=8, vm_p95=5)

    def test_strict_improvement(self):
        for change in (dict(vm_p95=30), dict(vm_p95=31), dict(db_sessions=300), dict(db_sessions=400)):
            with self.subTest(change=change):
                self.assertFalse(comparison(self.a, dict(self.b, **change))["target_met"])

    def test_sessions_per_success(self):
        # Fewer sessions in total, but more per success.
        b = dict(self.b, db_sessions=299, ok=297, matched=297)
        self.assertFalse(comparison(self.a,b)["target_met"])
        self.assertTrue(comparison(self.a,dict(b,actual=19,db_sessions=296))["target_met"])

    def test_incomplete_pair(self):
        for change in (dict(visitors=99),dict(actual=18.999),dict(ok=296,matched=296),
                       dict(matched=299),dict(sent=0,ok=0,matched=0),dict(stop="timeout"),
                       dict(vm_p95=None),dict(db_sessions=None)):
            with self.subTest(change=change):
                for pair in ((self.a,dict(self.b,**change)),(dict(self.a,**change),self.b)):
                    self.assertFalse(comparison(*pair)["target_met"])

    def test_zero_baseline(self):
        self.assertFalse(comparison(dict(self.a,vm_p95=0,db_sessions=0),self.b)["target_met"])

    def test_preserved_run_and_counterexample(self):
        root = Path(__file__).resolve().parents[1] / "evidence/notice-service-vm/s2-festival/61e2e48181259bc1"
        def read(name):
            return json.loads((root / name).read_text(encoding="utf8"))
        self.assertEqual(verify(root),read("verification.json"))
        files = {f: read(f) for f in ("public-result.json","evidence.json","measurement.json")}
        stage = files["measurement.json"]["runs"][1]["stages"][3]
        stage["db_after"]["sessions"] = stage["db_before"]["sessions"] + 400
        for name in ("public-result.json","evidence.json"):
            files[name]["stages"][8]["db_sessions"] = 400
        with patch.object(Path, "read_text", new=lambda p, **kwargs: json.dumps(files[p.name])):
            result = verify(root)
            self.assertEqual(result["session_drop_pct"],-27.8)
            self.assertFalse(result["target_met"])


class PublicReviewTests(unittest.TestCase):
    directory = Path(__file__).resolve().parents[1] / "evidence/notice-service-vm/public-review-20261213"

    def setUp(self):
        self.api, self.proof = [
            json.loads((self.directory / filename).read_text(encoding="utf8"))
            for filename in ("s2.json", "proof.json")
        ]

    def test_reported_run(self):
        result = verify(self.directory)
        self.assertEqual(result["unique_matches"], 1770)
        self.assertEqual(result["decision_to_switch_s"], 7.999)
        self.assertEqual((result["p95_drop_pct"], result["session_drop_pct"]), (62.79, 97.44))
        self.assertTrue(result["target_met"])

    def test_replayed_request(self):
        first, second = self.proof["stages"][0]["samples"][:2]
        second["vm_log"]["request_id"] = second["request_id"] = first["request_id"]
        with self.assertRaisesRegex(ValueError, "log mismatch"):
            verify_public(self.api, self.proof)

    def test_modified_summary(self):
        self.api["stages"][8]["vm_p95"] = self.proof["stages"][8]["vm_p95"] = 0
        with self.assertRaisesRegex(ValueError, "metrics"):
            verify_public(self.api, self.proof)

    def test_missing_samples(self):
        self.proof["stages"][9]["samples"].pop()
        with self.assertRaisesRegex(ValueError, "missing slots"):
            verify_public(self.api, self.proof)

    def test_session_regression(self):
        self.api["stages"][8]["db_sessions"] = self.proof["stages"][8]["db_sessions"] = 400
        self.assertFalse(verify_public(self.api, self.proof)["target_met"])

    def test_switch_out_of_order(self):
        self.api["switched_at"] = self.proof["switched_at"] = self.api["started_at"]
        with self.assertRaisesRegex(ValueError, "decision order"):
            verify_public(self.api, self.proof)
