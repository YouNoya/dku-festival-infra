output "vm_id" {
  description = "Pilot VM ID for precise verification and cleanup."
  value       = cloudstack_instance.pilot.id
  sensitive   = true
}

output "vm_ip" {
  description = "Private VM address, only reachable through the appropriate network."
  value       = cloudstack_instance.pilot.ip_address
  sensitive   = true
}
