"""Create, rebuild, and remove one isolated copy of the Notice API service VM."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from uuid import uuid4

import cloud
import deploy_notice_vm as service
from measure_notice_baseline import close_tunnel, open_tunnel
from notice_cloud import KEY, discover
import notice_failover as failover


ADDRESS = "cloudstack_instance.service"
PREFIX = "infra-notices-rebuild-"
SOURCE = cloud.ROOT / "terraform" / "notice-service"
SOURCE_FILES = ("main.tf", "variables.tf", "versions.tf", "outputs.tf", "cloud-init.yaml.tftpl")
REQUIRED_QUOTA = {"vmavailable": 1, "cpuavailable": 1, "memoryavailable": 2048,
                  "volumeavailable": 1, "primarystorageavailable": 20}
FIXTURE = {"title": "Terraform rebuild test", "body": "Temporary notice for the rebuild exercise."}


def now():
    return datetime.now(timezone.utc)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_plan(plan, name, delete_id=None):
    changes = plan.get("resource_changes", [])
    require(not plan.get("errored") and plan.get("applyable", True) and len(changes) == 1,
            "Expected exactly one applicable Terraform resource change.")
    item = changes[0]
    operation = "delete" if delete_id else "create"
    change = item["change"]
    require(item["mode"] == "managed" and item["address"] == ADDRESS and change["actions"] == [operation],
            "Unexpected Terraform address or lifecycle action.")
    values = change["before" if delete_id else "after"]
    require(values["name"] == name and values["display_name"] == name and values["expunge"] is True,
            "The plan does not exclusively target the disposable VM.")
    require(not delete_id or values["id"] == delete_id, "Delete plan VM ID does not match trial state.")


class Rebuild:
    def __init__(self, port):
        self.port = port
        self.key = uuid4().hex[:12]
        self.name = PREFIX + self.key
        self.local = cloud.LOCAL / "notice-rebuild" / self.key
        self.config = self.local / "terraform"
        self.variables = self.local / "trial.tfvars.json"
        stamp = now().strftime("%Y%m%dT%H%M%S%fZ")
        self.evidence = cloud.ROOT / "evidence" / "notice-service-vm" / "terraform-rebuild" / stamp
        self.report = {"started_utc": now().isoformat(), "verified": False, "commands": [], "cycles": [],
                       "isolated_state": True, "expected_resources": {"vm": 1, "root_gib": 20}}
        self.creds = None
        self.protected_ids = set()
        self.protected_ips = set()
        self.provisioned = False

    def save(self):
        dest = self.evidence / "verification.json"
        temporary = dest.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(dest)

    def terraform(self, stage, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("TF_")}
        env.update(CLOUDSTACK_API_URL=self.creds["url"], CLOUDSTACK_API_KEY=self.creds["key"],
                   CLOUDSTACK_SECRET_KEY=self.creds["secret"], TF_IN_AUTOMATION="1", TF_INPUT="0",
                   CHECKPOINT_DISABLE="1")
        started = now()
        proc = subprocess.run(["terraform", "-chdir=" + str(self.config), *args],
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        safe_args = [arg.replace(str(self.local), "<trial-local>").replace(str(SOURCE), "<service-source>")
                     for arg in args]
        self.report["commands"].append({
            "stage": stage, "command": ["terraform", "-chdir=<trial-config>", *safe_args],
            "exit_code": proc.returncode, "elapsed_s": round((now() - started).total_seconds(), 3),
        })
        self.save()
        if proc.returncode:
            # The provider may print input values. Keep only a short diagnostic category.
            lower = (proc.stderr + proc.stdout).lower()
            if "permission denied" in lower or "access is denied" in lower:
                self.report["terraform_diagnostic"] = "permission_denied"
            elif "checksum" in lower:
                self.report["terraform_diagnostic"] = "provider_checksum"
            elif "timeout" in lower:
                self.report["terraform_diagnostic"] = "timeout"
        require(proc.returncode == 0, f"Terraform step failed: {stage}.")
        return proc.stdout

    def checked_step(self, stage, action):
        try:
            result = action()
        except Exception:
            self.report["commands"].append({"stage": stage, "exit_code": 1})
            self.save()
            raise
        self.report["commands"].append({"stage": stage, "exit_code": 0})
        self.save()
        return result

    def inventory(self):
        return cloud.api(self.creds, "listVirtualMachines").get("virtualmachine", [])

    def volumes(self, **query):
        return cloud.api(self.creds, "listVolumes", **query).get("volume", [])

    def confirm_protected(self, inventory, original, lab):
        indexes = {row["id"]: row for row in inventory}
        lab_states, original_state = failover.read_cloud_nodes(self.creds, lab)
        require(original_state == "Running" and set(lab_states.values()) == {"Running"},
                "The basic service and all failover VMs must be running.")
        require(indexes[original]["name"] == "infra-notices-vm", "Basic service identity mismatch.")
        require(len({original, *(info["id"] for info in lab.values())}) == 4, "Existing VMs overlap.")
        return {"basic_vm": original_state, "failover_vms": lab_states}

    def read_only_http(self, connection):
        tunnel = open_tunnel(connection, self.port)
        base = f"http://127.0.0.1:{self.port}"
        try:
            service.wait_ready(base, tunnel, seconds=15)
            results = {key: service.request(base, route)[0] for key, route in {
                "live": "/health/live", "ready": "/health/ready", "version": "/version",
                "list": "/notices?page=1&page_size=20",
            }.items()}
            require(set(results.values()) == {200}, "A protected service HTTP check did not return 200.")
            return results
        finally:
            close_tunnel(tunnel)

    def preflight(self):
        self.creds = cloud.credentials()
        base_result = subprocess.run(["terraform", "-chdir=" + str(SOURCE), "output", "-json"],
                                     capture_output=True, check=True, encoding="utf-8")
        original = json.loads(base_result.stdout)
        self.original = original["vm_id"]["value"]
        self.lab = failover.nodes()
        self.protected_ids = {self.original, *(info["id"] for info in self.lab.values())}
        self.protected_ips = {original["private_ip"]["value"], *(info["private_ip"] for info in self.lab.values())}
        rows = self.inventory()
        before = self.confirm_protected(rows, self.original, self.lab)
        service_row = next(info for info in rows if info["id"] == self.original)
        owners = cloud.api(self.creds, "listAccounts", name=service_row["account"],
                           domainid=service_row["domainid"]).get("account", [])
        owner, = (info for info in owners if info["name"] == service_row["account"])
        quota = {key: int(owner[key]) for key in REQUIRED_QUOTA}
        require(all(quota[key] == -1 or quota[key] >= need for key, need in REQUIRED_QUOTA.items()),
                "Not enough quota for the single trial VM and its root volume.")
        require(not any(row["name"] == self.name for row in rows), "Trial VM name is already present.")
        self.report["preflight"] = {"quota_available": quota, "vm_count": len(rows),
                                    "volume_count": len(self.volumes()), **before}
        self.report["preflight"]["basic_http"] = self.read_only_http(service.ssh_args())
        self.report["preflight"]["failover_http"] = self.read_only_http(
            failover.connection("gateway", self.lab))
        self.save()

    def prepare(self):
        self.config.mkdir(parents=True, exist_ok=False)
        copies = {}
        for name in (*SOURCE_FILES, ".terraform.lock.hcl"):
            original = SOURCE / name
            if not original.exists() and name == ".terraform.lock.hcl":
                continue
            copy = self.config / name
            shutil.copyfile(original, copy)
            copies[name] = sha256(copy.read_bytes()).hexdigest()
        key = KEY.with_suffix(".pub")
        require(KEY.is_file() and key.is_file(), "The existing local public-key SSH setup is missing.")
        data = dict(discover(), ssh_public_key_path=key.as_posix(), vm_name=self.name)
        self.variables.write_text(json.dumps(data) + "\n", encoding="utf-8")
        self.report["copied_terraform_sha256"] = copies
        provider_cache = SOURCE / ".terraform" / "providers"
        init = [f"-plugin-dir={provider_cache}"] if provider_cache.is_dir() else []
        self.terraform("init", "init", "-input=false", "-no-color", *init)
        self.terraform("fmt", "fmt", "-check", "-recursive", "-no-color")
        validation = json.loads(self.terraform("validate", "validate", "-json"))
        require(validation["valid"], "The isolated Terraform configuration is invalid.")

    def state_identity(self):
        if not (self.config / "terraform.tfstate").is_file():
            return None
        resources = self.terraform("state-list", "state", "list").split()
        if not resources:
            return None
        require(resources == [ADDRESS], "Expected only the trial VM in the isolated state.")
        outputs = json.loads(self.terraform("state-outputs", "output", "-json"))
        vm_id, ip = (outputs[key]["value"] for key in ("vm_id", "private_ip"))
        require(vm_id not in self.protected_ids and ip not in self.protected_ips
                and ipaddress.ip_address(ip).is_private,
                "Trial state points to an existing environment or a non-private target.")
        return vm_id, ip

    def trial_vm(self):
        identity = self.state_identity()
        require(identity is not None, "Trial state has no VM.")
        vm_id, ip = identity
        matches = [row for row in self.inventory() if row["id"] == vm_id]
        require(len(matches) == 1 and matches[0]["name"] == self.name
                and any(nic.get("ipaddress") == ip for nic in matches[0].get("nic", [])),
                "Solid Cloud VM identity does not match the trial name and state.")
        return matches[0]

    def root_volumes(self, vm_id):
        return [row for row in self.volumes(virtualmachineid=vm_id)
                if row.get("virtualmachineid") == vm_id and row.get("type") == "ROOT"]

    def lifecycle(self, stage, *, vm_id=None):
        operation = "delete" if vm_id else "create"
        plan = self.local / (stage + ".tfplan")
        args = ["plan", "-input=false", "-no-color", f"-var-file={self.variables}", f"-out={plan}"]
        if vm_id:
            args.append("-destroy")
        else:
            require(self.state_identity() is None and not any(
                row["name"] == self.name for row in self.inventory()), "The trial VM or state is already present.")
        self.terraform(stage + "-plan", *args)
        check_plan(json.loads(self.terraform(stage + "-plan-review", "show", "-json", str(plan))),
                   self.name, vm_id)
        self.report["commands"][-1].update(action=operation, creates=int(not vm_id),
                                            updates=0, deletes=int(bool(vm_id)), only_trial_vm=True)
        self.save()
        self.terraform(stage + "-apply", "apply", "-input=false", "-no-color", str(plan))

    def create_verify(self, stage):
        record = {"stage": stage}
        self.report["cycles"].append(record)
        self.provisioned = True
        self.lifecycle(stage)
        vm = self.trial_vm()
        roots = self.root_volumes(vm["id"])
        require(vm["state"] == "Running" and len(roots) == 1, "Expected one running VM and one root volume.")
        record.update(running=True, root_volumes=len(roots))
        hosts = self.local / "known_hosts"
        ssh = service.ssh_args(trust_new_host=True, tf=self.config, known_hosts=hosts)
        self.checked_step(stage + "-ssh", lambda: service.wait_ssh(ssh))
        hostname = service.run_remote(ssh, "hostname -s", capture=True).strip()
        require(hostname == self.name, "The SSH guest hostname is not the disposable VM.")
        record["ssh_guest_identity_match"] = True
        # The existing deploy procedure waits for cloud-init before copying any files.
        self.checked_step(stage + "-cloud-init", lambda: service.run_remote(
            ssh, "sudo -n cloud-init status --wait", timeout=180, capture=True))
        record["cloud_init_completed"] = True
        self.checked_step(stage + "-deploy", lambda: service.deploy(ssh))
        strict = service.ssh_args(tf=self.config, known_hosts=hosts)
        result = self.checked_step(stage + "-api-verify", lambda: service.verify(strict, self.port, fixture=FIXTURE))
        record["api"] = {key: result[key] for key in (
            "app_version", "db_pool_size", "version_status", "create_status", "list_status", "detail_status",
            "list_and_detail_match", "live_status", "ready_status", "db_host_ports", "persisted_after_api_restart")}
        record["request_id_matches_log"] = True
        self.save()
        return vm["id"], roots[0]["id"]

    def destroy(self, stage):
        vm = self.trial_vm()
        vm_id = vm["id"]
        volume_ids = {volume["id"] for volume in self.root_volumes(vm_id)}
        self.lifecycle(stage, vm_id=vm_id)
        require(self.state_identity() is None, "Trial state still contains managed resources after delete.")
        deadline = time.monotonic() + 45
        while True:
            rows = self.inventory()
            destroyed = cloud.api(self.creds, "listVirtualMachines", state="Destroyed").get("virtualmachine", [])
            volumes = self.volumes()
            vm_present = any(row["id"] == vm_id or row["name"] == self.name for row in [*rows, *destroyed])
            own_volumes = [row for row in volumes if row.get("virtualmachineid") == vm_id or row["id"] in volume_ids]
            if not vm_present and not own_volumes:
                break
            require(time.monotonic() < deadline, "CloudStack still reports a trial VM or root volume after deletion.")
            time.sleep(2)
        self.report[stage] = {"state_resource_count": 0, "trial_vm_remaining": 0, "trial_root_remaining": 0,
                              "account_vm_count": len(rows), "account_volume_count": len(volumes)}
        self.save()

    def run(self):
        self.evidence.mkdir(parents=True, exist_ok=False)
        print(f"Evidence: {self.evidence.relative_to(cloud.ROOT)}", flush=True)
        stage = "preflight"
        try:
            self.checked_step(stage, self.preflight)
            stage = "prepare"
            self.prepare()
            stage = "initial-create"
            print("Creating and checking the initial disposable VM.", flush=True)
            first = self.create_verify(stage)
            stage = "initial-delete"
            self.destroy(stage)
            stage = "recreate"
            print("Recreating and checking the disposable VM from the same configuration.", flush=True)
            second = self.create_verify(stage)
            self.report["identity_comparison"] = {"same_vm": first[0] == second[0],
                                                  "same_root_volume": first[1] == second[1]}
            require(all(a != b for a, b in zip(first, second)), "The recreated VM and root must have new IDs.")
            stage = "final-delete"
            self.destroy(stage)
            stage = "protected-read-only"
            final = self.confirm_protected(self.inventory(), self.original, self.lab)
            final["basic_http"] = self.read_only_http(service.ssh_args())
            final["failover_http"] = self.read_only_http(failover.connection("gateway", self.lab))
            self.report["final_protected"] = final
            self.report["verified"] = True
            return 0
        except (Exception, KeyboardInterrupt) as error:
            self.report["failure"] = {"stage": stage, "type": type(error).__name__}
            print(f"Stopped at {stage}: {type(error).__name__}. See masked evidence.", file=sys.stderr)
            if self.provisioned and stage != "final-delete":
                try:
                    if self.state_identity() is not None:
                        self.destroy("failure-cleanup")
                    self.report["trial_name_still_present"] = any(
                        row["name"] == self.name for row in self.inventory())
                except Exception as cleanup_error:
                    self.report["cleanup_error"] = type(cleanup_error).__name__
            return 1
        finally:
            self.report["finished_utc"] = now().isoformat()
            self.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18096, help="Unused PC loopback port")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be in 1024..65535")
    sys.exit(Rebuild(args.port).run())


if __name__ == "__main__":
    main()
