variable "vm_name" {
  description = "Unique name of this disposable pilot VM."
  type        = string

  validation {
    condition     = can(regex("^infra-smoke-[a-z0-9-]+$", var.vm_name))
    error_message = "Use the infra-smoke- prefix for this isolated pilot."
  }
}

variable "zone_id" {
  description = "Existing zone ID obtained from the read-only inventory."
  type        = string
}

variable "template_id" {
  description = "Existing ready Ubuntu template ID."
  type        = string
}

variable "service_offering_id" {
  description = "Existing small service offering ID."
  type        = string
}

variable "network_id" {
  description = "Existing Shared Network ID. This module does not create networks."
  type        = string
}

variable "ssh_public_key_path" {
  description = "Local public SSH key path; private key is never passed to Terraform."
  type        = string
}
