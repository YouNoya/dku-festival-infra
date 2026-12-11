variable "zone_id" {
  type        = string
  description = "ID of the existing DKU zone."
}

variable "template_id" {
  type        = string
  description = "ID of the approved Ubuntu 24.04 template."
}

variable "service_offering_id" {
  type        = string
  description = "ID of the Small compute offering."
}

variable "network_id" {
  type        = string
  description = "ID of the existing VPN-reachable Shared Network."
}

variable "ssh_public_key_path" {
  type        = string
  description = "Local path of the provisioner's public SSH key."
}
