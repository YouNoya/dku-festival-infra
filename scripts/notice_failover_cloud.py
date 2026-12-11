"""Provision only the three dedicated cloud VMs for the Notice API failover lab."""
import json
from pathlib import Path
import subprocess
import sys

import cloud
from notice_cloud import KEY, discover

TF = cloud.ROOT / "terraform" / "notice-failover"
LOCAL = cloud.LOCAL / "notice-failover"
VAR_FILE = LOCAL / "lab.tfvars.json"
PLAN = LOCAL / "create.tfplan"
ROLES = ("api-a", "api-b", "gateway")
PREFIX = "infra-notices-fo-"


def terraform_json(*args):
    cmd = ["terraform", "-chdir=" + str(TF), *args]
    result = subprocess.run(cmd, capture_output=True, check=True, timeout=45)
    return json.loads(result.stdout)


def nodes():
    values = terraform_json("output", "-json", "nodes")
    if set(values) != set(ROLES) or len({x["id"] for x in values.values()}) != len(ROLES):
        raise RuntimeError("Expected all three distinct lab VMs in the failover Terraform state.")
    return values


def verify_capacity():
    creds = cloud.credentials()
    inventory = cloud.api(creds, "listVirtualMachines").get("virtualmachine", [])
    if any(x["name"].startswith(PREFIX) for x in inventory):
        raise RuntimeError("Lab VM names already exist. Inspect the separate state before creating.")
    services = [x for x in inventory if x["name"] == "infra-notices-vm"]
    if len(services) != 1 or services[0]["state"] != "Running":
        raise RuntimeError("Could not verify the existing service account and VM.")
    service = services[0]
    owners = cloud.api(creds, "listAccounts", name=service["account"], domainid=service["domainid"]).get("account", [])
    owner, = (x for x in owners if x["name"] == service["account"])
    need = {"vmavailable": 3, "cpuavailable": 3, "memoryavailable": 6144,
            "volumeavailable": 3, "primarystorageavailable": 60}
    if any(float(owner.get(k, 0)) not in (-1,) and float(owner.get(k, 0)) < v for k, v in need.items()):
        raise RuntimeError("The current available quota does not cover the failover lab.")


def prepare():
    verify_capacity()
    key = KEY.with_suffix(".pub")
    if not key.is_file():
        raise RuntimeError("The original public SSH key is required.")
    LOCAL.mkdir(parents=True, exist_ok=True)
    selected = {**discover(), "ssh_public_key_path": key.as_posix()}
    VAR_FILE.write_text(json.dumps(selected) + "\n", encoding="utf-8")
    print("Prepared dedicated lab inputs with three Small instances on the Shared Network.")


def verify_plan():
    plan = terraform_json("show", "-json", str(PLAN))
    changes = {item["address"]: item["change"]["actions"] for item in plan["resource_changes"]}
    expected = {f'cloudstack_instance.lab["{role}"]': ["create"] for role in ROLES}
    if changes != expected:
        raise RuntimeError("The plan must create exactly the three lab VMs with no updates or deletes.")
    for item in plan["resource_changes"]:
        if item["change"]["after"]["name"] != PREFIX + item["index"]:
            raise RuntimeError("An unexpected VM name was found in the plan.")
    print(json.dumps({"creates": sorted(changes), "change_count": 0, "delete_count": 0}))


def main():
    cloud.TF = TF
    operation = sys.argv[1] if len(sys.argv) == 2 else ""
    if operation == "prepare":
        prepare()
        return 0
    if operation == "init":
        return cloud.run_tf(["init", "-input=false"])
    if operation == "plan":
        verify_capacity()
        code = cloud.run_tf(["plan", "-input=false", f"-var-file={VAR_FILE}", f"-out={PLAN}", "-no-color"])
        if code == 0:
            verify_plan()
        return code
    if operation == "apply":
        verify_capacity()
        verify_plan()
        return cloud.run_tf(["apply", "-input=false", "-no-color", str(PLAN)])
    raise RuntimeError("Choose prepare, init, plan, or apply.")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        print("Lab Terraform command failed:", type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)

