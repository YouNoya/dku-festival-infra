import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch, Mock

import notice_guardian as g


def sample(offset, live=200, ready=503, listing=503):
    return {k: dict(at=g.stamp(time.time()+offset), status=v, error=None)
            for k, v in zip(g.ROUTES, [live, ready, listing])}


class TestGuardian(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        p = patch.multiple(g, STATE=self.folder, ARM=self.folder/"arm", CONFIG=self.folder,
                           LOCK=str(self.folder/"guard.lock"))
        p.start()
        self.addCleanup(p.stop)
        self.db = g.open_db()
        self.addCleanup(self.db.close)
        self.s = dict(id="a"*64, state="exited", health="unhealthy", code=1, oom=False, error=False,
                      started="same", finished=g.stamp(time.time()-4), api_id="api", api=True)
        self.good = dict(self.s, at=time.time()-10, state="running", health="healthy")
        self.rows = [sample(-2), sample(-1), sample(0)]

    def allowed(self, **overrides):
        opts = dict(s=self.s, history=self.rows, good=self.good, now=time.time(),
                    maintenance=False, recent_start=False)
        return g.permit(**(opts | overrides))

    def test_narrow_policy(self):
        self.assertIsNone(self.allowed())
        self.assertIsNone(self.allowed(s=dict(self.s, code=2)))
        for code in (0, 3, 125, 137, 143):
            self.assertTrue(self.allowed(s=dict(self.s, code=code)))
        self.assertIsNone(self.allowed(s=dict(self.s, code=0), drill=True))
        self.assertTrue(self.allowed(drill=True))

    def test_risk_requires_review(self):
        for flag in (dict(state="running"), dict(api=False), dict(oom=True), dict(error=True),
                     dict(id="b"), dict(api_id="new"), dict(started="new"),
                     dict(finished=g.stamp(time.time()-50))):
            self.assertTrue(self.allowed(s=self.s | flag))
        for flag in (dict(maintenance=True), dict(recent_start=True), dict(good=None),
                     dict(good=dict(self.good, at=time.time()-120))):
            self.assertTrue(self.allowed(**flag))

    def test_must_have_fresh_complete_streak(self):
        for s in (sample(-9),sample(0,live=503),sample(0,listing=200),sample(0,ready=None)):
            self.assertTrue(self.allowed(history=self.rows[:2]+[s]))
        self.assertTrue(self.allowed(history=self.rows[:2]))

    def test_duplicate_reboot_and_repeat(self):
        now = time.time()
        self.assertTrue(g.claim(self.db, "one", self.s, now))
        other = g.open_db()
        self.addCleanup(other.close)
        self.assertFalse(g.claim(other, "two", self.s, now + g.COOLDOWN + 1))
        self.assertFalse(g.claim(other, "three", dict(self.s, finished="new"), now+30))

    def test_manual_signal_or_diagnostic_blocks(self):
        for events, line, expected in [("die", b"", False), ("kill\ndie", b"", True),
                                       ("die\nstop", b"", True), ("", b"", True),
                                       ("die", b"PANIC", True), ("die", b"FATAL", True)]:
            with patch.object(g, "docker", return_value=events), patch.object(g.subprocess,"run",
                    return_value=SimpleNamespace(stdout=line,stderr=b"")):
                self.assertEqual(g.exit_risk(self.s),expected)

    def dispatch(self, issue="one"):
        with patch.dict("sys.modules", {"fcntl":SimpleNamespace(flock=Mock(),LOCK_EX=2,LOCK_NB=4)}):
            return g.dispatch(self.db, issue, self.s, self.rows, self.good, None)

    def test_sends_once_even_after_unknown(self):
        with patch.object(g,"probe",return_value=sample(0)), patch.object(g,"inspect",return_value=self.s), \
             patch.object(g,"disk_safe",return_value=True), patch.object(g,"exit_risk",return_value=False), \
             patch.object(g,"docker",side_effect=TimeoutError) as start:
            self.assertEqual(self.dispatch(),"command_uncertain")
            self.assertEqual(self.dispatch("two"),"already_claimed")
            start.assert_called_once_with("start",self.s["id"])

    def test_final_rechecks(self):
        with patch.object(g,"probe",return_value=sample(0)) as probe, \
             patch.object(g,"inspect",return_value=self.s) as inspect, \
             patch.object(g,"disk_safe",return_value=False) as disk, \
             patch.object(g,"exit_risk",return_value=False), patch.object(g,"docker") as start:
            self.assertEqual(self.dispatch(),"disk_pressure")
            disk.return_value=True
            probe.return_value=sample(0,ready=200)
            self.assertTrue(self.dispatch())
            probe.return_value=sample(0)
            inspect.side_effect=[self.s,dict(self.s,state="running")]
            self.assertTrue(self.dispatch())
            start.assert_not_called()

    def test_persistent_review_and_recovery(self):
        with patch.object(g,"probe",return_value=sample(0)) as probe, \
             patch.object(g,"inspect",return_value=dict(self.s,code=0)) as inspect, \
             patch.object(g,"docker") as start, patch.object(g,"customer_check",return_value=(1,"match")), \
             patch.object(g,"replication",return_value=True):
            guard=g.Guard(self.db)
            guard.good=self.good
            for _ in range(3):
                guard.tick()
            again=g.Guard(self.db)
            self.assertTrue(again.issue)
            self.assertEqual(again.issue["key"],guard.issue["key"])
            for _ in range(5):
                again.tick()
            start.assert_not_called()
            probe.return_value=sample(0,ready=200,listing=200)
            inspect.return_value=self.good
            for _ in range(3):
                again.tick()
            self.assertIsNone(again.issue)
            self.assertEqual([r[0] for r in self.db.execute("SELECT kind FROM events")],
                             ["incident","review","recovered"])

    def test_slack_private_delivery_and_retry(self):
        self.assertIsNone(g.WEBHOOK.fullmatch("https://example.org/"))
        (self.folder/"slack").write_text("fixture")
        g.emit(self.db,"incident-id","review",reason="maintenance")
        with patch.object(g,"send_slack",side_effect=TimeoutError):
            g.deliver(self.db)
        self.assertEqual(self.db.execute("SELECT delivery FROM events").fetchone()[0],"queued")
        self.db.execute("UPDATE events SET retry=0")
        with patch.object(g,"send_slack",return_value=True):
            g.deliver(self.db)
        self.assertEqual(self.db.execute("SELECT delivery FROM events").fetchone()[0],"sent")

    def test_expired_drill_not_reused(self):
        g.ARM.write_text(json.dumps(dict(self.s,run="test")))
        self.assertEqual(g.marker(self.s),"test")
        self.assertIsNone(g.marker(dict(self.s,finished="other")))
        with patch.object(g.time,"time",return_value=time.time()+120):
            self.assertIsNone(g.marker(self.s))

    def test_unplanned_exit_allowed_once_and_verified(self):
        with patch.object(g,"probe",return_value=sample(0)) as probe, \
             patch.object(g,"inspect",return_value=self.s) as inspect, \
             patch.object(g,"exit_risk",return_value=False), patch.object(g,"disk_safe",return_value=True), \
             patch.object(g,"replication",return_value=True), patch.object(g,"docker") as start, \
             patch.object(g,"customer_check",return_value=(1,"match")), \
             patch.dict("sys.modules", {"fcntl":SimpleNamespace(flock=Mock(),LOCK_EX=2,LOCK_NB=4)}):
            guard=g.Guard(self.db)
            guard.good=self.good
            guard.expected=(1,"match")
            for _ in range(6):
                guard.tick()
            start.assert_called_once_with("start",self.s["id"])
            probe.return_value=sample(0,ready=200,listing=200)
            inspect.return_value=self.good
            for _ in range(3):
                guard.tick()
            self.assertEqual([r[0] for r in self.db.execute("SELECT kind FROM events")],
                             ["incident","dispatch","started","recovered"])

    def test_real_delayed_503_responses_in_one_window(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from http.client import HTTPConnection
        class FakePool(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                live = self.path == "/health/live"
                if not live:
                    time.sleep(2.01)
                self.send_response(200 if live else 503)
                self.end_headers()
                self.wfile.write(b"{}")
        server = ThreadingHTTPServer(("127.0.0.1",0), FakePool)
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with patch.object(g,"HTTPConnection",side_effect=lambda h,p,timeout:HTTPConnection(h,server.server_port,timeout=timeout)):
            rows=[g.probe() for _ in range(4)]
        for sample_row in rows:
            self.assertEqual([r["status"] for r in sample_row.values()],[200,503,503])
        self.assertTrue(g.streak(rows[:3],503,g.epoch(rows[2]["list"]["at"])+.1))
        self.assertTrue(g.streak(rows,503,time.time()))

    def test_slack_layout_and_privacy(self):
        event = dict(kind="incident", at="2026-12-12T15:08:07.000Z", incident="12345678"+"f"*24,
                     samples=[sample(-2),sample(-1),sample(0)], drill="private-value",
                     db={"state":"exited","id":"private-value"}, body="private-value")
        message=g.slack_payload(event)
        self.assertEqual(message["blocks"][0]["type"],"header")
        self.assertNotIn("private-value",json.dumps(message))
        for word in ("통제 시험","12.13 00:08:07 KST","사건 12345678","준비 상태 503","공지 목록 503","DB 종료"):
            self.assertIn(word,message["text"])
        event["samples"][-1]["list"].update(status=None,error="TimeoutError")
        self.assertIn("공지 목록 응답 없음",g.slack_payload(event)["text"])
        for kind in g.LABELS:
            msg=g.slack_payload(dict(event,kind=kind,reason="private-value"))
            self.assertNotIn("private-value",json.dumps(msg))
            self.assertLess(len(msg["blocks"][0]["text"]["text"]),150)

    def test_slack_recovery_clock_and_review(self):
        with patch.object(g,"stamp",side_effect=["2026-12-12T12:01:00.000Z","2026-12-12T12:01:09.006Z"]):
            g.emit(self.db,"k","incident")
            g.emit(self.db,"k","recovered",samples=[])
        event=json.loads(self.db.execute("SELECT payload FROM events WHERE kind='recovered'").fetchone()[0])
        self.assertIn("9.006초",g.slack_payload(event)["text"])
        review=g.slack_payload(dict(event,kind="review",reason="cooldown"))["text"]
        self.assertIn("최근 1시간",review)
        self.assertIn("승인할 수 없습니다",review)
        self.assertNotIn("9.006초",review)

    def test_slack_transport_requires_ok(self):
        client=Mock()
        response=client.getresponse.return_value
        target="https://"+"hooks.slack.com"+"/services/"+"test/"*2+"fixture"
        with patch.object(g,"HTTPSConnection",return_value=client):
            for status,body,expected in [(200,b"ok",True),(200,b"error",False),(429,b"ok",False)]:
                response.status,response.read.return_value=status,body
                self.assertEqual(g.send_slack(target,dict(kind="slack_test",at=g.stamp())),expected)
                self.assertIn("blocks",json.loads(client.request.call_args.args[2]))
