"""Verify one synthetic registration reaches the existing Vercel site through the VM timer."""
from datetime import datetime, timezone
import json
import shlex
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from deploy_notice_vm import ROOT, run_remote, ssh_args


PUBLIC_ROOT = "https://dku-festival-review-2026.vercel.app"
PRIVATE_ROOT = "http://127.0.0.1:18080"
TITLE = "[긴급] 축제 셔틀 임시 승차 위치 안내"
TEST_BODY = "과제 시연용 가상 공지입니다. 셔틀 임시 승차 위치는 시연용 중앙광장 안내 데스크 옆입니다."
ID_OFFSET = 1000000


def public_request(path, method="GET", data=None):
    request = Request(PUBLIC_ROOT + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=8) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, None


def main():
    connection = ssh_args()
    run_remote(connection, 'test "$(hostname -s)" = infra-notices-vm && '
               'systemctl is-active --quiet notice-review-sync.timer', capture=True, timeout=20)
    stamp = datetime.now(timezone.utc)
    report = {"started_at_utc": stamp.isoformat(), "verified": False, "timer_active_before": True}
    directory = ROOT / "evidence" / "notice-service-vm" / "review-publication" / stamp.strftime("%Y%m%dT%H%M%S%fZ")
    directory.mkdir(parents=True)
    try:
        assert public_request("/api/publish-notices", "PUT", b'{"notices":[]}')[0] == 401
        assert public_request("/notices", "POST", b"{}")[0] == 405
        status, baseline = public_request("/notices?page=1&page_size=100")
        if status != 200 or any(row["title"] == TITLE for row in baseline["items"]):
            raise RuntimeError("The public baseline is not suitable or this trial already ran.")
        report["before_public_count"] = len(baseline["items"])
        report["before_title_visible"] = False
        report["anonymous_sync_status"] = 401
        report["public_notice_post_status"] = 405

        post = (
            "import sys,json,urllib.request\n"
            f"r=urllib.request.Request({(PRIVATE_ROOT + '/notices')!r},data=sys.stdin.buffer.read(),"
            "headers={'Content-Type':'application/json'},method='POST')\n"
            "with urllib.request.urlopen(r,timeout=8) as s:\n"
            "    print(json.dumps({'status':s.status,'id':json.load(s)['id']}))\n"
        )
        record = {"title": "[공개] " + TITLE, "body": TEST_BODY}
        outcome = json.loads(run_remote(connection, "python3 -c " + shlex.quote(post),
                                       payload=json.dumps(record).encode("utf-8"), capture=True, timeout=20))
        start = monotonic()
        if outcome["status"] != 201 or not isinstance(outcome["id"], int):
            raise RuntimeError("The private Solid Cloud service did not register a test notice.")
        report["source_post_status"] = 201
        report["source_notice_id"] = outcome["id"]
        published_id = outcome["id"] + ID_OFFSET
        detail_path = f"/notices/{published_id}"
        print("Registered on Solid Cloud. Waiting for the timer without triggering any sync command.", flush=True)
        while monotonic() - start < 125:
            try:
                status, notice = public_request(detail_path)
                if status == 200 and notice["id"] == published_id and notice["title"] == TITLE and notice["body"] == TEST_BODY:
                    break
            except (OSError, URLError, ValueError):
                pass
            sleep(3)
        else:
            raise RuntimeError("The Solid Cloud notice did not reach the Vercel site within the trial window.")
        report["seconds_from_post_response_to_observed_public_detail"] = round(monotonic() - start, 3)
        status, page = public_request("/notices?page=1&page_size=100")
        if status != 200 or not any(row["id"] == published_id for row in page["items"]):
            raise RuntimeError("The new notice was missing from the public list.")
        report["public_detail_status"] = 200
        report["public_list_status"] = status
        report["after_public_count"] = len(page["items"])
        report["public_notice_id"] = published_id
        report["publication_marker_removed"] = True
        report["public_detail_matches_source_fixture"] = True
        report["manual_sync_trigger_after_post"] = False
        report["verified"] = True
        print("Vercel public list and detail verified; no manual synchronization was used.", flush=True)
    finally:
        (directory / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print((directory / "verification.json").relative_to(ROOT).as_posix(), flush=True)


if __name__ == "__main__":
    main()
