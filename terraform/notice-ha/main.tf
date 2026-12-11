terraform {
  required_version = ">= 1.6.0, < 2.0.0"

  required_providers {
    cloudstack = {
      source  = "cloudstack/cloudstack"
      version = "= 0.5.0"
    }
  }
}

provider "cloudstack" {
  timeout = 600
}

locals {
  roles = toset(["primary", "standby"])
}

resource "cloudstack_instance" "lab" {
  for_each = local.roles

  name             = "infra-notices-ha-${each.key}"
  display_name     = "infra-notices-ha-${each.key}"
  zone             = var.zone_id
  template         = var.template_id
  service_offering = var.service_offering_id
  network_id       = var.network_id
  start_vm         = true
  expunge          = true

  user_data = base64encode(templatefile("${path.module}/cloud-init.yaml.tftpl", {
    hostname       = "infra-notices-ha-${each.key}"
    ssh_public_key = trimspace(file(var.ssh_public_key_path))
  }))
}
