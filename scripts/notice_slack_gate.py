"""Unprivileged Socket Mode receiver. No Docker access and no public listener."""
from datetime import datetime, timezone, timedelta
import http.client
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socket
import sqlite3
import struct
import threading
import time
from typing import TypedDict
from urllib.parse import urlsplit

from langgraph.graph import START, END, StateGraph
from langgraph.types import interrupt, Command
from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import tracing_context

ROOT = Path("/var/lib/notice-slack")
SOCK = Path("/run/notice-slack/gate.sock")
ID = re.compile("[0-9a-f]{32}")
ACTIONS = {"guardian_allow":"approved", "guardian_deny":"rejected"}


class State(TypedDict, total=False):
    key: str
    decision: str


def checkpoint(db, saver, key):
    def wait(state):
        interrupt({"incident":state["key"],"action":"start_postgresql"})
        row=db.execute("SELECT decision,expires FROM gates WHERE k=?",(state["key"],)).fetchone()
        # Resume data is never an authorization.
        return {"decision":row["decision"] if row and row["expires"]>time.time() else "expired"}

    def release(state):
        db.execute("""UPDATE gates SET state='released' WHERE k=? AND state='decided'
                   AND decision='approved' AND expires>?""",(state["key"],time.time()))
        return {"key":state["key"]}

    graph=StateGraph(State)
    graph.add_node("approval",wait)
    graph.add_node("release",release)
    graph.add_edge(START,"approval")
    graph.add_conditional_edges("approval",lambda s: "release" if s["decision"]=="approved" else END)
    graph.add_edge("release",END)
    return graph.compile(checkpointer=saver), {"configurable":{"thread_id":key}}


def card(key,nonce,expires,demo):
    title="승인 버튼 확인 · DB 변경 없음" if demo else "반복 장애 · PostgreSQL 시작 승인 요청"
    note=("본인 확인과 LangGraph 재개만 시험합니다. 어떤 선택도 실제 DB를 조작하지 않습니다."
          if demo else "앱 200 · 준비 상태 503 · 공지 목록 503 (연속 3회)\nDB 종료 확인 · 최근 1시간 내 시작 이력 있음\n승인해도 같은 DB의 안전 조건을 다시 확인합니다.")
    if demo==2:
        title="격리 DB 복구 승인 · 실제 통제 시험"
        note=("앱 200 · 준비 상태 503 · 공지 목록 503 (연속 3회)\n"
              "시험 PostgreSQL이 종료됐습니다. 승인 시 시험 DB만 시작합니다.\n"
              "운영 DB에는 영향이 없습니다. 미복구 시 별도 보조 타이머가 작동합니다.")
    deadline=datetime.fromtimestamp(expires,timezone(timedelta(hours=9))).strftime("%H:%M:%S KST")
    tail=f"사건 {key[:8]} · {deadline}까지 한 번만 선택"
    def plain(t):
        return {"type":"plain_text","text":t}
    def button(yes):
        label=(("시험 승인" if demo else "복구 승인") if yes else "거절")
        question=("연결 시험 결과를 기록합니다." if demo else
                  ("현재 상태를 다시 확인한 뒤 이 사건의 DB 시작을 한 번 허용합니다." if yes else "DB를 시작하지 않습니다."))
        if demo==2:
            label="격리 DB 복구 승인" if yes else "거절"
            question=("이 사건의 실제 시험 DB만 한 번 시작합니다." if yes else "승인 시작은 거절합니다. 시험 보조 타이머는 유지됩니다.")
        return dict(type="button",style="primary" if yes else "danger",text=plain(label),
                    action_id="guardian_allow" if yes else "guardian_deny",value=key+":"+nonce,
                    confirm=dict(title=plain(label+" · "+key[:8]),text=plain(question),
                                 confirm=plain(label),deny=plain("취소")))
    return {"text":title+"\n"+note+"\n"+tail,"blocks":[
        {"type":"header","text":plain("🟡 "+title)},{"type":"section","text":plain(note)},
        {"type":"context","elements":[plain(tail)]},
        {"type":"actions","elements":[button(True),button(False)]}]}


RETRY_DELAYS = (2, 5)


class HttpFailure(RuntimeError):
    def __init__(self, status, retry_after):
        super().__init__("HTTP failure")
        self.retryable = status in (408, 429) or 500 <= status < 600
        value = str(retry_after or "").strip()
        self.delay = (int(value) if len(value) <= 9 else 86400) if value.isascii() and value.isdigit() else 0


def post(host,path,body,headers=None):
    client=http.client.HTTPSConnection(host,timeout=5)
    try:
        client.request("POST",path,json.dumps(body).encode(),{"Content-Type":"application/json",**(headers or {})})
        r=client.getresponse()
        if r.status!=200:
            raise HttpFailure(r.status,r.getheader("Retry-After"))
        return r.read(65536)
    finally:
        client.close()


# Public S1 is an outbound-only client. It never creates a local release.
PUBLIC_HOST = "dku-festival-review-2026.vercel.app"
PUBLIC_PATH = "/api/s1-control?scenario=approval"


def public_trial():
    conn = http.client.HTTPSConnection(PUBLIC_HOST, timeout=5)
    try:
        conn.request("GET", PUBLIC_PATH, headers={"Cache-Control": "no-store"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise RuntimeError("public unavailable")
        return json.loads(reply.read(65536))["trial"]
    finally:
        conn.close()


def public_vote(secret, run, key, decision):
    import hmac
    payload = dict(op="slack-decision", id=run, proposal_id=key, decision=decision)
    mac = hmac.digest(secret, f"{run}:{key}:{decision}".encode(), "sha256").hex()
    post(PUBLIC_HOST, PUBLIC_PATH, payload, {"Authorization":"Bearer "+mac})


def observed(value):
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo:
                return dt.astimezone(timezone(timedelta(hours=9)))
        except (ValueError, OverflowError):
            pass


def public_messages(trial):
    """Derive stages from durable observations, including transitions between polls."""
    e = trial["evidence"]
    routes = e["routes"]
    source = {"web": "웹 평가자", "slack": "Slack 관리자"}.get(trial.get("decision_channel"))
    phase = trial["phase"]
    detected = observed(e.get("at"))
    approved = observed(trial.get("approved_at"))
    requested = observed(trial.get("db_requested_at"))
    started = observed(trial.get("db_started_at"))
    tail = f'회차 {trial["id"][:8]} · 제안 {e["proposal_id"][:8]}'

    def msg(kind, title, text, stamp, channel=False):
        icon, title = title.split(" ", 1)
        label = f"{icon} 공개 S1 · {title}"
        when = stamp.strftime("%m.%d %H:%M:%S.%f")[:-3]+" KST" if stamp else "시각 미확인"
        context = f"{when} · {tail}"
        if channel and source:
            context += " · 승인 경로 " + source
        def plain(value):
            return dict(type="plain_text", text=value)
        return kind, dict(text="\n".join((label, text, context)), blocks=[
            dict(type="header", text=plain(label)), dict(type="section", text=plain(text)),
            dict(type="context", elements=[plain(context)])])

    yield msg("detected", "🔴 장애 감지",
              f'앱 {routes["live"][-1]}  |  준비 상태 {routes["ready"][-1]} × {len(routes["ready"])}'
              f'  |  목록 {routes["list"][-1]} × {len(routes["list"])}\n'
              f'격리 PostgreSQL {e["db"]} · 요청 로그 대조 {len(e.get("matched", []))}/3건', detected)
    if phase == "rejected":
        yield msg("rejected", "🟠 복구 거절", "Slack 관리자 거절 · 승인 경로를 종료합니다. 보조 타이머는 유지됩니다.",
                  observed(trial.get("rejected_at")))
        return
    if approved and source:
        yield msg("approved", "🔵 복구 승인 확인", f"{source} 승인 · 추가 승인과 거절은 차단됩니다.", approved)
        if requested and (not started or requested <= started):
            yield msg("requested", "🟠 DB 시작 요청", "격리 DB의 상태를 재확인하고 시작 절차를 호출했습니다.", requested, True)
        if started:
            yield msg("started", "🔵 시작 명령 성공", "격리 DB 시작 명령이 성공했습니다. 조회 회복 판정은 별도입니다.", started, True)
        result = trial.get("result") or {}
        verified = observed(result.get("verified_at"))
        if (phase == "complete" and verified and started and verified >= started
                and result.get("starts") == 1 and all(result.get(k) == 200 for k in ("live","ready","list","detail"))):
            lines = [f'앱 {result["live"]}  |  준비 상태 {result["ready"]}  |  목록 {result["list"]}']
            if result.get("consecutive") == 3:
                lines.append(f'{result["consecutive"]}회 연속 정상 · 기존 공지 상세 일치 (HTTP {result["detail"]}) · DB healthy')
            else:
                lines.append(f'기존 공지 상세 HTTP {result["detail"]}')
            lines.append(f'DB 시작 {result["starts"]}회' + (" · 중복 재개 추가 시작 0회" if result.get("duplicate_starts") == 0 else ""))
            if detected and detected <= verified:
                lines.append(f"감지 → 회복 확인 {(verified-detected).total_seconds():.3f}초")
            if result.get("cleaned") is not True:
                lines.append("시험 자원 정리 미확인")
            yield msg("verified", "🟢 서비스 회복 확인", "\n".join(lines), verified, True)
            return
    if phase in ("expired","failed","complete"):
        reason = "시험 시간 만료" if phase == "expired" else "승인 경로의 회복 근거가 불충분합니다."
        yield msg("unconfirmed", "🟠 회복 미확인", reason+" 격리 시험 결과를 확인하세요.", None, bool(approved))


def public_card(row):
    payload = card(row["k"], row["nonce"], row["expires"], 2)
    heading = "🟡 공개 S1 · 격리 DB 복구 승인"
    text = ("앱 200 · 준비 상태와 목록 각 503 × 3 · PostgreSQL 종료 확인\n"
            "웹과 Slack 중 먼저 접수된 결정만 유효합니다. 기본 서비스 DB에는 영향이 없습니다.")
    deadline = datetime.fromtimestamp(row["expires"],timezone(timedelta(hours=9))).strftime("%H:%M:%S")
    tail = f'회차 {row["public_run"][:8]} · 제안 {row["k"][:8]} · {deadline} KST까지'
    payload["text"] = "\n".join((heading, text, tail))
    payload["blocks"][0]["text"]["text"] = heading
    payload["blocks"][1]["text"]["text"] = text
    payload["blocks"][2]["elements"][0]["text"] = tail
    for button in payload["blocks"][3]["elements"]:
        button["action_id"] = button["action_id"].replace("guardian_", "public_s1_")
    return payload


def decision_card(row):
    """Render only committed decisions. Approval is not proof of recovery."""
    public = row["demo"] == 3
    channel = {"web":"웹 평가자", "slack":"Slack 관리자"}.get(row["actor"]) if public else "Slack 관리자"
    decision = row["decision"]
    if not channel or decision not in ("approved","rejected") or not row["decided_at"]:
        return None
    label = {0:"반복 장애",1:"버튼 시험",2:"격리 DB 통제 시험",3:"공개 S1"}[row["demo"]]
    approved = decision == "approved"
    title = f"✅ {label} · 승인 완료" if approved else f"⛔ {label} · 거절 완료"
    at = datetime.fromtimestamp(row["decided_at"], timezone(timedelta(hours=9)))
    detail = f'처리 경로 · {channel}\n처리 시각 · {at.strftime("%Y.%m.%d %H:%M:%S.%f")[:-3]} KST'
    ref = f'회차 {row["public_run"][:8]} · 제안 {row["k"][:8]}' if public else f'사건 {row["k"][:8]}'
    footer = ref + (" · DB 변경 없음" if row["demo"]==1 else " · 결정 확정 · 추가 선택 불가")
    def plain(t):
        return dict(type="plain_text",text=t)
    return dict(text="\n".join([title,detail,footer]),blocks=[
        dict(type="header",text=plain(title)),dict(type="section",text=plain(detail)),
        dict(type="context",elements=[plain(footer)])])


def response_path(value):
    # Only a Slack interaction response, never the incoming webhook or an arbitrary host.
    if isinstance(value,str) and re.fullmatch(r"https://hooks\.slack\.com/actions/[A-Za-z0-9_./-]{10,512}",value):
        path=urlsplit(value).path
        if ".." not in path:
            return path


def replace_clicked(path, body):
    # post() only returns on HTTP 200. Interactive replies can return JSON.
    raw=post("hooks.slack.com",path,dict(body,replace_original=True)).strip()
    if raw in (b"ok",b""):
        return True
    reply=json.loads(raw)
    return isinstance(reply,dict) and reply.get("ok") is True


class BotError(ValueError):
    pass


def bot_chat(bot, channel, message, ts=None):
    refresh(bot,ROOT,bot_mode=True)
    body = dict(message,channel=channel)
    if ts:
        body["ts"]=ts
    method = "chat.update" if ts else "chat.postMessage"
    reply=json.loads(post("slack.com","/api/"+method,body,{"Authorization":"Bearer "+bot["token"]}))
    if not reply.get("ok"):
        reason=reply.get("error")
        raise BotError(reason if reason in ("channel_not_found","missing_scope","not_in_channel",
                         "invalid_auth","token_expired","invalid_blocks","cant_update_message") else "bot_api_error")
    stamp=reply.get("ts","")
    if reply.get("channel")!=channel or not re.fullmatch(r"[0-9]{9,13}\.[0-9]{1,9}",stamp) or (ts and stamp!=ts):
        raise ValueError("message identity")
    return stamp


class Gate:
    def __init__(self,folder,config,send):
        self.cfg,self.send=config,send
        self.online=threading.Event()
        self.lock=threading.RLock()
        self.db=sqlite3.connect(folder/"gate.db",check_same_thread=False,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS gates(
            k TEXT PRIMARY KEY, nonce TEXT, demo INTEGER, expires REAL, state TEXT,
            decision TEXT, decided_at REAL, actor TEXT, delivery TEXT)""")
        # Keep pending cards and their fixed deadline across receiver restarts.
        cols={row["name"] for row in self.db.execute("PRAGMA table_info(gates)")}
        if "attempts" not in cols:
            self.db.execute("ALTER TABLE gates ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        if "retry_at" not in cols:
            self.db.execute("ALTER TABLE gates ADD COLUMN retry_at REAL NOT NULL DEFAULT 0")
        if "public_run" not in cols:
            self.db.execute("ALTER TABLE gates ADD COLUMN public_run TEXT")
        self.db.execute("""CREATE TABLE IF NOT EXISTS public_alerts(
            k TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
            delivery TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
            retry_at REAL NOT NULL DEFAULT 0, PRIMARY KEY(k,kind))""")
        for name,form in (("message_ts","TEXT"),("edit_state","TEXT DEFAULT 'waiting'"),
                          ("edit_attempts","INTEGER DEFAULT 0"),("edit_due_at","REAL DEFAULT 0")):
            if name not in cols:
                self.db.execute(f"ALTER TABLE gates ADD COLUMN {name} {form}")
        self.responses={}  # Private interaction URLs are memory-only and short-lived.
        self.bot=None
        self.bot_error=None
        self.public_secret=None
        self.public_wake=threading.Event()
        self.public_last_ok=0
        self.cp=sqlite3.connect(folder/"checkpoints.db",check_same_thread=False)
        self.saver=SqliteSaver(self.cp)
        self.outbox=queue.Queue(maxsize=48)
        self.error=None

    def sync_public(self, trial):
        # decision_channel + phase in the CAS-protected control document are authoritative.
        with self.lock:
            self.expire()
            if not trial:
                return False
            run, phase = trial["id"], trial["phase"]
            if not re.fullmatch("[a-f0-9]{16}",run):
                return False
            if phase in ("preparing","observing"):
                return True
            evidence = trial.get("evidence") or {}
            k = evidence.get("proposal_id","")
            if not ID.fullmatch(k):
                return False
            row = self.by_id(k)
            if row and (row["demo"]!=3 or row["public_run"]!=run):
                return False
            when=observed(trial.get("approved_at") or trial.get("rejected_at"))
            decided_at=when.timestamp() if when else None
            if row and decided_at and row["decision"] and row["actor"]==trial.get("decision_channel") and not row["decided_at"]:
                self.db.execute("UPDATE gates SET decided_at=? WHERE k=?",(decided_at,k))
            if row and row["state"] in ("public_complete","public_rejected","public_failed","public_expired"):
                return False
            if evidence.get("db")!="exited" or evidence.get("routes")!=dict(live=[200],ready=[503]*3,list=[503]*3):
                return False
            deadline = trial["approve_until"]/1000
            channel = trial.get("decision_channel")
            if phase=="awaiting":
                if not row and self.online.is_set() and 0 < deadline-time.time() <= 91:
                    self.db.execute("""INSERT INTO gates(k,nonce,demo,expires,state,delivery,public_run)
                        VALUES(?,?,3,?,'pending','queued',?)""",(k,secrets.token_hex(16),deadline,run))
                    row=self.by_id(k)
                if row and row["state"]=="pending":
                    self.queue_public(k,trial)
                return True
            if phase not in ("approved","complete","failed","expired","rejected"):
                return False
            if not row:
                # A fast web decision can precede polling. Never replay old runs on install.
                if channel!="web" or not 0 < deadline-time.time() <= 91:
                    return False
                self.db.execute("""INSERT INTO gates(k,nonce,demo,expires,state,delivery,public_run)
                    VALUES(?,?,3,?,'closed','skipped',?)""",(k,secrets.token_hex(16),deadline,run))
            self.queue_public(k,trial)
            decision = "approved" if trial.get("approved_at") else ("rejected" if phase=="rejected" else None)
            self.db.execute("""UPDATE gates SET state=?,decision=?,actor=?,decided_at=COALESCE(decided_at,?),
                delivery=CASE WHEN delivery IN ('queued','retrying') THEN 'skipped' ELSE delivery END
                WHERE k=? AND demo=3""",("public_"+phase,decision,channel,decided_at,k))
            return phase=="approved"

    def public_sync(self, until):
        while time.time()<until:
            try:
                active = self.sync_public(public_trial())
                self.public_last_ok=time.time()
            except Exception:
                active=False
            self.public_wake.wait(1.5 if active else 9)
            self.public_wake.clear()

    def public_submit(self, row, answer):
        try:
            public_vote(self.public_secret,row["public_run"],row["k"],answer)
        except Exception:
            # An ambiguous result never authorizes a start. Re-read the central winner.
            try:
                trial = public_trial()
                self.sync_public(trial)
                if trial["id"]==row["public_run"] and trial["phase"]=="awaiting":
                    with self.lock:
                        self.db.execute("""UPDATE gates SET state='pending' WHERE k=? AND demo=3
                            AND state='submitting' AND expires>?""",(row["k"],time.time()))
                    self.outbox.put_nowait((None,{"text":f'공개 S1 · 제안 {row["k"][:8]} · 접수 미확인. 웹에서 현재 상태를 확인하세요.'}))
            except Exception:
                pass
        finally:
            self.public_wake.set()

    def by_id(self,k):
        return self.db.execute("SELECT * FROM gates WHERE k=?",(k,)).fetchone()

    def flow(self,k):
        graph,config=checkpoint(self.db,self.saver,k)
        with tracing_context(enabled=False):
            state=graph.get_state(config)
            if not state.values:
                graph.invoke({"key":k},config)
            if self.by_id(k)["state"]=="decided":
                state=graph.get_state(config)
                if state.next:
                    graph.invoke(Command(resume=True) if state.interrupts else None,config)
                self.db.execute("UPDATE gates SET state='rejected' WHERE k=? AND decision='rejected'",(k,))
            return bool(graph.get_state(config).interrupts)

    def resume_unfinished(self):
        with self.lock:
            self.expire()
            self.db.execute("UPDATE gates SET state='pending',delivery='interacted' WHERE demo=3 AND state='submitting'")
            self.db.execute("""UPDATE gates SET state='delivery_failed',delivery='failed'
                 WHERE state='pending' AND (delivery IN ('failed','preparing')
                 OR (delivery='sending' AND attempts>?))""",(len(RETRY_DELAYS),))
            for row in self.db.execute("SELECT k FROM gates WHERE state='decided'").fetchall():
                self.flow(row["k"])

    def expire(self):
        self.db.execute("UPDATE gates SET state='expired' WHERE demo=3 AND state IN ('pending','submitting') AND expires<=?",(time.time(),))
        self.db.execute("UPDATE gates SET state='expired' WHERE state IN ('pending','decided','released') AND demo IN (0,2) AND expires<=?",(time.time(),))
        self.db.execute("UPDATE gates SET state='expired' WHERE state='pending' AND demo=1 AND expires<=?",(time.time(),))

    def offer(self,k,demo,deadline):
        if not self.online.is_set():
            return "offline"
        if not 0 < deadline-time.time() <= (301 if demo==1 else 91):
            return "expired"
        nonce=secrets.token_hex(16)
        if not self.db.execute("INSERT OR IGNORE INTO gates(k,nonce,demo,expires,state,delivery) VALUES(?,?,?,?,'pending','preparing')",
                               (k,nonce,int(demo),deadline)).rowcount:
            return "duplicate"
        if not self.flow(k):
            self.db.execute("UPDATE gates SET state='delivery_failed',delivery='failed' WHERE k=?",(k,))
            return "error"
        self.db.execute("UPDATE gates SET delivery='queued' WHERE k=?",(k,))
        return "pending"

    def receive(self,p):
        with self.lock:
            if not isinstance(p,dict) or p.get("type")!="block_actions":
                return False
            for root,field in [("team","team"),("channel","channel"),("user","owner")]:
                if not isinstance(p.get(root),dict) or p[root].get("id")!=self.cfg[field]:
                    return False
            actions=p.get("actions")
            if p.get("api_app_id")!=self.cfg["app"] or not isinstance(actions,list) or len(actions)!=1:
                return False
            action=actions[0]
            if not isinstance(action,dict) or action.get("type")!="button":
                return False
            action_id=action.get("action_id")
            public=action_id in ("public_s1_allow","public_s1_deny")
            answer=ACTIONS.get(action_id.replace("public_s1_","guardian_") if public else action_id)
            token=action.get("value")
            if not answer or not isinstance(token,str) or not re.fullmatch("[0-9a-f]{32}:[0-9a-f]{32}",token):
                return False
            k,nonce=token.split(":")
            row=self.by_id(k)
            if not row or not secrets.compare_digest(row["nonce"],nonce):
                return False
            now=time.time()
            if (row["demo"]==3) != public:
                return False
            path=response_path(p.get("response_url"))
            if path and row["edit_state"]!="updated" and (row["state"]=="pending" or row["decision"]):
                self.responses[k]=(path,now+300)
                if row["edit_state"]=="failed":
                    self.db.execute("UPDATE gates SET edit_state='waiting',edit_attempts=0,edit_due_at=0 WHERE k=?",(k,))
            if public:
                if not self.public_secret or not self.db.execute("""UPDATE gates SET state='submitting'
                    WHERE demo=3 AND k=? AND state='pending' AND expires>?""",(k,now)).rowcount:
                    return False
                # Acknowledge Socket Mode immediately. Only the shared conditional write decides.
                threading.Thread(target=self.public_submit,args=(row,answer),daemon=True).start()
                return True
            if not self.db.execute("""UPDATE gates SET state='decided',decision=?,decided_at=?,actor=?,
                    delivery=CASE WHEN delivery='sent' THEN 'sent' ELSE 'interacted' END
                    WHERE k=? AND state='pending' AND expires>?""",(answer,now,self.cfg["owner"],k,now)).rowcount:
                return False
            self.flow(k)
            if row["demo"]==1:
                label="승인" if self.by_id(k)["state"]=="released" else "거절"
                self.outbox.put_nowait((None,{"text":f"✅ 버튼 시험 · {label} 기록 및 LangGraph 재개 확인 · 사건 {k[:8]} · DB 변경 없음"}))
            return True

    def rpc(self,req):
        with self.lock:
            self.expire()
            op=req["op"]
            if op=="status":
                rows=self.db.execute("""SELECT substr(k,1,8) AS incident,demo,
                    CASE WHEN state='pending' AND delivery!='sent' THEN 'delivering' ELSE state END AS state,
                    decision,delivery,attempts,CASE WHEN edit_state='waiting' AND message_ts IS NULL
                    THEN 'interaction_only' ELSE edit_state END AS card_edit FROM gates ORDER BY rowid DESC LIMIT 5""")
                alerts=self.db.execute("""SELECT substr(k,1,8) AS incident,kind,delivery,attempts
                    FROM public_alerts ORDER BY rowid DESC LIMIT 12""")
                return dict(connected=self.online.is_set(),bot_cards=bool(self.bot),bot_error=self.bot_error,public_alerts=[dict(a) for a in alerts],public_last_ok=self.public_last_ok,error=self.error,rotated="next_refresh" in self.cfg,recent=[dict(r) for r in rows])
            if op=="test":
                k=secrets.token_hex(16)
                return dict(test=k[:8],state=self.offer(k,True,time.time()+300))
            k=req["key"]
            if not ID.fullmatch(k):
                return {"state":"invalid"}
            if op=="offer":
                return {"state":self.offer(k,False,req["expires"])}
            if op=="trial_offer":
                return {"state":self.offer(k,2,req["expires"])}
            row=self.by_id(k)
            scope=2 if op in ("trial_take","trial_close","trial_info") else 0
            if not row or row["demo"]!=scope:
                return {"state":"unavailable"}
            if op=="trial_info":
                return {f:row[f] for f in ("state","decision","delivery","decided_at","expires","demo")}
            if op in ("close","trial_close"):
                self.db.execute("UPDATE gates SET state='closed' WHERE k=? AND state IN ('pending','released','decided')",(k,))
            if op in ("take","trial_take"):
                if self.db.execute("""UPDATE gates SET state='consumed' WHERE k=? AND state='released'
                        AND decision='approved' AND expires>? AND actor=? AND demo=?""",
                        (k,time.time(),self.cfg["owner"],scope)).rowcount:
                    return {"state":"approved"}
            row=self.by_id(k)
            if row["state"]=="pending" and row["delivery"]!="sent":
                return {"state":"delivering"}
            return {"state":row["state"]}

    def queue_public(self, k, trial):
        for kind, payload in public_messages(trial):
            self.db.execute("""INSERT OR IGNORE INTO public_alerts(k,kind,payload)
                VALUES(?,?,?)""", (k,kind,json.dumps(payload,ensure_ascii=False)))

    def send_public_due(self):
        with self.lock:
            now = time.time()
            self.db.execute("""UPDATE public_alerts SET delivery='unconfirmed'
                WHERE delivery='sending' AND attempts>? AND retry_at<=?""", (len(RETRY_DELAYS),now))
            row = self.db.execute("""SELECT rowid,* FROM public_alerts AS a
                WHERE a.delivery IN ('queued','sending','retrying') AND a.retry_at<=?
                AND NOT EXISTS (SELECT 1 FROM public_alerts AS prev WHERE prev.k=a.k
                    AND prev.rowid<a.rowid AND prev.delivery IN ('queued','sending','retrying'))
                ORDER BY a.rowid LIMIT 1""",(now,)).fetchone()
            if not row:
                return False
            attempt = row["attempts"]+1
            self.db.execute("""UPDATE public_alerts SET delivery='sending',attempts=?,retry_at=?
                WHERE rowid=?""",(attempt,now+10,row["rowid"]))
        retryable, delay = True, 0
        try:
            ok = self.send(json.loads(row["payload"]))
        except HttpFailure as exc:
            ok, retryable, delay = False, exc.retryable, exc.delay
        except Exception:
            ok = False
        status, due = ("sent" if ok else "failed"), 0
        if not ok and retryable and attempt<=len(RETRY_DELAYS):
            status, due = "retrying", time.time()+max(delay,RETRY_DELAYS[attempt-1])
        with self.lock:
            self.db.execute("UPDATE public_alerts SET delivery=?,retry_at=? WHERE rowid=?",
                            (status,due,row["rowid"]))
        return True

    def edit_due(self):
        # The sender owns edits. A click can arrive while chat.postMessage is in flight.
        with self.lock:
            now=time.time()
            for key,(_,expires) in list(self.responses.items()):
                if expires<=now:
                    del self.responses[key]
            rows=self.db.execute("""SELECT * FROM gates WHERE decision IN ('approved','rejected')
                AND decided_at IS NOT NULL AND edit_state='waiting' AND edit_due_at<=?
                ORDER BY decided_at DESC""",(now,))
            for row in rows:
                key=row["k"]
                response=self.responses.get(key)
                via_bot=bool(self.bot and row["message_ts"])
                if not response and not via_bot:
                    continue
                body=decision_card(row)
                if body:
                    break
            else:
                return False
        ok,delay=False,0
        try:
            if via_bot:
                ok=bool(bot_chat(self.bot,self.cfg["channel"],body,row["message_ts"]))
            elif response:
                ok=replace_clicked(response[0],body)
        except HttpFailure as exc:
            delay=exc.delay
        except Exception:
            pass
        if not ok and via_bot and response:
            try:
                ok=replace_clicked(response[0],body)
            except Exception:
                pass
        with self.lock:
            count=row["edit_attempts"]+1
            state="updated" if ok else ("failed" if count>len(RETRY_DELAYS) else "waiting")
            due=time.time()+max(delay,RETRY_DELAYS[min(count-1,len(RETRY_DELAYS)-1)])
            self.db.execute("UPDATE gates SET edit_state=?,edit_attempts=?,edit_due_at=? WHERE k=?",
                            (state,count,due,key))
            if state!="waiting":
                self.responses.pop(key,None)
        return True

    def send_due(self):
        if self.edit_due() or self.send_public_due():
            return True
        # One sender. Reserve an attempt before I/O, never hold the gate lock
        # during HTTPS. A concurrent decision or cancellation always wins.
        with self.lock:
            self.expire()
            now=time.time()
            row=self.db.execute("""SELECT * FROM gates WHERE state='pending'
                AND delivery IN ('queued','sending','retrying') AND retry_at<=?
                AND (demo<>3 OR EXISTS (SELECT 1 FROM public_alerts a
                    WHERE a.k=gates.k AND a.kind='detected' AND a.attempts>0))
                AND expires>? AND attempts<=? ORDER BY expires LIMIT 1""",
                (now,now,len(RETRY_DELAYS))).fetchone()
            if not row:
                return False
            key=row["k"]
            attempt=row["attempts"]+1
            self.db.execute("""UPDATE gates SET attempts=?,delivery='sending',retry_at=?
                WHERE k=?""",(attempt,now+RETRY_DELAYS[min(attempt-1,len(RETRY_DELAYS)-1)],key))
            body=public_card(row) if row["demo"]==3 else card(key,row["nonce"],row["expires"],row["demo"])
        retryable,delay=True,0
        try:
            if self.bot:
                try:
                    message_ts=bot_chat(self.bot,self.cfg["channel"],body)
                except ValueError as exc:
                    self.bot_error=str(exc) if isinstance(exc,BotError) else "bot_api_error"
                    # A rejected API call must not suppress an urgent approval card.
                    ok=self.send(body)
                else:
                    with self.lock:
                        self.bot_error=None
                        self.db.execute("UPDATE gates SET message_ts=? WHERE k=?",(message_ts,key))
                    ok=True
            else:
                ok=self.send(body)
        except HttpFailure as exc:
            ok,retryable,delay=False,exc.retryable,exc.delay
        except Exception:
            ok=False
        with self.lock:
            self.expire()
            if ok:
                self.db.execute("UPDATE gates SET delivery='sent' WHERE k=?",(key,))
            elif self.by_id(key)["state"]=="pending":
                if retryable and attempt<=len(RETRY_DELAYS):
                    due=time.time()+max(delay,RETRY_DELAYS[attempt-1])
                    if due<row["expires"]:
                        self.db.execute("UPDATE gates SET delivery='retrying',retry_at=? WHERE k=?",(due,key))
                        return True
                self.db.execute("UPDATE gates SET state='delivery_failed',delivery='failed' WHERE k=?",(key,))
        return True

    def sender(self):
        while True:
            try:
                if self.send_due():
                    time.sleep(1)  # Space consecutive webhook messages in the same channel.
                    continue
            except sqlite3.Error:
                # Transient local lock. Never send without first recording an attempt.
                time.sleep(1)
                continue
            try:
                _,body=self.outbox.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.send(body)  # Informational receipts only.
            except Exception:
                pass


def refresh(cfg,folder,force=False,bot_mode=False):
    # Slack rotates both credentials. Never retry an old refresh token after a restart.
    if "refresh" not in cfg:
        return
    import hashlib
    from urllib.parse import urlencode
    from tempfile import NamedTemporaryFile
    path=folder/("bot-rotation.json" if bot_mode else "rotation.json")
    initial=cfg.setdefault("_generation",hashlib.sha256(cfg["refresh"].encode()).hexdigest())
    if path.exists():
        saved=json.loads(path.read_text())
        if saved["generation"]==initial:
            cfg.update(token=saved["token"],refresh=saved["refresh"],next_refresh=saved["next_refresh"])
    if not force and time.time()<cfg.get("next_refresh",0):
        return
    request=urlencode({"grant_type":"refresh_token","refresh_token":cfg["refresh"],
                       "client_id":cfg["client_id"],"client_secret":cfg["client_secret"]})
    c=http.client.HTTPSConnection("slack.com",timeout=7)
    try:
        c.request("POST","/api/oauth.v2.access",request,{"Content-Type":"application/x-www-form-urlencoded"})
        result=json.loads(c.getresponse().read(65536))
    finally:
        c.close()
    if not (result.get("ok") and result.get("token_type")==("bot" if bot_mode else "app_level")
            and result.get("access_token","").startswith("xoxe.xoxb-" if bot_mode else "xoxe.xapp-")
            and result.get("refresh_token","").startswith("xoxe-")):
        raise ValueError("rotation")
    saved=dict(generation=initial,token=result["access_token"],refresh=result["refresh_token"],
               next_refresh=time.time()+max(60,int(result.get("expires_in",43200))-3600))
    with NamedTemporaryFile("w",dir=folder,delete=False) as tmp:
        json.dump(saved,tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name,path)
    cfg.update(token=saved["token"],refresh=saved["refresh"],next_refresh=saved["next_refresh"])


def listener(gate):
    from websockets.sync.client import connect
    while True:
        try:
            refresh(gate.cfg,ROOT)
            reply=json.loads(post("slack.com","/api/apps.connections.open",{},
                                  {"Authorization":"Bearer "+gate.cfg["token"]}))
            if not reply.get("ok"):
                gate.error=reply.get("error") if reply.get("error") in {
                    "invalid_auth","token_revoked","missing_scope","not_allowed_token_type","not_authed",
                    "socket_mode_disabled","app_not_found"} else "slack_api_error"
                time.sleep(15)
                continue
            addr=urlsplit(reply["url"])
            if addr.scheme!="wss" or not (addr.hostname or "").endswith(".slack.com"):
                raise ValueError()
            with connect(reply["url"],proxy=None,open_timeout=8,close_timeout=2,max_size=256*1024) as ws:
                if json.loads(ws.recv(timeout=10)).get("type")!="hello":
                    raise RuntimeError()
                gate.error=None
                gate.online.set()
                while True:
                    if time.time()>=gate.cfg.get("next_refresh",float("inf")):
                        refresh(gate.cfg,ROOT)
                        break
                    try:
                        message=ws.recv(timeout=45)
                    except TimeoutError:
                        continue
                    envelope=json.loads(message)
                    if envelope.get("type")=="disconnect":
                        break
                    eid=envelope.get("envelope_id")
                    if not eid:
                        continue
                    try:
                        if envelope.get("type")=="interactive":
                            gate.receive(envelope.get("payload"))
                    finally:
                        ws.send(json.dumps({"envelope_id":eid}))
        except Exception as exc:
            gate.error="rotation_failed" if isinstance(exc,ValueError) and str(exc)=="rotation" else type(exc).__name__
        finally:
            gate.online.clear()
        time.sleep(60 if gate.error=="rotation_failed" else 4)


def main():
    os.umask(0o077)
    import logging
    logging.disable(logging.CRITICAL)
    creds=Path(os.environ["CREDENTIALS_DIRECTORY"])
    cfg=json.loads((creds/"socket.json").read_text())
    hook=urlsplit((creds/"webhook").read_text().strip())
    if hook.scheme!="https" or hook.hostname!="hooks.slack.com" or not hook.path.startswith("/services/"):
        raise ValueError("webhook")
    gate=Gate(ROOT,cfg,lambda body:post("hooks.slack.com",hook.path,body).strip()==b"ok")
    if (creds/"bot.json").is_file():
        gate.bot=json.loads((creds/"bot.json").read_text())
        if "refresh" in gate.bot:
            gate.bot.update(client_id=cfg["client_id"],client_secret=cfg["client_secret"])
    gate.resume_unfinished()
    public_path=creds/"public-s1"
    if public_path.is_file():
        public_config=json.loads(public_path.read_text())
        gate.public_secret=bytes.fromhex(public_config["key"])
        threading.Thread(target=gate.public_sync,args=(public_config["until"],),daemon=True).start()
    SOCK.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(SOCK))
        server.listen(4)
        for fn,args in [(listener,(gate,)),(gate.sender,())]:
            threading.Thread(target=fn,args=args,daemon=True).start()
        while True:
            client,_=server.accept()
            with client:
                try:
                    client.settimeout(1)
                    _,uid,_=struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    if uid!=0:
                        continue
                    with client.makefile("rb") as stream:
                        result=gate.rpc(json.loads(stream.readline(1024)))
                    client.sendall(json.dumps(result).encode()+b"\n")
                except Exception:
                    continue


if __name__=="__main__":
    main()
