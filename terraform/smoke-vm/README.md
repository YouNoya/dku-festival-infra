# Disposable VM pilot

Scope: one Ubuntu VM on an existing Shared Network, public-key SSH login, then Terraform destroy with expunge and explicit root-volume cleanup verification.

No network, public IP, firewall rule, application or agent is created by this module. The generated public key is supplied through cloud-init because the course templates may not apply a CloudStack keypair automatically. Password SSH and root SSH are disabled in this pilot's cloud-init.

Credentials: scripts/Set-CloudCredentials.ps1 saves Windows per-user encrypted local credentials. scripts/cloud.py imports them into the Terraform subprocess only and masks credentials from output. Do not execute Terraform with debug logging.

Values are chosen after live read-only inventory and stored under the ignored .local/ directory. A successful list API call alone does not prove deploy or expunge permissions.

Verification order:
1. Read zones, ready templates, small offerings, shared networks, VM and volume baseline.
2. Generate an ephemeral local SSH key.
3. terraform init, fmt -check and validate.
4. Save and inspect a plan; require exactly cloudstack_instance.pilot create, no other changes.
5. Apply that saved plan, record the pilot's VM and root-volume IDs.
6. SSH through VPN with an isolated known_hosts file; verify Ubuntu and the cloud-init marker.
7. Inspect and apply a destroy plan containing only this pilot.
8. Check Terraform state, the exact VM ID and owned root-volume IDs are absent.

This pilot does not prove full final-assignment readiness: load balancing, security scanning, backup/restore, SLO and agent behavior are later stages.
