"""Create only the two dedicated Notice HA trial VMs after verifying quota and plan."""
import json, os, subprocess, sys
from pathlib import Path
import cloud
from notice_cloud import KEY, discover
creds=cloud.credentials()
tf=cloud.ROOT/"terraform"/"notice-ha"
local=cloud.LOCAL/"notice-ha"
rows=cloud.api(creds,"listVirtualMachines").get("virtualmachine",[])
names={x["name"]:x for x in rows}
required={"infra-notices-vm","infra-notices-fo-gateway","infra-notices-fo-api-a","infra-notices-fo-api-b"}
if not required <= names.keys() or any(names[n]["state"]!="Running" for n in required) or any(n.startswith("infra-notices-ha-") for n in names):
 raise SystemExit("Protected inventory or new names not verified")
source=names["infra-notices-vm"]
accounts=cloud.api(creds,"listAccounts",name=source["account"],domainid=source["domainid"]).get("account",[])
owner,=(a for a in accounts if a["name"]==source["account"])
quota={"vmavailable":2,"cpuavailable":2,"memoryavailable":4096,"primarystorageavailable":40,"volumeavailable":2}
if any(float(owner.get(key,0))!=-1 and float(owner.get(key,0))<minimum for key,minimum in quota.items()):
 raise SystemExit("Insufficient quota")
local.mkdir(exist_ok=True)
variables=local/"ha.tfvars.json"
variables.write_text(json.dumps({**discover(),"ssh_public_key_path":KEY.with_suffix(".pub").as_posix()}),encoding="utf-8")
plan=local/"create.tfplan"
env=os.environ.copy()
env.update(CLOUDSTACK_API_URL=creds["url"],CLOUDSTACK_API_KEY=creds["key"],CLOUDSTACK_SECRET_KEY=creds["secret"],TF_INPUT="0",TF_IN_AUTOMATION="1",CHECKPOINT_DISABLE="1")
env.pop("TF_LOG",None)
env.pop("TF_LOG_PATH",None)
def run(*args):
 p=subprocess.run(["terraform",f"-chdir={tf}",*args],env=env,capture_output=True,timeout=250)
 if p.returncode:
  print("Terraform",args[0],"exit",p.returncode,flush=True)
  raise SystemExit(1)
 return p.stdout
run("plan","-input=false","-no-color",f"-var-file={variables}",f"-out={plan}")
data=json.loads(run("show","-json",str(plan)))
actual={i["address"]:(i["change"]["actions"],i["change"]["after"]["name"]) for i in data["resource_changes"]}
expected={f'cloudstack_instance.lab["{r}"]':(["create"],"infra-notices-ha-"+r) for r in ("primary","standby")}
if actual!=expected: raise SystemExit("Plan did not contain precisely two new HA VMs")
print("Plan verified: 2 create, 0 changes, 0 deletes; isolated state.",flush=True)
run("apply","-input=false","-no-color",str(plan))
print("Apply complete.",flush=True)
