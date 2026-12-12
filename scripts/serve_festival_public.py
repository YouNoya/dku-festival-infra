"""Read the base Notice API on demand and expose only explicitly public records."""
from datetime import datetime
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
from queue import Empty
import re
import secrets
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from festival_notice_write import create_writer
from notice_festival_relay import DETAIL, public_connection, read_server, request_upstream
from notice_review_publish import NoRedirect, PREFIX, collect_snapshot


ORIGIN = "https://dku-festival-review-2026.vercel.app"
BASE_PORT = 18080
PUBLIC_ID_OFFSET = 1_000_000


class SourceStatus(Exception):
    def __init__(self, status):
        self.status = status


def public_item(row):
    title = row["title"]
    if not title.startswith(PREFIX) or not title[len(PREFIX):].strip():
        return None
    return {"id": PUBLIC_ID_OFFSET + row["id"], "title": title[len(PREFIX):].strip(),
            "body": row["body"], "created_at": row["created_at"]}


def read_public(path, fetch):
    if DETAIL.fullmatch(path):
        public_id = int(path.rsplit("/", 1)[1])
        source_id = public_id - PUBLIC_ID_OFFSET
        if source_id <= 0 or source_id > 2**63 - 1:
            return 404, b'{"detail":"Notice not found"}', None
        status, raw, _ = fetch(f"/notices/{source_id}")
        if status != 200:
            return status, b'{"detail":"The Solid Cloud notice is unavailable"}', None
        visible = public_item(json.loads(raw))
        if visible is None or visible["id"] != public_id:
            return 404, b'{"detail":"Notice not found"}', None
        return 200, json.dumps(visible, ensure_ascii=False).encode(), None

    page, size = (int(value) for value in re.fullmatch(r"/notices\?page=(\d+)&page_size=(\d+)", path).groups())

    def fetch_page(number):
        status, body, _ = fetch(f"/notices?page={number}&page_size=100")
        if status != 200:
            raise SourceStatus(status)
        return json.loads(body)

    try:
        published = collect_snapshot(fetch_page)["notices"]
    except SourceStatus as error:
        return error.status, b'{"detail":"The Solid Cloud notice list is unavailable"}', None
    published.sort(key=lambda row: (datetime.fromisoformat(row["created_at"]), row["id"]), reverse=True)
    offset = (page - 1) * size
    items = [{**row, "id": PUBLIC_ID_OFFSET + row["id"]} for row in published[offset:offset + size]]
    body = {"items": items, "page": page, "page_size": size, "has_next": offset + size < len(published)}
    return 200, json.dumps(body, ensure_ascii=False).encode(), None


def wait_for_public_dns(host):
    request = Request(
        "https://cloudflare-dns.com/dns-query?" + urlencode({"name": host, "type": "A"}),
        headers={"Accept": "application/dns-json"},
    )
    deadline = monotonic() + 75
    opener = build_opener(NoRedirect())
    while monotonic() < deadline:
        try:
            with opener.open(request, timeout=5) as response:
                answer = json.load(response)
                if answer.get("Status") == 0 and any(row.get("type") == 1 for row in answer.get("Answer", [])):
                    print("Public DNS is visible for the base read route.", flush=True)
                    return
        except (OSError, ValueError):
            pass
        sleep(5)
    print("Public DNS probe is still pending; the registrar will continue checking.", flush=True)


def register(token, host, relay_id, *, standby=False):
    scope = b"festival-standby-register" if standby else b"festival-live-register"
    credential = hmac.new(token.encode(), scope, sha256).hexdigest()
    endpoint = "/api/festival-route?target=standby" if standby else "/api/festival-route"
    data = json.dumps({"host": host, "id": relay_id}).encode()
    request = Request(ORIGIN + endpoint, method="PUT", data=data,
                      headers={"Authorization": "Bearer " + credential, "Content-Type": "application/json"})
    for _ in range(18):
        try:
            with build_opener(NoRedirect()).open(request, timeout=12) as response:
                if response.status == 200:
                    return
        except HTTPError as error:
            try:
                details = json.load(error)
            except (OSError, ValueError):
                details = {}
            stage = details.get("stage")
            observed = details.get("status")
            print(f"Vercel live route preflight: HTTP {error.code}, "
                  f"stage={stage if stage in {'api', 'dns', 'response', 'connection'} else 'unknown'}, "
                  f"upstream={observed if isinstance(observed, int) else 'unknown'}.", flush=True)
            if error.code in (401, 422):
                raise RuntimeError("The live route registrar rejected the request.") from None
        except OSError:
            print("The live route registrar connection did not respond.", flush=True)
        sleep(6)
    raise RuntimeError("The public live route could not be registered.")




def main():
    token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "sync-token").read_text(encoding="ascii").strip()
    relay_id = secrets.token_hex(8)
    known_hosts = Path(__file__).with_name("localhost-run.known_hosts")

    standby = os.environ.get("FESTIVAL_STANDBY") == "1"
    port = 18112 if standby else BASE_PORT
    purpose = "festival-standby-read:" if standby else "festival-live-read:"

    def read(path):
        return read_public(path, lambda incoming: request_upstream(port, incoming))

    writer = None if standby else create_writer(Path(os.environ["STATE_DIRECTORY"]) / "festival-writes.sqlite3",
                                                  BASE_PORT, PUBLIC_ID_OFFSET, PREFIX)
    with read_server(token, relay_id, port, reader=read, purpose=purpose, writer=writer) as server:
        http_thread = Thread(target=server.serve_forever, daemon=True)
        http_thread.start()
        try:
            with public_connection(server.server_port, known_hosts) as events:
                try:
                    host = events.get(timeout=28)
                except Empty:
                    raise RuntimeError("No read-only HTTPS address was issued.") from None
                while host:
                    wait_for_public_dns(host)
                    register(token, host, relay_id, standby=standby)
                    print("Base festival live read route registered.", flush=True)
                    next_host = events.get()
                    while next_host == host:
                        next_host = events.get()
                    host = next_host
        finally:
            server.shutdown()
            http_thread.join(timeout=3)
    raise RuntimeError("The base festival read connection ended.")


if __name__ == "__main__":
    main()
