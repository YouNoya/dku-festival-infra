"""Store Notice API recovery proposals and operator decisions locally."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from diagnose_notice import CONSECUTIVE, ROUTES, instant, utc


ROOT = Path(__file__).resolve().parents[1]
LIVE_DB = ROOT / ".local" / "notice-approvals.sqlite3"
VM = "infra-notices-vm"
SERVICE = "db"
ACTION = "start_postgresql"
SCHEMA = """
CREATE TABLE IF NOT EXISTS store_info (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    mode TEXT NOT NULL CHECK (mode IN ('live', 'test'))
);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    vm TEXT NOT NULL,
    service TEXT NOT NULL,
    action TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    recovered_at TEXT,
    evidence TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_incident
    ON proposals (vm, service) WHERE recovered_at IS NULL;
CREATE TABLE IF NOT EXISTS decisions (
    proposal_id TEXT PRIMARY KEY REFERENCES proposals(id),
    outcome TEXT NOT NULL CHECK (outcome IN ('approved', 'rejected')),
    operator TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watch_events (
    vm TEXT NOT NULL,
    service TEXT NOT NULL,
    kind TEXT NOT NULL,
    at TEXT NOT NULL,
    proposal_id TEXT REFERENCES proposals(id),
    PRIMARY KEY (vm, service, kind, at)
);
"""
PROPOSAL_VIEW = """
SELECT p.*, d.outcome, d.operator, d.at AS decision_at,
       CASE WHEN p.recovered_at IS NOT NULL THEN 'closed'
            ELSE COALESCE(d.outcome, 'pending') END AS status
FROM proposals AS p LEFT JOIN decisions AS d ON p.id = d.proposal_id
"""


def has_status(row, code):
    return isinstance(row, dict) and row.get("status") == code and not row.get("error")


def select_evidence(observed):
    evidence = {}
    for name, route in ROUTES.items():
        row = observed[name]
        item = {key: row.get(key) for key in ("status", "request_id", "observed_at")}
        log = row.get("vm_log") or {}
        item["vm_log"] = None
        if (item["request_id"] and log.get("request_id") == item["request_id"]
                and log.get("method") == "GET" and log.get("path") == route
                and log.get("status_code") == item["status"]):
            item["vm_log"] = {key: log.get(key) for key in
                              ("timestamp", "request_id", "method", "path", "status_code", "duration_ms")}
        evidence[name] = item
    return evidence


class ApprovalStore:
    def __init__(self, test_db=None, *, vm=VM):
        if test_db is None and vm != VM:
            raise ValueError("A custom VM is only allowed in an isolated approval store.")
        self.vm = vm
        self.mode = "test" if test_db is not None else "live"
        self.path = Path(test_db).resolve() if test_db is not None else LIVE_DB.resolve()
        if self.mode == "test" and self.path == LIVE_DB.resolve():
            raise ValueError("--test-db must point to a separate SQLite file.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript(SCHEMA)
            with self.write(db):
                db.execute("INSERT OR IGNORE INTO store_info VALUES (1, ?)", (self.mode,))
                if db.execute("SELECT mode FROM store_info WHERE singleton=1").fetchone()[0] != self.mode:
                    raise ValueError("SQLite store mode does not match this command.")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            yield db
        finally:
            db.close()

    @staticmethod
    @contextmanager
    def write(db):
        db.execute("BEGIN IMMEDIATE")
        with db:
            yield

    @staticmethod
    def format_proposal(row, *, details=True):
        result = dict(row)
        outcome = result.pop("outcome")
        operator = result.pop("operator")
        at = result.pop("decision_at")
        result["decision"] = {"outcome": outcome, "operator": operator, "at": at} if outcome else None
        evidence = result.pop("evidence")
        if details:
            result["evidence"] = json.loads(evidence)
        return result

    def open_row(self, db):
        return db.execute(
            "SELECT id, detected_at, confirmed_at FROM proposals WHERE vm=? AND service=? AND recovered_at IS NULL",
            (self.vm, SERVICE),
        ).fetchone()

    def active_incident_since(self):
        with self.connection() as db:
            row = self.open_row(db)
            return instant(row["detected_at"]) if row else None

    def list(self, *, all_proposals=False):
        query = PROPOSAL_VIEW
        if not all_proposals:
            query += " WHERE p.recovered_at IS NULL AND d.proposal_id IS NULL"
        with self.connection() as db:
            return [self.format_proposal(row, details=False) for row in
                    db.execute(query + " ORDER BY p.confirmed_at, p.id")]

    def show(self, proposal_id, db=None):
        if db is None:
            with self.connection() as connection:
                return self.show(proposal_id, connection)
        row = db.execute(PROPOSAL_VIEW + " WHERE p.id=?", (proposal_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown proposal: {proposal_id}")
        return self.format_proposal(row)

    def decide(self, proposal_id, outcome, operator):
        operator = operator.strip()
        if not operator or len(operator) > 80 or not operator.isprintable():
            raise ValueError("--operator must be a printable display name of 1 to 80 characters.")
        with self.connection() as db, self.write(db):
            current = self.show(proposal_id, db)
            if current["status"] != "pending":
                return {"changed": False, "proposal": current}
            at = utc(datetime.now(timezone.utc))
            db.execute("INSERT INTO decisions VALUES (?, ?, ?, ?)", (proposal_id, outcome, operator, at))
            return {"changed": True, "proposal": self.show(proposal_id, db)}

    def record_watch_event(self, event, first_detected_at=None):
        kind = event["kind"]
        if kind not in {"db_stopped", "recovered"}:
            return None
        action = event.get("decision") or {}
        observed = action.get("observed") or {}
        if kind == "db_stopped":
            if (action.get("diagnosis") != kind or (action.get("proposal") or {}).get("action") != ACTION
                    or (event.get("inspection") or {}).get("state") != "exited"
                    or not all(has_status(observed.get(route), status)
                               for route, status in (("live", 200), ("ready", 503), ("list", 503)))):
                return None
            evidence = select_evidence(observed)
            inspection = event["inspection"]
            evidence["db"] = {key: inspection.get(key) for key in
                              ("state", "health", "db_sampled_at_vm_utc", "ssh_received_at_pc_utc")}
        else:
            recent = action.get("recent_probes") or {}
            if (action.get("diagnosis") != kind or not has_status(observed.get("live"), 200)
                    or not all(len(recent.get(route, [])) == CONSECUTIVE
                               and all(has_status(row, 200) for row in recent[route])
                               for route in ("ready", "list"))):
                return None

        # The same observation can be emitted again, so use its decision time
        # for ordering and deduplication instead of the output time.
        at = utc(instant(action["as_of_utc"]))
        first = first_detected_at or event.get("first_detected_at") or at
        detected = min(at, utc(instant(first)))
        with self.connection() as db, self.write(db):
            where = (self.vm, SERVICE, kind, at)
            prior = db.execute(
                "SELECT proposal_id FROM watch_events WHERE vm=? AND service=? AND kind=? AND at=?", where
            ).fetchone()
            changed = False
            if prior is not None:
                proposal_id = prior["proposal_id"]
            else:
                current = self.open_row(db)
                proposal_id = None
                if kind == "recovered":
                    if current and current["confirmed_at"] <= at:
                        proposal_id = current["id"]
                        db.execute("UPDATE proposals SET recovered_at=? WHERE id=?", (at, proposal_id))
                        changed = True
                else:
                    last_recovery = db.execute(
                        "SELECT MAX(at) FROM watch_events WHERE vm=? AND service=? AND kind='recovered'",
                        (self.vm, SERVICE),
                    ).fetchone()[0]
                    if last_recovery is None or at > last_recovery:
                        if current:
                            proposal_id = current["id"]
                        else:
                            proposal_id = uuid4().hex
                            db.execute("INSERT INTO proposals VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                                       (proposal_id, self.vm, SERVICE, ACTION, detected, at, json.dumps(evidence)))
                            changed = True
                db.execute("INSERT INTO watch_events VALUES (?, ?, ?, ?, ?)", (*where, proposal_id))
            if proposal_id is None:
                return None
            status = self.show(proposal_id, db)["status"]
            return {"proposal_id": proposal_id, "status": status, "changed": changed}


def replay(store, path, cutoff):
    if store.mode != "test":
        raise ValueError("Replay only accepts a test SQLite store.")
    detected = None
    changes = []
    with path.open(encoding="utf-8-sig") as source:
        for line in source:
            if not line.strip():
                continue
            event = json.loads(line)
            at = instant(event["emitted_at_utc"])
            if cutoff is not None and at > cutoff:
                continue
            if event["kind"] == "db_dependency_suspected" and detected is None:
                detected = utc(at)
            result = store.record_watch_event(event, detected)
            if result and result["changed"]:
                changes.append(result)
            if event["kind"] == "recovered":
                detected = None
    return {"mode": store.mode, "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-db", type=Path, help="use a separate test SQLite file")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="list pending proposals")
    listing.add_argument("--all", action="store_true", help="include decisions and closed incidents")
    sub.add_parser("show", help="show evidence and decision history").add_argument("id")
    for command in ("approve", "reject"):
        decision = sub.add_parser(command)
        decision.add_argument("id")
        decision.add_argument("--operator", required=True, help="operator display name")
    playback = sub.add_parser("replay", help="load saved events into a test store")
    playback.add_argument("path", type=Path)
    playback.add_argument("--until", help="last event time to include, ISO 8601 with timezone")
    args = parser.parse_args()
    if args.command == "replay" and args.test_db is None:
        parser.error("replay requires --test-db")

    try:
        store = ApprovalStore(args.test_db)
        if args.command == "list":
            result = store.list(all_proposals=args.all)
        elif args.command == "show":
            result = store.show(args.id)
        elif args.command == "replay":
            result = replay(store, args.path, instant(args.until) if args.until else None)
        else:
            outcome = "approved" if args.command == "approve" else "rejected"
            result = store.decide(args.id, outcome, args.operator)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

