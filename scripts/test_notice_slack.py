import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock
import notice_slack_gate as sg
import notice_guardian as g
import notice_guardian_slack as bridge


class ApprovalTest(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.p=Path(d.name)
        self.cfg=dict(team="workspace",channel="channel",owner="owner",app="app")
        self.gate=self.build()
        self.key="a"*32
        self.exp=time.time()+80
        self.rpc=lambda op,k,**kw:self.gate.rpc(dict(op=op,key=k,**kw))["state"]
        self.conn=g.open_db(self.p/"test.db")
        self.addCleanup(self.conn.close)
        self.s=dict(id="0"*64, api_id="1"*64, started="start",state="exited",api=True,
                    code=1,health="unhealthy",finished=g.stamp(time.time()-5),oom=False,error=False)
        self.rows=[{k:dict(status=200 if k=="live" else 503,at=g.stamp(time.time()+dt),error=None)
                    for k in g.ROUTES} for dt in [-2,-1,0]]
        self.guard=g.Guard(self.conn)
        self.guard.good=dict(self.s,state="running",at=time.time()-12)
        self.guard.issue=dict(key=self.key,run=None,at=g.stamp(),escalated=True)
        self.guard.history=self.rows
        (self.p/"slack").touch()
        for ctx in [patch.multiple(g,CONFIG=self.p,ARM=self.p/"empty",STATE=self.p,LOCK=str(self.p/"lock")),
                    patch.object(bridge,"rpc",side_effect=self.rpc),patch.object(g,"inspect",return_value=self.s),
                    patch.object(g,"exit_risk",return_value=False),patch.object(g,"disk_safe",return_value=True),
                    patch.object(g,"probe",return_value=self.rows[-1]),patch.object(g,"docker"),
                    patch("builtins.print")]:
            ctx.start()
            self.addCleanup(ctx.stop)

    def build(self):
        gate=sg.Gate(self.p,self.cfg,lambda b: True)
        gate.online.set()
        self.addCleanup(gate.db.close)
        self.addCleanup(gate.cp.close)
        return gate

    def payload(self,yes=True):
        row=self.gate.by_id(self.key)
        return dict(type="block_actions",team=dict(id="workspace"),channel=dict(id="channel"),
                    user=dict(id="owner"),api_app_id="app",actions=[dict(type="button",
                    action_id="guardian_allow" if yes else "guardian_deny",value=self.key+":"+row["nonce"])])

    def public_trial(self):
        self.gate.public_secret=b"test-only"
        return dict(id="b"*16,phase="awaiting",approve_until=(time.time()+80)*1000,
            evidence=dict(proposal_id=self.key,db="exited",at=g.stamp(time.time()-10),routes=dict(live=[200],ready=[503]*3,list=[503]*3)))

    def test_web_wins_and_card_edited_after_restart(self):
        t=self.public_trial()
        self.gate.bot={"token":"dummy"}
        ts="1797000000.012345"
        with patch.object(sg,"post",return_value=json.dumps(dict(ok=True,channel="channel",ts=ts)).encode()) as api:
            self.gate.sync_public(t)
            self.gate.send_due()
            self.gate.send_due()
            self.assertEqual(api.call_args.args[1],"/api/chat.postMessage")
            self.assertEqual(self.gate.by_id(self.key)["message_ts"],ts)
            self.gate=self.build()
            self.gate.bot={"token":"dummy"}
            final=dict(t,phase="approved",decision_channel="web",approved_at="2026-12-13T05:47:27.082Z")
            self.gate.sync_public(final)
            self.gate.sync_public(final)
            self.assertTrue(self.gate.send_due())
            self.assertFalse(self.gate.edit_due())
            self.assertEqual(api.call_count,2)
            self.assertEqual(api.call_args.args[1],"/api/chat.update")
            body=api.call_args.args[2]
            self.assertEqual(body["ts"],ts)
            self.assertIn("웹 평가자",body["text"])
            self.assertIn("2026.12.13 14:47:27.082 KST",body["text"])
            self.assertNotIn("actions",json.dumps(body))
            self.assertEqual(self.gate.by_id(self.key)["edit_state"],"updated")

    def test_slack_rejection_waits_for_confirmation(self):
        t=self.public_trial()
        self.gate.sync_public(t)
        p=self.payload(False)
        p["actions"][0]["action_id"]="public_s1_deny"
        p["response_url"]="https://hooks.slack.com/actions/TTEST/BTEST/dummy"
        with patch.object(sg.threading,"Thread"):
            self.assertTrue(self.gate.receive(p))
        self.assertFalse(self.gate.edit_due())
        self.gate.sync_public(dict(t,phase="rejected",decision_channel="slack",rejected_at=g.stamp()))
        with patch.object(sg,"post",return_value=b"ok") as api:
            self.assertTrue(self.gate.edit_due())
            self.assertFalse(self.gate.receive(p))
            self.assertFalse(self.gate.edit_due())
            body=api.call_args.args[2]
            self.assertTrue(body["replace_original"])
            self.assertIn("거절 완료",body["text"])
            self.assertIn("Slack 관리자",body["text"])
            self.assertNotIn("actions",json.dumps(body))
            self.assertFalse(self.gate.responses)

    def test_old_webhook_card_click_cannot_reopen(self):
        t=self.public_trial()
        self.gate.sync_public(t)
        final=dict(t,phase="approved",decision_channel="web",approved_at=g.stamp())
        self.gate.sync_public(final)
        p=self.payload(False)
        p["actions"][0]["action_id"]="public_s1_deny"
        p["response_url"]="https://hooks.slack.com/actions/TTEST/BTEST/dummy"
        with patch.object(sg,"post",return_value=b"ok") as api, patch.object(sg.threading,"Thread") as worker:
            self.assertFalse(self.gate.receive(p))
            self.assertTrue(self.gate.edit_due())
            self.assertIn("웹 평가자",api.call_args.args[2]["text"])
            self.assertEqual(self.gate.by_id(self.key)["decision"],"approved")
            worker.assert_not_called()

    def test_local_card_retry_keeps_decision(self):
        self.rpc("offer",self.key,expires=self.exp)
        p=self.payload()
        p["response_url"]="https://hooks.slack.com/actions/TTEST/BTEST/dummy"
        self.assertFalse(self.gate.receive(dict(p,user={"id":"stranger"})))
        self.assertFalse(self.gate.responses)
        self.assertTrue(self.gate.receive(p))
        with patch.object(sg,"post",side_effect=[OSError(),b"ok"]) as api:
            self.assertTrue(self.gate.edit_due())
            self.assertEqual(self.rpc("take",self.key),"approved")
            with patch.object(time,"time",return_value=time.time()+5):
                self.assertTrue(self.gate.edit_due())
            self.assertIn("승인 완료",api.call_args.args[2]["text"])
            self.assertEqual(self.rpc("take",self.key),"consumed")
            self.assertEqual(self.gate.by_id(self.key)["edit_state"],"updated")

    def test_interactive_json_success_and_error(self):
        with patch.object(sg,"post",side_effect=[b'{"ok":true}',b'{"ok":false}']):
            self.assertTrue(sg.replace_clicked("/actions/test",{}))
            self.assertFalse(sg.replace_clicked("/actions/test",{}))

    def test_bot_unavailable_uses_webhook_and_reports_scope(self):
        self.gate.bot={"token":"dummy"}
        self.gate.send=MagicMock(return_value=True)
        self.rpc("offer",self.key,expires=self.exp)
        with patch.object(sg,"post",return_value=b'{"ok":false,"error":"channel_not_found"}'):
            self.assertTrue(self.gate.send_due())
        self.gate.send.assert_called_once()
        self.assertEqual(self.gate.rpc({"op":"status"})["bot_error"],"channel_not_found")
        self.assertEqual(self.gate.by_id(self.key)["delivery"],"sent")

    def test_response_url_restricted(self):
        for value in [None,"http://hooks.slack.com/actions/TTEST/BTEST/dummy",
                      "https://hooks.slack.com.example.org/actions/TTEST/BTEST/dummy",
                      "https://hooks.slack.com/services/TTEST/BTEST/dummy"]:
            self.assertIsNone(sg.response_path(value))

    def test_public_web_wins(self):
        trial=self.public_trial()
        self.gate.sync_public(trial)
        self.gate.sync_public(trial)
        self.gate.send=MagicMock(return_value=True)
        self.assertTrue(self.gate.send_due())
        self.assertIn("장애 감지",self.gate.send.call_args.args[0]["text"])
        self.assertTrue(self.gate.send_due())
        self.assertFalse(self.gate.send_due())
        self.assertIn("공개 S1",self.gate.send.call_args.args[0]["text"])
        self.assertFalse(self.gate.receive(self.payload()))
        p=self.payload()
        p["actions"][0]["action_id"]="public_s1_allow"
        self.gate.sync_public(dict(trial,phase="approved",decision_channel="web",approved_at=g.stamp()))
        self.assertFalse(self.gate.receive(p))
        self.assertEqual(self.rpc("take",self.key),"unavailable")
        self.assertEqual(self.rpc("trial_take",self.key),"unavailable")

    def test_public_slack_does_not_release_locally(self):
        trial=self.public_trial()
        self.gate.sync_public(trial)
        p=self.payload()
        p["actions"][0]["action_id"]="public_s1_allow"
        self.assertFalse(self.gate.receive(dict(p,user=dict(id="stranger"))))
        with patch.object(sg.threading,"Thread") as worker:
            self.assertTrue(self.gate.receive(p))
            self.assertFalse(self.gate.receive(p))
            worker.return_value.start.assert_called_once()
            with patch.object(sg,"public_vote") as send:
                self.gate.public_submit(*worker.call_args.kwargs["args"])
                send.assert_called_once_with(b"test-only",trial["id"],self.key,"approved")
        self.assertEqual(self.gate.by_id(self.key)["state"],"submitting")
        self.gate.sync_public(dict(trial,phase="approved",decision_channel="slack",approved_at=g.stamp()))
        final=dict(trial,phase="complete",decision_channel="slack",approved_at=g.stamp(),result=dict(list=200,detail=200,starts=1))
        self.gate.sync_public(final)
        self.gate.sync_public(final)
        self.assertEqual([a["kind"] for a in self.gate.rpc({"op":"status"})["public_alerts"]],
                         ["unconfirmed","approved","detected"])
        self.assertFalse(self.gate.receive(p))
        self.assertEqual(self.rpc("take",self.key),"unavailable")

    def test_public_expired_or_already_decided(self):
        trial=self.public_trial()
        self.gate.sync_public(dict(trial,approve_until=0))
        self.assertIsNone(self.gate.by_id(self.key))
        self.gate.sync_public(dict(trial,phase="approved",decision_channel="web",approved_at=g.stamp()))
        self.gate.send=MagicMock(return_value=True)
        self.assertTrue(self.gate.send_due())
        self.assertTrue(self.gate.send_due())
        self.assertIn("웹 평가자",self.gate.send.call_args.args[0]["text"])
        self.assertFalse(self.gate.send_due())
        self.assertEqual(self.gate.by_id(self.key)["delivery"],"skipped")

    def test_public_stages_after_poll_gap_and_restart(self):
        for channel,label in [("web","웹 평가자"),("slack","Slack 관리자")]:
            self.key=("b" if channel=="web" else "c")*32
            t=self.public_trial()
            self.gate.sync_public(t)
            sent=[]
            self.gate.send=lambda body: sent.append(body["text"]) or True
            while self.gate.send_due():
                pass
            dt=sg.observed(t["evidence"]["at"])
            final=dict(t,phase="complete",decision_channel=channel,approved_at=g.stamp(),
                       db_requested_at=g.stamp(),db_started_at=g.stamp(),
                       result=dict(starts=1,duplicate_starts=0,consecutive=3,cleaned=True,
                                   live=200,ready=200,list=200,detail=200,
                                   verified_at=(dt+sg.timedelta(seconds=18.125)).isoformat()))
            self.gate.sync_public(final)
            self.gate=self.build()
            self.gate.send=lambda body: sent.append(body["text"]) or True
            self.gate.sync_public(final)
            self.gate.sync_public(t)
            while self.gate.send_due():
                pass
            self.assertEqual(len(sent),6)
            for text,title in zip(sent,["장애 감지","격리 DB 복구 승인","복구 승인 확인","DB 시작 요청","시작 명령 성공","서비스 회복 확인"]):
                self.assertIn(title,text)
            self.assertTrue(all(label in text for text in sent[2:]))
            self.assertIn("18.125초",sent[-1])
            self.assertNotIn("WAL",sent[-1])

    def test_public_retry_and_reject(self):
        t=self.public_trial()
        self.gate.sync_public(t)
        self.gate.send=MagicMock(side_effect=[False,True,True,True])
        with patch.object(time,"time",return_value=time.time()+1):
            self.gate.send_due()
        with patch.object(time,"time",return_value=time.time()+5):
            self.gate.send_due()
            self.gate.send_due()
        self.gate.sync_public(dict(t,phase="rejected",decision_channel="slack",rejected_at=g.stamp()))
        self.gate.send_due()
        self.assertFalse(self.gate.send_due())
        self.assertIn("거절",self.gate.send.call_args.args[0]["text"])
        alerts=self.gate.rpc({"op":"status"})["public_alerts"]
        self.assertEqual([a["kind"] for a in alerts],["rejected","detected"])
        self.assertEqual(alerts[-1]["attempts"],2)
        self.assertTrue(all(a["delivery"]=="sent" for a in alerts))

    def test_public_old_or_incomplete_observations(self):
        t=self.public_trial()
        self.gate.sync_public(dict(t,phase="complete",approve_until=0,decision_channel="web"))
        self.assertFalse(self.gate.send_due())
        t["evidence"]["routes"]["list"][-1]=200
        self.gate.sync_public(t)
        self.assertFalse(self.gate.send_due())

    def test_public_conflict_uses_web_result(self):
        trial=self.public_trial()
        self.gate.sync_public(trial)
        with patch.object(sg,"public_vote",side_effect=RuntimeError), patch.object(sg,"public_trial",
                return_value=dict(trial,phase="approved",decision_channel="web",approved_at=g.stamp())):
            self.gate.public_submit(self.gate.by_id(self.key),"rejected")
        self.assertEqual(self.gate.by_id(self.key)["actor"],"web")
        self.assertEqual(self.gate.by_id(self.key)["decision"],"approved")

    def test_permissions_and_nonce(self):
        self.assertEqual(self.rpc("offer",self.key,expires=self.exp),"pending")
        for field in ["user","channel","team","api_app_id"]:
            p=self.payload()
            p[field]="wrong" if field=="api_app_id" else {"id":"wrong"}
            self.assertFalse(self.gate.receive(p))
        p=self.payload()
        p["actions"][0]["value"]=self.key+":"+"b"*32
        self.assertFalse(self.gate.receive(p))
        self.assertEqual(self.rpc("take",self.key),"delivering")
        self.gate.send_due()
        self.assertEqual(self.rpc("take",self.key),"pending")

    def test_restart_approve_once(self):
        self.rpc("offer",self.key,expires=self.exp)
        msg=self.payload()
        self.gate=self.build()
        self.assertTrue(self.gate.receive(msg))
        self.assertFalse(self.gate.receive(msg))
        self.assertFalse(self.gate.receive(self.payload(False)))
        self.assertEqual(self.rpc("take",self.key),"approved")
        self.assertEqual(self.rpc("take",self.key),"consumed")

    def test_reject(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        self.assertTrue(self.gate.receive(self.payload(False)))
        bridge.poll(g,self.guard)
        self.assertEqual(self.rpc("take",self.key),"rejected")
        self.assertFalse(self.gate.receive(self.payload()))
        g.docker.assert_not_called()

    def test_expired_and_closed(self):
        self.rpc("offer",self.key,expires=self.exp)
        with patch.object(time,"time",return_value=self.exp+1):
            self.assertFalse(self.gate.receive(self.payload()))
            self.assertEqual(self.rpc("take",self.key),"expired")
        self.assertFalse(self.gate.receive(self.payload()))

    def test_test_never_authorizes(self):
        self.gate.offer(self.key,True,self.exp)
        self.assertTrue(self.gate.receive(self.payload()))
        self.assertEqual(self.rpc("take",self.key),"unavailable")
        self.assertTrue(self.gate.by_id(self.key)["demo"])
        g.docker.assert_not_called()

    def test_offline_and_unsafe(self):
        self.gate.online.clear()
        self.assertFalse(bridge.offer(g,self.guard,self.s))
        self.gate.online.set()
        for args in [dict(code=0),dict(oom=True),dict(error=True),dict(api=False)]:
            self.assertFalse(bridge.offer(g,self.guard,dict(self.s,**args)))
        g.exit_risk.return_value=True
        self.assertFalse(bridge.offer(g,self.guard,self.s))
        self.assertIsNone(self.gate.by_id(self.key))

    def test_intervening_http_recovery(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        self.rows[-1]["ready"]["status"]=200
        bridge.poll(g,self.guard)
        self.assertFalse(self.gate.receive(self.payload()))
        g.docker.assert_not_called()

    def test_db_recovered(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        self.gate.receive(self.payload())
        g.inspect.return_value=dict(self.s,state="running")
        bridge.poll(g,self.guard)
        g.docker.assert_not_called()

    def test_approve_and_claim_once(self):
        with patch.dict("sys.modules",{"fcntl":MagicMock()}):
            self.assertTrue(g.claim(self.conn,"old",dict(self.s,finished="old"),time.time()))
            self.assertTrue(bridge.offer(g,self.guard,self.s))
            bridge.poll(g,self.guard)
            g.docker.assert_not_called()
            self.assertTrue(self.gate.receive(self.payload()))
            bridge.poll(g,self.guard)
            g.docker.assert_called_once_with("start",self.s["id"])
            self.assertFalse(g.claim(self.conn,self.key,self.s,time.time(),approved=True))
            self.assertFalse(bridge.offer(g,self.guard,self.s))

    def test_risk_after_approval(self):
        with patch.dict("sys.modules",{"fcntl":MagicMock()}):
            self.assertTrue(bridge.offer(g,self.guard,self.s))
            self.gate.receive(self.payload())
            g.exit_risk.return_value=True
            bridge.poll(g,self.guard)
            self.assertGreaterEqual(g.exit_risk.call_count,2)
            g.docker.assert_not_called()

    def test_rotation_and_restart(self):
        cfg=dict(refresh="old",client_id="client",client_secret="fixture")
        with patch.object(sg.http.client,"HTTPSConnection") as http:
            resp=http.return_value.getresponse.return_value
            resp.read.return_value=json.dumps(dict(ok=True,token_type="app_level",access_token="xoxe.xapp-fixture",
                                                  refresh_token="xoxe-fixture",expires_in=43200)).encode()
            original=cfg.copy()
            sg.refresh(cfg,self.p)
            sg.refresh(original,self.p)
            self.assertEqual(original["refresh"],"xoxe-fixture")
            self.assertEqual(http.call_count,1)
            resp.read.return_value=b'{"ok":false}'
            with self.assertRaises(ValueError):
                sg.refresh(original,self.p,force=True)
            self.assertEqual(original["refresh"],"xoxe-fixture")

    def test_isolated_click_cannot_authorize_production_or_test(self):
        self.assertEqual(self.rpc("trial_offer",self.key,expires=self.exp),"pending")
        self.gate.send=MagicMock(return_value=True)
        self.gate.send_due()
        body=self.gate.send.call_args.args[0]
        self.assertIn("격리 DB 복구 승인",body["text"])
        self.assertNotIn("DB 변경 없음",body["text"])
        self.assertTrue(self.gate.receive(self.payload()))
        self.assertEqual(self.rpc("take",self.key),"unavailable")
        self.assertEqual(self.rpc("trial_take",self.key),"approved")
        self.assertEqual(self.rpc("trial_take",self.key),"consumed")

    def test_prod_cannot_authorize_drill(self):
        self.rpc("offer",self.key,expires=self.exp)
        self.assertTrue(self.gate.receive(self.payload()))
        self.assertEqual(self.rpc("trial_take",self.key),"unavailable")
        self.assertEqual(self.rpc("take",self.key),"approved")

    def test_drill_full_guard(self):
        name="notice-approve-"+"c"*12
        base=Path("/run")/name
        self.s.update(code=0)
        self.guard.issue=None
        self.guard.history=self.rows[:2]
        self.guard.bad=2
        with patch.multiple(g,PROJECT=name,STATE=base,PORT=30403,ARM=base/"armed.json",
                            LOCK=str(base/"start.lock")),patch.object(g,"marker",return_value=name), \
                patch.dict("sys.modules",{"fcntl":MagicMock()}),patch("builtins.open",MagicMock()):
            self.assertTrue(bridge.isolated(g))
            self.assertEqual(g.dispatch(self.conn,self.key,self.s,self.rows,self.guard.good,name),"trial_requires_approval")
            self.guard.tick()
            self.key=self.guard.issue["key"]
            self.assertIn("gate",self.guard.issue)
            self.assertEqual(self.gate.by_id(self.key)["demo"],2)
            g.docker.assert_not_called()
            self.assertTrue(self.gate.receive(self.payload()))
            self.guard.tick()
            g.docker.assert_called_once_with("start",self.s["id"])
            self.guard.tick()
            self.assertEqual(g.docker.call_count,1)
            self.assertEqual([r[0] for r in self.conn.execute("SELECT kind FROM events")],
                             ["incident","slack_requested","slack_approved","dispatch","started"])

    def test_wrong_project_no_trial_approval(self):
        ticket=dict(deadline=self.exp,identity=bridge.fingerprint(self.s),trial=True)
        self.assertEqual(g.permit(self.s,self.rows,self.guard.good,time.time(),maintenance=False,recent_start=False,
                                  drill=True,approval=ticket),"state_changed")
        self.guard.issue["run"]="notice-approve-"+"c"*12
        self.assertFalse(bridge.offer(g,self.guard,self.s))
        g.docker.assert_not_called()

    def test_delivery_retry_restart_and_one_claim(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        start=time.time()
        send=MagicMock(side_effect=[TimeoutError(),False,True])
        self.gate.send=send
        self.gate.send_due()
        self.assertEqual(self.gate.by_id(self.key)["delivery"],"retrying")
        self.assertEqual(self.gate.rpc({"op":"status"})["recent"][0]["state"],"delivering")
        self.assertFalse(self.gate.send_due())
        bridge.poll(g,self.guard)
        self.assertIn("gate",self.guard.issue)
        original=self.gate.by_id(self.key)
        self.gate=self.build()
        self.gate.resume_unfinished()
        self.gate.send=send
        for delay in (2,5):
            row=self.gate.by_id(self.key)
            self.assertGreaterEqual(row["retry_at"],start+delay)
            start=row["retry_at"]
            with patch.object(time,"time",return_value=start):
                self.assertTrue(self.gate.send_due())
        self.assertEqual(send.call_count,3)
        self.assertEqual(send.call_args_list,[send.call_args]*3)
        self.assertEqual(self.gate.by_id(self.key)["expires"],original["expires"])
        self.assertEqual(self.rpc("take",self.key),"pending")
        self.assertTrue(self.gate.receive(self.payload()))
        self.assertFalse(self.gate.receive(self.payload()))
        self.assertEqual(self.rpc("take",self.key),"approved")
        self.assertEqual(self.rpc("take",self.key),"consumed")
        self.assertFalse(self.gate.send_due())

    def test_delivery_failure_escalates(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        self.gate.send=MagicMock(return_value=False)
        for i in range(3):
            with patch.object(time,"time",return_value=time.time()+i*10):
                self.assertTrue(self.gate.send_due())
        self.assertFalse(self.gate.send_due())
        self.assertEqual(self.gate.send.call_count,3)
        self.assertEqual(self.rpc("take",self.key),"delivery_failed")
        self.assertFalse(self.gate.receive(self.payload()))
        bridge.poll(g,self.guard)
        self.assertNotIn("gate",self.guard.issue)
        event=json.loads(self.conn.execute("SELECT payload FROM events ORDER BY seq DESC LIMIT 1").fetchone()[0])
        self.assertEqual((event["kind"],event["reason"]),("review","delivery_failed"))
        self.assertIn("카드",g.slack_payload(event)["text"])
        g.docker.assert_not_called()

    def test_delivery_expired_before_retry(self):
        self.rpc("trial_offer",self.key,expires=self.exp)
        self.gate.send=MagicMock(return_value=False)
        self.gate.send_due()
        with patch.object(time,"time",return_value=self.exp+1):
            self.assertFalse(self.gate.send_due())
            self.assertEqual(self.rpc("trial_take",self.key),"expired")
        self.assertEqual(self.gate.send.call_count,1)
        self.assertFalse(self.gate.receive(self.payload()))

    def test_delivery_cancel_during_retry(self):
        self.assertTrue(bridge.offer(g,self.guard,self.s))
        self.gate.send=MagicMock(return_value=False)
        self.gate.send_due()
        self.rows[-1]["list"]["status"]=200
        bridge.poll(g,self.guard)
        with patch.object(time,"time",return_value=time.time()+10):
            self.assertFalse(self.gate.send_due())
        self.assertEqual(self.rpc("take",self.key),"closed")
        self.assertFalse(self.gate.receive(self.payload()))
        g.docker.assert_not_called()

    def test_delivery_decision_during_send(self):
        self.rpc("offer",self.key,expires=self.exp)
        def click_before_timeout(body):
            self.assertTrue(self.gate.receive(self.payload()))
            raise TimeoutError()
        self.gate.send=click_before_timeout
        self.gate.send_due()
        self.assertEqual(self.rpc("take",self.key),"approved")
        self.assertFalse(self.gate.send_due())
        self.assertEqual(self.rpc("take",self.key),"consumed")

    def test_delivery_rate_limited(self):
        self.rpc("offer",self.key,expires=self.exp)
        self.gate.send=MagicMock(side_effect=sg.HttpFailure(429,"15"))
        start=time.time()
        self.gate.send_due()
        self.assertGreaterEqual(self.gate.by_id(self.key)["retry_at"],start+15)
        self.gate.send.side_effect=sg.HttpFailure(429,"120")
        with patch.object(time,"time",return_value=start+20):
            self.gate.send_due()
        self.assertEqual(self.rpc("take",self.key),"delivery_failed")

    def test_delivery_permanent_error(self):
        self.rpc("trial_offer",self.key,expires=self.exp)
        self.gate.send=MagicMock(side_effect=sg.HttpFailure(403,None))
        self.gate.send_due()
        self.assertEqual(self.rpc("trial_take",self.key),"delivery_failed")
        self.assertFalse(self.gate.send_due())
        self.assertEqual(self.gate.send.call_count,1)

    def test_delivery_upgrade_preserves_old_history(self):
        import sqlite3
        old=self.p/"old"
        old.mkdir()
        db=sqlite3.connect(old/"gate.db")
        db.execute("""CREATE TABLE gates(k TEXT PRIMARY KEY, nonce TEXT, demo INTEGER,
            expires REAL, state TEXT, decision TEXT, decided_at REAL, actor TEXT, delivery TEXT)""")
        db.execute("INSERT INTO gates VALUES(?,?,?,?,?,?,?,?,?)",
                   (self.key,"n",0,self.exp,"consumed","approved",time.time(),"owner","sent"))
        db.commit()
        db.close()
        gate=sg.Gate(old,self.cfg,lambda body:True)
        self.addCleanup(gate.db.close)
        self.addCleanup(gate.cp.close)
        gate.online.set()
        gate.resume_unfinished()
        self.assertEqual(gate.rpc({"op":"take","key":self.key})["state"],"consumed")
        self.assertEqual(gate.by_id(self.key)["decision"],"approved")
        self.assertFalse(gate.send_due())
        self.assertEqual(gate.offer("b"*32,False,self.exp),"pending")
        self.assertTrue(gate.send_due())
        self.assertEqual(gate.by_id("b"*32)["attempts"],1)

    def test_delivery_crash_on_final_send_does_not_repeat(self):
        self.rpc("offer",self.key,expires=self.exp)
        self.gate.db.execute("UPDATE gates SET delivery='sending',attempts=3")
        self.gate=self.build()
        self.gate.resume_unfinished()
        self.assertFalse(self.gate.send_due())
        self.assertEqual(self.rpc("take",self.key),"delivery_failed")
        g.docker.assert_not_called()

    def test_delivery_http_status(self):
        with patch.object(sg.http.client,"HTTPSConnection") as http:
            resp=http.return_value.getresponse.return_value
            resp.status=429
            resp.getheader.return_value="12"
            with self.assertRaises(sg.HttpFailure) as err:
                sg.post("example.invalid","/",{})
            self.assertTrue(err.exception.retryable)
            self.assertEqual(err.exception.delay,12)
            self.assertTrue(sg.HttpFailure(503,None).retryable)
            self.assertFalse(sg.HttpFailure(404,None).retryable)
