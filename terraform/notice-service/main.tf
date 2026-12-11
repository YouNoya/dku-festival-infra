resource "cloudstack_instance" "service" {
  name             = var.vm_name
  display_name     = var.vm_name
  zone             = var.zone_id
  template         = var.template_id
  service_offering = var.service_offering_id
  network_id       = var.network_id
  start_vm         = true
  expunge          = true

  user_data = base64encode(templatefile("${path.module}/cloud-init.yaml.tftpl", {
    ssh_public_key = trimspace(file(var.ssh_public_key_path))
    vm_name        = var.vm_name
  }))
}
