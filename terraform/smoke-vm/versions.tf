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
