variable "zone_id" {
  type        = string
  description = "ID of the existing DKU zone."
}

variable "template_id" {
  type        = string
  description = "ID of the ready Ubuntu 24.04 template."
}

variable "service_offering_id" {
  type        = string
  description = "ID of the Small compute offering."
}

variable "network_id" {
  type        = string
  description = "ID of the existing Shared Network."
}

variable "ssh_public_key_path" {
  type        = string
  description = "Path to the local public SSH key for the service VM."
}

variable "vm_name" {
  type        = string
  description = "Name and guest hostname of the Notice API VM."
  default     = "infra-notices-vm"

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$", var.vm_name))
    error_message = "The VM name must be a lowercase DNS label starting with a letter."
  }
}
