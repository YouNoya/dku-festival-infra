output "vm_id" {
  value       = cloudstack_instance.service.id
  description = "CloudStack ID of the service VM."
  sensitive   = true
}

output "private_ip" {
  value       = cloudstack_instance.service.ip_address
  description = "Private address for SSH through the school VPN."
  sensitive   = true
}
