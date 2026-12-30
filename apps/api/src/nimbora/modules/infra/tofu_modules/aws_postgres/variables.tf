# All values come from Nimbora: network and service stack outputs and validated choices.

variable "region" {
  type = string
}

variable "stack_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.stack_id))
    error_message = "Invalid stack ID."
  }
}

variable "environment_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.environment_id))
    error_message = "Invalid environment ID."
  }
}

variable "label" {
  type = string
  validation {
    condition     = can(regex("^[a-z0-9-]{1,80}$", var.label))
    error_message = "Invalid label."
  }
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "app_security_group_id" {
  type        = string
  description = "The environment's ECS tasks: the only source allowed to connect."
}

variable "kms_key_id" {
  type        = string
  description = "The connection's key for database passwords (alias ARN or key ID)."
}

variable "instance_class" {
  type = string
  validation {
    condition     = contains(["db.t4g.micro", "db.t4g.small", "db.t4g.medium"], var.instance_class)
    error_message = "Unsupported instance class."
  }
}

variable "storage_gb" {
  type = number
  validation {
    condition     = var.storage_gb >= 20 && var.storage_gb <= 1000
    error_message = "Storage is 20 to 1000 GB."
  }
}

variable "engine_version" {
  type = string
  validation {
    condition     = contains(["16", "17"], var.engine_version)
    error_message = "Unsupported PostgreSQL version."
  }
}
