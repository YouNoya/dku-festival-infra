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
        self.cp=sqlite3.connect(folder/"checkpoints.db",check_same_thread=False)
        self.saver=SqliteSaver(self.cp)
        self.outbox=queue.Queue(maxsize=48)
        self.error=None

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
            self.db.execute("""UPDATE gates SET state='delivery_failed',delivery='failed'
                 WHERE state='pending' AND (delivery IN ('failed','preparing')
                 OR (delivery='sending' AND attempts>?))""",(len(RETRY_DELAYS),))
            for row in self.db.execute("SELECT k FROM gates WHERE state='decided'").fetchall():
                self.flow(row["k"])

    def expire(self):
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
            answer=ACTIONS.get(action.get("action_id"))
            token=action.get("value")
            if not answer or not isinstance(token,str) or not re.fullmatch("[0-9a-f]{32}:[0-9a-f]{32}",token):
                return False
            k,nonce=token.split(":")
            row=self.by_id(k)
            if not row or not secrets.compare_digest(row["nonce"],nonce):
                return False
            now=time.time()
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
                    decision,delivery,attempts FROM gates ORDER BY rowid DESC LIMIT 5""")
                return dict(connected=self.online.is_set(),error=self.error,rotated="next_refresh" in self.cfg,recent=[dict(r) for r in rows])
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

    def send_due(self):
        # One sender. Reserve an attempt before I/O, never hold the gate lock
        # during HTTPS. A concurrent decision or cancellation always wins.
        with self.lock:
            self.expire()
            now=time.time()
            row=self.db.execute("""SELECT * FROM gates WHERE state='pending'
                AND delivery IN ('queued','sending','retrying') AND retry_at<=?
                AND expires>? AND attempts<=? ORDER BY expires LIMIT 1""",
                (now,now,len(RETRY_DELAYS))).fetchone()
            if not row:
                return False
            key=row["k"]
            attempt=row["attempts"]+1
            self.db.execute("""UPDATE gates SET attempts=?,delivery='sending',retry_at=?
                WHERE k=?""",(attempt,now+RETRY_DELAYS[min(attempt-1,len(RETRY_DELAYS)-1)],key))
            body=card(key,row["nonce"],row["expires"],row["demo"])
        retryable,delay=True,0
        try:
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
                self.send(body)  # Only the non-authorizing button-test receipt.
            except Exception:
                pass


def refresh(cfg,folder,force=False):
    # Slack rotates both credentials. Never retry an old refresh token after a restart.
    if "refresh" not in cfg:
        return
    import hashlib
    from urllib.parse import urlencode
    from tempfile import NamedTemporaryFile
    path=folder/"rotation.json"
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
    if not (result.get("ok") and result.get("token_type")=="app_level"
            and result.get("access_token","").startswith("xoxe.xapp-")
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
    gate.resume_unfinished()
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
