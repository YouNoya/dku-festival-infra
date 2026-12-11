import io
from contextlib import redirect_stdout
import unittest

from measure_notice_growth import demo_progress, format_demo_stage


class NoticeGrowthDemoTests(unittest.TestCase):
    def test_growth_summary_labels_success_latency_and_database(self):
        stage = {
            "name": "growth_20",
            "target_rps": 20,
            "missed_schedule": 0,
            "skipped_capacity": 0,
            "stop_reason": None,
            "summary": {"total": 300, "http_200_complete": 300, "actual_rps": 19.99,
                        "client_ms": {"p95": 221.09}, "vm_ms": {"p95": 8.62},
                        "db_sessions_delta": 11},
        }
        summary = format_demo_stage(stage)
        self.assertIn("[요청량 10배]", summary)
        self.assertIn("목표 초당 20건", summary)
        self.assertIn("실제 초당 19.99건", summary)
        self.assertIn("성공 300/300건", summary)
        self.assertIn("서버 8.62ms", summary)
        self.assertIn("촬영 PC 221.09ms", summary)
        self.assertIn("새 DB 연결 11건", summary)

    def test_missing_and_unsent_samples_are_visible(self):
        stage = {
            "name": "step_5", "target_rps": 5, "missed_schedule": 2, "skipped_capacity": 1,
            "stop_reason": "repeated_ready_failure",
            "summary": {"total": 1, "http_200_complete": 0, "actual_rps": None,
                        "client_ms": {"p95": None}, "vm_ms": {"p95": None}, "db_sessions_delta": None},
        }
        summary = format_demo_stage(stage)
        self.assertIn("미측정", summary)
        self.assertNotIn("미측정ms", summary)
        self.assertIn("실패 1건", summary)
        self.assertIn("미발송 3건", summary)
        self.assertIn("준비 상태 연속 실패", summary)

    def test_stage_with_no_requests_is_reported_as_unmeasured(self):
        stage = {
            "name": "steady", "target_rps": 2, "missed_schedule": 0, "skipped_capacity": 0,
            "stop_reason": "health_before",
            "summary": {"actual_rps": None, "db_sessions_delta": None},
        }
        summary = format_demo_stage(stage)
        self.assertIn("조회 표본 없음", summary)
        self.assertIn("시작 전 상태 확인 실패", summary)
        self.assertNotIn("0/0", summary)

    def test_progress_announces_the_rate_before_the_stage_runs(self):
        console = io.StringIO()
        with redirect_stdout(console):
            demo_progress("stage_start", {"name": "growth_20", "target_rps": 20, "duration": 15})
        self.assertIn("초당 20건으로 15초간 조회", console.getvalue())


if __name__ == "__main__":
    unittest.main()
