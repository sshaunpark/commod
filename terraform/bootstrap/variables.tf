variable "aws_region" {
  description = "AWS region for this project. IAM users are global."
  type        = string
  default     = "us-east-1"
}

variable "aws_profile" {
  description = "Local AWS CLI profile used to manage the initial administrator login."
  type        = string
  default     = "commod-bootstrap"
}

variable "aws_account_id" {
  description = "Only this AWS account may be managed by this configuration."
  type        = string
  default     = "471112859197"

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "The AWS account ID must contain exactly 12 digits."
  }
}

variable "admin_user_name" {
  description = "IAM user for interactive Terraform work in this AWS account."
  type        = string
  default     = "commod-admin"
}
