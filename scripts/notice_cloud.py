"""Select the service VM inputs and run Terraform with local CloudStack credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys

import cloud


TF = cloud.ROOT / "terraform" / "notice-service"
KEY = cloud.LOCAL / "notice-service_ed25519"
VARIABLES = cloud.LOCAL / "notice-service.tfvars.json"


def discover():
    creds = cloud.credentials()
    zone = next(row for row in cloud.api(creds, "listZones").get("zone", [])
                if row["name"] == "DKU" and row["allocationstate"] == "Enabled")
    offering = next(row for row in cloud.api(creds, "listServiceOfferings").get("serviceoffering", [])
                    if row["name"] == "Small" and row["cpunumber"] == 1 and row["memory"] == 2048)
    template = next(row for row in cloud.api(
        creds, "listTemplates", zoneid=zone["id"], templatefilter="featured"
    ).get("template", []) if row["name"] == "Ubuntu_24.04" and row["isready"]
        and row.get("userdatapolicy") == "ALLOWOVERRIDE")
    network = next(row for row in cloud.api(creds, "listNetworks", zoneid=zone["id"]).get("network", [])
                   if row["name"] == "Shared Network" and row["type"] == "Shared")
    return dict(zone_id=zone["id"], template_id=template["id"],
                service_offering_id=offering["id"], network_id=network["id"])


def prepare():
    selection = discover()
    public_key = KEY.with_suffix(".pub")
    if KEY.is_file() != public_key.is_file():
        raise RuntimeError("The service SSH key pair is incomplete. Restore the matching pair.")
    if not KEY.is_file():
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "infra-notices-vm", "-f", str(KEY)],
            check=True,
        )
    if os.name == "nt":
        command = "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
        sid = subprocess.check_output(["powershell", "-NoProfile", "-Command", command], text=True).strip()
        subprocess.run(
            ["icacls", str(KEY), "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
            check=True, stdout=subprocess.DEVNULL,
        )
    selection["ssh_public_key_path"] = public_key.as_posix()
    VARIABLES.write_text(json.dumps(selection, indent=2) + "\n", encoding="utf-8")
    print("Inputs ready: DKU, Ubuntu 24.04, Small, existing Shared Network.")


def main(argv):
    if not argv:
        raise RuntimeError("Use prepare or pass Terraform subcommand arguments.")
    if argv == ["prepare"]:
        prepare()
        return 0
    cloud.TF = Path(TF)
    return cloud.run_tf(argv)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except StopIteration:
        sys.exit("Required Solid Cloud zone, offering, Ubuntu template or Shared Network is unavailable.")
    except Exception as error:
        sys.exit(f"Service Terraform helper failed: {type(error).__name__}: {error}")
