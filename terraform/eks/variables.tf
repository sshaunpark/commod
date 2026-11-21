variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "aws_account_id" {
  type    = string
  default = "471112859197"
}

variable "project_name" {
  type    = string
  default = "commod"
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version in standard support."
  type        = string
  default     = "1.37"
}

variable "admin_cidr" {
  description = "Your public IPv4 address with /32, allowed to reach the Kubernetes API."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.admin_cidr)) && endswith(var.admin_cidr, "/32")
    error_message = "Use your public IPv4 address followed by /32."
  }
}

variable "admin_user_name" {
  description = "Existing IAM user allowed to manage and inspect Kubernetes resources."
  type        = string
  default     = "commod-admin"
}

variable "storage_size_gib" {
  type    = number
  default = 10

  validation {
    condition     = var.storage_size_gib >= 1 && floor(var.storage_size_gib) == var.storage_size_gib
    error_message = "Storage size must be a positive whole number of GiB."
  }
}
