output "nodes" {
  value = {
    for role, node in cloudstack_instance.lab : role => {
      id         = node.id
      private_ip = node.ip_address
    }
  }
  sensitive   = true
  description = "IDs and private VPN addresses of the dedicated PostgreSQL HA lab VMs."
}
