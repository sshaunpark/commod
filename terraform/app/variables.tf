variable "aws_region" {
  description = "AWS region for the project infrastructure."
  type        = string
  default     = "us-east-1"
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

variable "project_name" {
  description = "Name for the project's ECR repository and resource tags."
  type        = string
  default     = "commod"
}

variable "github_repository" {
  description = "GitHub owner/repository allowed to publish images."
  type        = string
  default     = "sshaunpark/commod"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use the GitHub owner/repository format."
  }
}

variable "github_owner_id" {
  description = "Immutable numeric ID of the GitHub repository owner."
  type        = string
  default     = "69375497"

  validation {
    condition     = can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "The GitHub owner ID must be numeric."
  }
}

variable "github_repository_id" {
  description = "Immutable numeric GitHub repository ID used in the OIDC subject."
  type        = string
  default     = "1465783944"

  validation {
    condition     = can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "The GitHub repository ID must be numeric."
  }
}
