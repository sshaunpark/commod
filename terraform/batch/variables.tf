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

variable "max_vcpus" {
  description = "Total Batch compute capacity; each dummy job requests one vCPU."
  type        = number
  default     = 30

  validation {
    condition     = var.max_vcpus >= 1 && floor(var.max_vcpus) == var.max_vcpus
    error_message = "max_vcpus must be a positive integer."
  }
}
