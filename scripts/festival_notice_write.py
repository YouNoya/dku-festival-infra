"""Publish festival notices through the existing loopback API."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import re
import sqlite3
from uuid import UUID


def create_writer(ledger, port, public_id_offset, prefix):
    with closing(sqlite3.connect(ledger)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS submissions (
                id TEXT PRIMARY KEY, digest TEXT NOT NULL, notice_id INTEGER
            )
        """)

    def write(raw):
        try:
            data = json.loads(raw)
            submission = UUID(data["submission_id"], version=4)
            title, body, urgent = data["title"], data["body"], data["urgent"]
            if str(submission) != data["submission_id"] or not isinstance(urgent, bool):
                raise ValueError
            if not (title.strip() and len(title) <= 110 and body.strip() and len(body) <= 5000):
                raise ValueError
            if re.search(r"[\x00-\x1f\x7f]", title) or "\x00" in body:
                raise ValueError
            payload = json.dumps({
                "title": prefix + " " + ("[긴급] " if urgent else "") + title.strip(),
                "body": body.strip(),
            }, ensure_ascii=False).encode()
        except (ValueError, TypeError, AttributeError, KeyError):
            return 400, {"error": "input"}

        digest = sha256(payload).hexdigest()
        with closing(sqlite3.connect(ledger)) as db, db:
            claimed = db.execute(
                "INSERT OR IGNORE INTO submissions (id, digest) VALUES (?, ?)",
                (str(submission), digest),
            ).rowcount
            if not claimed:
                prior_digest, notice_id = db.execute(
                    "SELECT digest, notice_id FROM submissions WHERE id = ?", (str(submission),)
                ).fetchone()
                if prior_digest == digest and notice_id is not None:
                    return 201, {"id": notice_id}
                return 409, {"error": "check_list"}

        connection = HTTPConnection("127.0.0.1", port, timeout=4)
        try:
            connection.request("POST", "/notices", body=payload, headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 201:
                    return 502, {"error": "check_list"}
                source_id = json.loads(response.read(65_536))["id"]
                if type(source_id) is not int or source_id < 1:
                    raise ValueError
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            return 502, {"error": "check_list"}
        finally:
            connection.close()

        notice_id = source_id + public_id_offset
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("UPDATE submissions SET notice_id = ? WHERE id = ?", (notice_id, str(submission)))
        return 201, {"id": notice_id}

    return write
