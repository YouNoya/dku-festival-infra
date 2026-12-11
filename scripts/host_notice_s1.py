"""Manage the hosted Solid Cloud worker and the evaluator trial window."""
import argparse
from datetime import datetime
from hashlib import sha256
import hmac
import ipaddress
import json
from pathlib import Path
import re
import secrets
import shlex
from time import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from deploy_notice_vm import ROOT
from install_notice_review_sync import PROJECT, vercel
from notice_failover import archive
from verify_notice_auto_failover_cloud import with_hosts


ORIGIN = "https://dku-festival-review-2026.vercel.app"
SECRET = ROOT / ".local" / "notice-s1-hosted.token"
ENV = "REVIEW_S1_CONTROL_TOKEN"
HOME = '$HOME/.notice-s1-hosted'
SOURCE = (
    "scripts/notice_s1_worker.py", "scripts/verify_notice_auto_failover_cloud.py",
    "scripts/verify_notice_auto_failover.py", "scripts/cloud.py", "scripts/notice_failover.py",
    "scripts/notice_ha_lab.py", "scripts/deploy_notice_vm.py", "scripts/measure_notice_baseline.py",
    "scripts/notice_cloud.py", "scripts/notice_failover_cloud.py", "scripts/notice_ha_entry.py",
    "notice-api/schema.sql", "deploy/notice-auto.Dockerfile", "scripts/notice_festival_relay.py",
)


def install(bundle, rotate):
    ssh, hosts = with_hosts()
    bundle = bundle.resolve()
    if not bundle.is_relative_to(ROOT / ".local" / "review-site") or not (bundle / "api/s1-control.js").is_file():
        raise RuntimeError("Build an isolated review bundle first.")
    vercel(bundle, ["link", "--yes", "--project", PROJECT])
    if not SECRET.exists() or rotate:
        token = secrets.token_hex(32)
        if rotate:
            vercel(bundle, ["env", "add", ENV, "--environment", "production", "--sensitive", "--yes", "--force"],
                   payload=(token + "\n").encode())
        else:
            vercel(bundle, ["env", "add", ENV, "--environment", "production", "--sensitive", "--yes"],
                   payload=(token + "\n").encode())
        SECRET.write_text(token + "\n", encoding="ascii")
    token = SECRET.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise RuntimeError("Invalid saved worker credential.")

    # This key belongs to the isolated witness and never leaves it.
    ssh("w", f'umask 077; mkdir -p "{HOME}" && chmod 700 "{HOME}" && '
        f'cd "{HOME}" && test -s trial_ed25519 || (cd "{HOME}" && '
        'ssh-keygen -qt ed25519 -N "" -C notice-s1-hosted-witness -f trial_ed25519)')
    ssh("w", f"""set -eu; cd "{HOME}"
umask 077
part=$(mktemp ./localhost-run.XXXXXX)
trap 'rm -f -- "$part"' EXIT
ssh-keyscan -T 8 -t ed25519 localhost.run > "$part" 2>/dev/null
key_fingerprint=$(ssh-keygen -E sha256 -lf "$part" | awk '{{print $2}}' | sort -u)
test "$key_fingerprint" = 'SHA256:pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM'
install -m 600 "$part" localhost-run.known_hosts
""", timeout=20)
    pub = ssh("w", f'cat "{HOME}/trial_ed25519.pub"')
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ notice-s1-hosted-witness", pub):
        raise RuntimeError("Unexpected key metadata.")
    known = []
    for role in ("a", "b"):
        addr = str(ipaddress.IPv4Address(hosts[role]))
        key = ssh(role, "cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub")
        if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", key):
            raise RuntimeError("Unexpected cloud host public key.")
        known.append(addr + " " + key)
        entry = f'from="{hosts["w"]}",restrict {pub}'
        line = shlex.quote(entry)
        ssh(role, "umask 077; touch ~/.ssh/authorized_keys && "
            f"sed -i '/ notice-s1-hosted-witness$/d' ~/.ssh/authorized_keys && "
            f"printf '%s\\n' {line} >> ~/.ssh/authorized_keys")

    files = {name: (ROOT / name).read_bytes() for name in SOURCE}
    files["hosts.json"] = json.dumps(hosts)
    files["known_hosts"] = "\n".join(known) + "\n"
    files["token"] = token + "\n"
    ssh("w", f'umask 077; cd "{HOME}" && tar -xf - --no-same-permissions && chmod 600 token hosts.json known_hosts',
        payload=archive(files), timeout=30)
    vercel(bundle, ["deploy", "--prod", "--yes"], timeout=240)
    print("Vercel control deployed and isolated cloud worker installed.", flush=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def reopen_public(ssh, scenario="failover"):
    if ssh("w", "if systemctl is-active --quiet notice-s1-hosted.service || "
                "systemctl is-active --quiet notice-s1-assessment.service; then printf active; fi") != "active":
        return False
    token = SECRET.read_text(encoding="ascii").strip()
    request = Request(
        ORIGIN + "/api/s1-control",
        data=json.dumps({"op": "open-public", "scenario": scenario}).encode("ascii"), method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            return response.status == 200
    except HTTPError as error:
        if error.code == 409:
            raise RuntimeError("A trial is already queued or running. Wait for it to finish.") from None
        if error.code == 503:
            raise RuntimeError("The current worker window is ending. Arm a new window after it stops.") from None
        raise RuntimeError(f"Public start could not be opened (HTTP {error.code}).") from None


def arm(ssh, minutes):
    if reopen_public(ssh):
        return
    inactive = "! systemctl is-active --quiet notice-s1-hosted.service"
    launch = "sudo -n systemd-run --quiet --unit=notice-s1-hosted --collect --uid=ubuntu --setenv=HOME=/home/ubuntu"
    args = f'/usr/bin/python3 -B "{HOME}/scripts/notice_s1_worker.py" {minutes}'
    # Reserve time for a run already claimed near the end of the invitation window.
    ssh("w", f'{inactive} && {launch} --property=RuntimeMaxSec={minutes * 60 + 600} {args}', timeout=30)
    ready = (
        'set -eu; ref=$(systemctl show -p InvocationID --value notice-s1-hosted.service); '
        'test -n "$ref"; for i in $(seq 1 18); do '
        'sudo -n journalctl --quiet _SYSTEMD_INVOCATION_ID="$ref" --no-pager '
        '| grep -Fq "Hosted S1 worker ready." && exit 0; sleep 1; done; exit 1'
    )
    ssh("w", ready, timeout=25)


def assessment(ssh, until):
    if not time() + 300 <= until <= time() + 31 * 24 * 3600:
        raise ValueError("An assessment window must end between five minutes and 31 days from now.")
    name = "notice-s1-assessment.service"
    unit = f"""[Unit]
Description=Festival evaluator trial worker
Wants=network-online.target
After=network-online.target

[Service]
User=ubuntu
Environment=HOME=/home/ubuntu
ExecStart=/usr/bin/python3 -B /home/ubuntu/.notice-s1-hosted/scripts/notice_s1_worker.py --until {until}
Restart=on-failure
RestartSec=20

[Install]
WantedBy=multi-user.target
"""
    files = {
        "scripts/notice_s1_worker.py": (ROOT / "scripts/notice_s1_worker.py").read_bytes(),
        name: unit,
    }
    install = (
        "set -eu; umask 077; test $(hostname -s) = infra-notices-fo-gateway; "
        "if systemctl is-active --quiet notice-s1-hosted.service || "
        f"systemctl is-active --quiet {name}; then exit 3; fi; "
        f'cd "{HOME}"; test -s token; test -s hosts.json; test -s localhost-run.known_hosts; '
        f"tar -xf - --no-same-permissions; sudo -n systemd-analyze verify {name}; "
        f"sudo -n install -m 644 {name} /etc/systemd/system/{name}; "
        f"sudo -n systemctl daemon-reload; sudo -n systemctl enable --now {name}"
    )
    ssh("w", install, payload=archive(files), timeout=35)
    ready = (
        f'ref=$(systemctl show -p InvocationID --value {name}); '
        'test -n "$ref" || exit 1; for i in $(seq 1 130); do '
        'sudo -n journalctl --quiet _SYSTEMD_INVOCATION_ID="$ref" --no-pager '
        '| grep -Fq "Hosted assessment worker ready." && exit 0; sleep 1; done; exit 1'
    )
    ssh("w", ready, timeout=145)


def invitation(minutes):
    token = SECRET.read_text(encoding="ascii").strip()
    issued = int(time() * 1000)
    expires = issued + minutes * 60_000
    claims = f"{issued}.{expires}.{secrets.token_hex(8)}"
    mac = hmac.new(token.encode(), ("notice-s1-link:" + claims).encode(), sha256).hexdigest()
    return f"{ORIGIN}/demo/live.html#start={claims}.{mac}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    provision = commands.add_parser("install")
    provision.add_argument("bundle", type=Path)
    provision.add_argument("--rotate", action="store_true")
    for action in ("arm", "link"):
        command = commands.add_parser(action)
        command.add_argument("--minutes", type=int, choices=range(5, 121), default=60, metavar="5..120")
    schedule = commands.add_parser("assessment")
    schedule.add_argument("--until", required=True, help="End time in ISO 8601 with a time zone.")
    refill = commands.add_parser("refill")
    refill.add_argument("scenario", choices=("approval", "failover", "growth"))
    args = parser.parse_args()
    if args.action == "install":
        install(args.bundle, args.rotate)
    elif args.action == "arm":
        arm(with_hosts()[0], args.minutes)
        print("Public reviewer runs are ready on the Vercel live page.", flush=True)
    elif args.action == "refill":
        if not reopen_public(with_hosts()[0], args.scenario):
            raise SystemExit("No active assessment worker.")
        print("Public trial availability restored.", flush=True)
    elif args.action == "assessment":
        end = datetime.fromisoformat(args.until)
        if end.utcoffset() is None:
            parser.error("The end time must include a time zone.")
        assessment(with_hosts()[0], int(end.timestamp()))
        print("Assessment worker ready until " + end.isoformat(), flush=True)
    else:
        print(invitation(args.minutes))
