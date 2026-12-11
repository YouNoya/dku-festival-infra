"""Connect the existing evaluation deployment and install its dedicated VM publisher."""
import argparse
from io import BytesIO
from pathlib import Path
import shlex
from secrets import token_hex
import subprocess
import tarfile
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from deploy_notice_vm import ROOT, run_remote, ssh_args
from notice_review_publish import DESTINATION


PROJECT = "dku-festival-review-2026"
SCOPE = "infra-assignment"
SECRET_NAME = "REVIEW_NOTICE_SYNC_TOKEN"
FILE_NAMES = {
    "notice-review-publish.py": ROOT / "scripts/notice_review_publish.py",
    "notice-review-sync.service": ROOT / "deploy/notice-review-sync.service",
    "notice-review-sync.timer": ROOT / "deploy/notice-review-sync.timer",
}

PREPARE_VM = r"""
set -eu
umask 077
stage=$(mktemp -d)
trap 'rm -f -- "$stage"/notice-review-publish.py "$stage"/notice-review-sync.service "$stage"/notice-review-sync.timer "$stage"/sync-token; rmdir -- "$stage"' EXIT
tar -xf - -C "$stage"
sudo -n test ! -e /etc/notice-review-sync/token
sudo -n install -d -m 700 /etc/notice-review-sync
sudo -n install -d -m 755 /usr/local/libexec
sudo -n install -m 600 "$stage/sync-token" /etc/notice-review-sync/token
sudo -n install -m 644 "$stage/notice-review-publish.py" /usr/local/libexec/notice-review-publish.py
sudo -n install -m 644 "$stage/notice-review-sync.service" /etc/systemd/system/notice-review-sync.service
sudo -n install -m 644 "$stage/notice-review-sync.timer" /etc/systemd/system/notice-review-sync.timer
sudo -n systemd-analyze verify /etc/systemd/system/notice-review-sync.service /etc/systemd/system/notice-review-sync.timer
sudo -n systemctl daemon-reload
"""


def vercel(bundle, args, payload=None, timeout=160):
    result = subprocess.run(["vercel.cmd", *args, "--cwd", str(bundle), "--scope", SCOPE],
                            input=payload, capture_output=True, timeout=timeout)
    if result.returncode:
        tail = (result.stderr or result.stdout).decode("utf-8", errors="replace")
        # Never expose responses or input from a credential operation.
        detail = "" if args[0] == "env" else " | " + tail[-1250:].strip()
        raise RuntimeError(f"Vercel {args[0]} exited {result.returncode}{detail}")


def package(token):
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        sources = {name: path.read_bytes() for name, path in FILE_NAMES.items()}
        sources["sync-token"] = (token + "\n").encode("ascii")
        for name, value in sources.items():
            info = tarfile.TarInfo(name)
            info.size = len(value)
            info.mode = 0o600
            archive.addfile(info, BytesIO(value))
    return output.getvalue()


def public_status():
    req = Request(DESTINATION, method="PUT", data=b'{"notices":[]}',
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=8) as response:
            return response.status
    except HTTPError as error:
        return error.code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    arguments = parser.parse_args()
    bundle = arguments.bundle.resolve()
    parent = (ROOT / ".local/review-site").resolve()
    if not bundle.is_relative_to(parent) or not (bundle / "api/publish-notices.js").is_file():
        raise RuntimeError("Use the isolated output from build_review_site.py.")
    connection = ssh_args()
    guard = "test \"$(hostname -s)\" = infra-notices-vm && sudo -n test ! -e /etc/notice-review-sync/token"
    run_remote(connection, guard, capture=True, timeout=20)
    vercel(bundle, ["link", "--yes", "--project", PROJECT])

    secret = token_hex(32)
    vercel(bundle, ["env", "add", SECRET_NAME, "--environment", "production", "--sensitive", "--yes"],
           payload=(secret + "\n").encode("ascii"))
    print("Publisher credential configured as a Vercel production Secret.", flush=True)
    run_remote(connection, "bash -c " + shlex.quote(PREPARE_VM),
               payload=package(secret), capture=True, timeout=45)
    print("Solid Cloud publisher and timer staged.", flush=True)
    vercel(bundle, ["deploy", "--prod", "--yes"], timeout=210)

    deadline = monotonic() + 30
    while monotonic() < deadline:
        if public_status() == 401:
            break
        sleep(1)
    else:
        raise RuntimeError("The production publication endpoint did not reject unsigned input.")
    run_remote(connection, "sudo -n systemctl enable --now notice-review-sync.timer && "
               "systemctl is-active notice-review-sync.timer", capture=True, timeout=25)
    print("Vercel deployment verified and Solid Cloud publication timer enabled.", flush=True)


if __name__ == "__main__":
    main()
