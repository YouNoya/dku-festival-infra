"""Guardian side of the approval gate. Slack input can never specify a target or a command."""
import hashlib
import json
import socket
import re
from pathlib import Path
import time

SOCKET="/run/notice-slack/gate.sock"


def request(op,key,**fields):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(1.5)
        c.connect(SOCKET)
        c.sendall(json.dumps(dict(op=op,key=key,**fields)).encode()+b"\n")
        with c.makefile("rb") as f:
            reply=json.loads(f.readline(256))
        return reply


def rpc(op,key,**fields):
    reply=request(op,key,**fields)
    return reply["state"] if isinstance(reply.get("state"),str) else "unavailable"


def fingerprint(s):
    return hashlib.sha256(json.dumps(s,sort_keys=True).encode()).hexdigest()


def isolated(g):
    return bool(re.fullmatch("notice-approve-[0-9a-f]{12}",g.PROJECT)
                and g.STATE==Path("/run")/g.PROJECT and g.ARM==g.STATE/"armed.json"
                and g.LOCK==str(g.STATE/"start.lock") and 1024<g.PORT<=65535 and g.PORT!=18080)


def eligible_target(g,issue,s):
    if isolated(g):
        return issue["run"]==g.PROJECT and g.marker(s)==g.PROJECT
    return g.PROJECT=="infra-notices" and g.PORT==18080 and not issue["run"] and not g.marker(s)


def offer(g,guard,s):
    issue=guard.issue
    trial=isolated(g)
    if not eligible_target(g,issue,s) or not (g.CONFIG/"slack").is_file():
        return False
    now=time.time()
    if g.permit(s,guard.history,guard.good,now,maintenance=g.held(),recent_start=False,drill=trial):
        return False
    if guard.c.execute("""SELECT 1 FROM starts WHERE exit_key=? OR
            (claimed>? AND incident IN (SELECT incident FROM events WHERE kind='slack_approved'))""",
            (s["id"]+"/"+s["finished"],now-g.COOLDOWN)).fetchone():
        return False
    if not g.disk_safe() or (not trial and g.exit_risk(s)) or g.inspect()!=s or g.held():
        return False
    deadline=time.time()+90
    if rpc("trial_offer" if trial else "offer",issue["key"],expires=deadline)!="pending":
        return False
    issue["gate"]={"deadline":deadline,"identity":fingerprint(s),"trial":trial}
    return True


def poll(g,guard):
    issue=guard.issue
    ticket=issue["gate"]
    key=issue["key"]
    trial=ticket["trial"]
    reason="unavailable"
    try:
        now=time.time()
        if now>=ticket["deadline"]:
            reason="expired"
        elif (g.held() or not guard.good or not g.streak(guard.history,503,now)
              or isolated(g)!=trial):
            reason="state_changed"
        else:
            s=g.inspect()
            if fingerprint(s)!=ticket["identity"] or not g.disk_safe() or not eligible_target(g,issue,s):
                reason="state_changed"
            else:
                decision=rpc("trial_take" if trial else "take",key)
                if decision in ("pending","delivering"):
                    return
                if decision=="rejected":
                    issue.pop("gate")
                    g.emit(guard.c,key,"slack_rejected",drill=issue["run"])
                    return
                if decision=="approved":
                    issue.pop("gate")
                    guard.save(guard.history[-1])
                    g.emit(guard.c,key,"slack_approved",drill=issue["run"])
                    reason=g.dispatch(guard.c,key,s,guard.history,guard.good,issue["run"],approval=ticket)
                    if not reason:
                        issue["approval_started"]=g.stamp()
                        issue["escalated"]=False
                        return
                elif decision in ("expired","delivery_failed"):
                    reason=decision
    except Exception:
        reason="unavailable"
    issue.pop("gate",None)
    try:
        rpc("trial_close" if trial else "close",key)
    except Exception:
        pass
    kind="review" if reason=="delivery_failed" else "slack_closed"
    g.emit(guard.c,key,kind,reason=reason,drill=issue["run"])
