"""Publish explicitly marked Solid Cloud notices to the Vercel review site."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


SOURCE = "http://127.0.0.1:18080/notices"
DESTINATION = "https://dku-festival-review-2026.vercel.app/api/publish-notices"
PREFIX = "[공개]"
MAX_PAGES = 10
MAX_NOTICES = 100
MAX_BYTES = 256 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def call(request, limit):
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError("Response exceeds the size limit")
        return json.loads(body)


def read_source(page):
    return call(Request(f"{SOURCE}?page={page}&page_size=100"), 4 * 1024 * 1024)


def collect_snapshot(read_page):
    published = []
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        result = read_page(page)
        for item in result["items"]:
            notice_id = item["id"]
            if notice_id in seen:
                raise ValueError("Notice list changed while it was being read")
            seen.add(notice_id)
            title = item["title"]
            if title.startswith(PREFIX):
                public_title = title[len(PREFIX):].strip()
                if not public_title:
                    raise ValueError("Public announcement needs a title")
                published.append({"id": notice_id, "title": public_title, "body": item["body"],
                                  "created_at": item["created_at"]})
                if len(published) > MAX_NOTICES:
                    raise ValueError("Too many public notices")
        if result["has_next"] is False:
            return {"notices": sorted(published, key=lambda row: row["id"])}
        if result["has_next"] is not True or not result["items"]:
            raise ValueError("Invalid notice pagination")
    raise ValueError("Source extends past the scan limit")


def publish_if_changed(snapshot, state, send):
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("Public snapshot exceeds the size limit")
    digest = sha256(payload).hexdigest()
    if state.exists() and state.read_text(encoding="ascii").strip() == digest:
        return False
    send(payload)
    temporary = state.with_suffix(".tmp")
    temporary.write_text(digest + "\n", encoding="ascii")
    temporary.replace(state)
    return True


def transmit(payload):
    credentials_dir = Path(os.environ["CREDENTIALS_DIRECTORY"])
    token = (credentials_dir / "sync-token").read_text(encoding="ascii").strip()
    request = Request(
        DESTINATION, data=payload, method="PUT",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    result = call(request, 8192)
    if result.get("count") != len(json.loads(payload)["notices"]):
        raise ValueError("Destination did not confirm the snapshot")


def main():
    try:
        snapshot = collect_snapshot(read_source)
        state = Path(os.environ["STATE_DIRECTORY"]) / "snapshot.sha256"
        if publish_if_changed(snapshot, state, transmit):
            print(f"Published notices: {len(snapshot['notices'])}")
    except (KeyError, OSError, TypeError, ValueError, URLError) as error:
        print(f"Notice publication failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
