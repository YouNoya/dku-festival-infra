"""Pause and resume Notice API recovery by proposal ID with LangGraph."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import gettempdir
from typing import TypedDict

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

import execute_notice_recovery as recovery
from diagnose_notice import CONSECUTIVE
from notice_approvals import ACTION, ROOT, SERVICE, ApprovalStore, instant, replay


FIXTURE = ROOT / "evidence/notice-service-vm/s1-outage/20261202T115232781285Z/watch-events.jsonl"
CUTOFF = "2026-12-02T11:52:51.199+00:00"
APPROVALS = "approvals.sqlite3"
CHECKPOINTS = "checkpoints.sqlite3"
LIVE_DIRECTORY = ROOT / ".local" / "notice-recovery-graph"
INVOCATION_LOCK = "invocation-lock.sqlite3"
CRASH_EXIT = 74
MOCK_DB_ID = "0" * 64


class WorkflowState(TypedDict, total=False):
    proposal_id: str
    gate: str
    recovery_reason: str


class LocalRecovery:
    """Persist mock calls before returning so abrupt exits are observable."""

    def __init__(self, store, proposal, *, stop_after_start=False):
        if store.mode != "test":
            raise ValueError("The simulator requires a test approval store.")
        self.store = store
        self.proposal_id = proposal["id"]
        self.stop_after_start = stop_after_start
        self.finished_at = proposal["evidence"]["db"]["db_sampled_at_vm_utc"]

    def inspect(self):
        with self.store.connection() as db:
            started = db.execute(
                "SELECT 1 FROM simulated_starts WHERE proposal_id=? AND result='started'",
                (self.proposal_id,),
            ).fetchone()
        return {"id": MOCK_DB_ID, "state": "running" if started else "exited",
                "health": "healthy" if started else "unhealthy", "finished_at": self.finished_at}

    def start(self, before, execution_id):
        with self.store.connection() as db, self.store.write(db):
            # A recovered event may close the proposal after the execution claim.
            if recovery.eligibility(self.store.show(self.proposal_id, db)):
                return "guard_skipped"
            current = self.inspect()
            result = "started" if current == before and current["state"] == "exited" else "guard_skipped"
            db.execute(
                """INSERT INTO simulated_starts (proposal_id, execution_id, called_at, result)
                   VALUES (?, ?, ?, ?)""",
                (self.proposal_id, execution_id, recovery.now(), result),
            )
        if self.stop_after_start and result == "started":
            os._exit(CRASH_EXIT)
        return result

    def verify(self, before):
        db = self.inspect()
        with FIXTURE.open(encoding="utf-8-sig") as source:
            events = (json.loads(line) for line in source if line.strip())
            recovered = next((event for event in events if event.get("kind") == "recovered"), None)
        if recovered is None:
            raise ValueError("S1 does not contain recovery probes.")
        recent = recovered["decision"]["recent_probes"]
        statuses = {route: [row.get("status") for row in recent.get(route, [])]
                    for route in ("live", "ready", "list")}
        raw_notice = json.loads(FIXTURE.with_name("summary.json").read_text(encoding="utf-8"))["notice"]
        notice = {key: raw_notice.get(key) for key in ("id", "status", "same_as_before")}
        verified = (
            db["id"] == before["id"] and db["state"] == "running" and db["health"] == "healthy"
            and statuses["live"][-1:] == [200]
            and all(statuses[route] == [200] * CONSECUTIVE for route in ("ready", "list"))
            and notice["status"] == 200 and notice["same_as_before"] is True
        )
        return {"source": "local_simulator", "verified": verified, "db": db,
                "http_statuses": statuses, "notice": notice}


def initialize(lab):
    lab.mkdir()
    store = ApprovalStore(lab / APPROVALS)
    result = replay(store, FIXTURE, instant(CUTOFF))
    (change,) = result["changes"]
    if change["status"] != "pending":
        raise ValueError("S1 replay did not create a pending proposal.")
    recovery.init_executions(store)
    with store.connection() as db, store.write(db):
        db.execute(
            """CREATE TABLE simulated_starts (
                proposal_id TEXT NOT NULL REFERENCES proposals(id),
                execution_id TEXT NOT NULL REFERENCES recovery_executions(execution_id),
                called_at TEXT NOT NULL,
                result TEXT NOT NULL
            )"""
        )
    return change["proposal_id"]


def build_graph(store, checkpointer, dispatch):
    def wait_for_approval(state):
        proposal_id = state["proposal_id"]
        interrupt({"proposal_id": proposal_id, "action": ACTION})
        # The resume signal only wakes the graph. The decision comes from SQLite.
        proposal = store.show(proposal_id)
        if proposal["status"] == "pending":
            return {"gate": "pending"}
        return {"gate": recovery.eligibility(proposal, vm=store.vm) or "approved"}

    def route_decision(state):
        if state["gate"] == "pending":
            return "wait_for_approval"
        return "recover" if state["gate"] == "approved" else END

    def recover(state):
        result = dispatch(state["proposal_id"])
        return {"recovery_reason": result["reason"]}

    builder = StateGraph(WorkflowState)
    builder.add_node("wait_for_approval", wait_for_approval)
    builder.add_node("recover", recover)
    builder.add_edge(START, "wait_for_approval")
    builder.add_conditional_edges("wait_for_approval", route_decision)
    builder.add_edge("recover", END)
    return builder.compile(checkpointer=checkpointer)


def audit(store, proposal_id, snapshot):
    result = recovery.status(store, proposal_id)
    attempt = result["execution"]
    command_status = attempt["command_status"] if attempt else None
    if snapshot.interrupts:
        phase = "waiting_for_approval"
    else:
        phase = "checkpoint_pending" if snapshot.next else "completed"
    return {
        "thread_id": proposal_id,
        "phase": phase,
        "pending_nodes": snapshot.next,
        "interrupt_id": snapshot.interrupts[0].id if snapshot.interrupts else None,
        "gate": snapshot.values.get("gate"),
        "recovery_reason": snapshot.values.get("recovery_reason"),
        "command_result": "unconfirmed" if command_status in {"dispatching", "unknown"} else command_status,
        **result,
    }


def run(lab, command, proposal_id, *, stop_after_start=False):
    if command == "init":
        proposal_id = initialize(lab)
    else:
        for name in (APPROVALS, CHECKPOINTS, INVOCATION_LOCK):
            path = lab / name
            if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
                raise ValueError("Expected files from an initialized, isolated simulation directory.")

    def dispatch(key):
        proposal = store.show(key)
        return recovery._execute_approved(
            store, key, connect=lambda: LocalRecovery(store, proposal, stop_after_start=stop_after_start),
        )

    store = ApprovalStore(lab / APPROVALS)
    report = run_checkpoint(store, lab, command, proposal_id, dispatch)
    with store.connection() as db:
        calls = [dict(row) for row in db.execute(
            """SELECT execution_id, called_at, result FROM simulated_starts
               WHERE proposal_id=? ORDER BY rowid""", (proposal_id,)
        )]
    return {"mode": "local_simulation", "mock_start_calls": calls, **report}


def run_live(store, directory, command, proposal_id, *, connect):
    if store.mode != "live":
        raise ValueError("Live recovery requires the operating approval store.")
    if command == "begin":
        directory.mkdir(parents=True, exist_ok=True)
    elif not (directory / CHECKPOINTS).is_file():
        raise ValueError("No live checkpoint database. Begin a pending proposal first.")
    report = run_checkpoint(
        store, directory, command, proposal_id,
        lambda key: recovery.execute(store, key, connect=connect),
    )
    return {"mode": "live_vm", "process_id": os.getpid(), **report}


def run_checkpoint(store, directory, command, proposal_id, dispatch):
    config = {"configurable": {"thread_id": proposal_id}}
    # Serialize graph calls across processes while the execution ledger guards DB starts.
    with closing(sqlite3.connect(directory / INVOCATION_LOCK, timeout=10)) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        serde = JsonPlusSerializer(allowed_msgpack_modules=[])
        with closing(sqlite3.connect(directory / CHECKPOINTS, check_same_thread=False)) as db, tracing_context(enabled=False):
            graph = build_graph(store, SqliteSaver(db, serde=serde), dispatch)
            snapshot = graph.get_state(config)
            if command in {"init", "begin"} and not snapshot.values:
                proposal = store.show(proposal_id)
                if (proposal["status"] != "pending"
                        or (proposal["vm"], proposal["service"], proposal["action"]) != (store.vm, SERVICE, ACTION)):
                    raise ValueError("Expected a pending proposal for the Notice API database.")
                graph.invoke({"proposal_id": proposal_id}, config, durability="sync")
            elif snapshot.values.get("proposal_id") != proposal_id:
                raise ValueError("No checkpoint for that proposal.")
            elif command == "resume":
                if snapshot.interrupts:
                    graph.invoke(Command(resume=True), config, durability="sync")
                elif snapshot.next:
                    graph.invoke(None, config, durability="sync")
            return audit(store, proposal_id, graph.get_state(config))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--lab", type=Path, help="dedicated directory under the OS temp directory")
    mode.add_argument("--live", action="store_true", help="use the operating approval store and fixed VM recovery")
    parser.add_argument("--notice-id", type=int, default=1, help="existing notice to check after a live restart")
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("init", help="create a new lab from saved S1 evidence and pause for approval")
    commands.add_parser("begin", help="pause a live pending proposal for approval").add_argument("id")
    commands.add_parser("show", help="read a proposal and its checkpoint").add_argument("id")
    resume = commands.add_parser("resume", help="resume the proposal using its recorded decision")
    resume.add_argument("id")
    resume.add_argument("--simulate-crash-after-start", action="store_true")
    args = parser.parse_args()
    stop_after_start = getattr(args, "simulate_crash_after_start", False)
    if args.live and (args.command == "init" or stop_after_start or args.notice_id < 1):
        parser.error("Live mode requires an existing proposal and a valid notice ID.")
    if not args.live and args.command == "begin":
        parser.error("Lab mode starts with init.")
    try:
        if args.live:
            result = run_live(
                ApprovalStore(), LIVE_DIRECTORY, args.command, args.id,
                connect=lambda: recovery.RemoteRecovery(recovery.DEFAULT_PORT, args.notice_id),
            )
        else:
            lab = args.lab.resolve()
            base = Path(gettempdir()).resolve()
            if lab == base or not lab.is_relative_to(base):
                parser.error("--lab must be below the OS temp directory.")
            result = run(lab, args.command, getattr(args, "id", None), stop_after_start=stop_after_start)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

