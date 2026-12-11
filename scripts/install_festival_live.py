"""Install the base festival connection on the existing service VM."""
import json
import shlex
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from deploy_notice_vm import ROOT, run_remote, ssh_args
from host_notice_s1 import ORIGIN
from notice_failover import archive


SOURCE = {
    "serve_festival_public.py": "scripts/serve_festival_public.py",
    "notice_festival_relay.py": "scripts/notice_festival_relay.py",
    "festival_notice_write.py": "scripts/festival_notice_write.py",
    "notice_review_publish.py": "scripts/notice_review_publish.py",
    "notice-festival-live.service": "deploy/notice-festival-live.service",
}


def install(connection):
    files = {name: (ROOT / relative).read_bytes() for name, relative in SOURCE.items()}
    prepare = """
set -eu
umask 077
test "$(hostname -s)" = infra-notices-vm
test "$(uname -m)" = x86_64
sudo -n test -s /etc/notice-review-sync/token
stage=$(mktemp -d)
trap 'rm -f -- "$stage/serve_festival_public.py" "$stage/notice_festival_relay.py" "$stage/festival_notice_write.py" "$stage/notice_review_publish.py" "$stage/notice-festival-live.service" "$stage/localhost-run.known_hosts"; rmdir -- "$stage"' EXIT
tar -xf - -C "$stage"
node_root=/usr/local/lib/notice-festival-live
sudo -n install -d -m 755 "$node_root"
ssh-keyscan -T 8 -t ed25519 localhost.run > "$stage/localhost-run.known_hosts" 2>/dev/null
fingerprint=$(ssh-keygen -E sha256 -lf "$stage/localhost-run.known_hosts" | awk '{print $2}' | sort -u)
test "$fingerprint" = 'SHA256:pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM'
sudo -n install -m 644 "$stage/localhost-run.known_hosts" "$node_root/localhost-run.known_hosts"
sudo -n rm -f -- "$node_root/cloudflared"
for code in serve_festival_public.py notice_festival_relay.py notice_review_publish.py festival_notice_write.py; do
    sudo -n install -m 644 "$stage/$code" "$node_root/$code"
done
sudo -n install -m 644 "$stage/notice-festival-live.service" /etc/systemd/system/notice-festival-live.service
sudo -n systemd-analyze verify /etc/systemd/system/notice-festival-live.service
sudo -n systemctl daemon-reload
sudo -n systemctl enable notice-festival-live.service
sudo -n systemctl restart notice-festival-live.service
"""
    run_remote(connection, "bash -c " + shlex.quote(prepare), payload=archive(files), capture=True, timeout=130)


def verify(connection):
    deadline = monotonic() + 245
    while monotonic() < deadline:
        try:
            with urlopen(ORIGIN + "/notices?page=1&page_size=20", timeout=10) as response:
                if response.status == 200 and response.headers.get("X-Notice-Source") == "solid-cloud-live":
                    count = len(json.load(response)["items"])
                    run_remote(connection, "systemctl is-active --quiet notice-festival-live.service",
                               capture=True, timeout=15)
                    print(f"Direct Solid Cloud reads are active. Published notices: {count}.", flush=True)
                    return
        except (OSError, URLError, ValueError):
            pass
        sleep(3)
    raise RuntimeError("The deployed Vercel site did not confirm the base Solid Cloud read route.")


if __name__ == "__main__":
    ssh = ssh_args()
    install(ssh)
    verify(ssh)
