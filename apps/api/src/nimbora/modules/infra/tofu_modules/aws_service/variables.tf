# All values come from Nimbora: the network stack's outputs, validated names, and a port it
# allocated. Nothing here is free text from users.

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
  type        = string
  description = "project-environment, for tags and descriptions only."
  validation {
    condition     = can(regex("^[a-z0-9-]{1,80}$", var.label))
    error_message = "Invalid label."
  }
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "load_balancer_arn" {
  type = string
}

variable "load_balancer_security_group_id" {
  type = string
}

variable "cluster_arn" {
  type = string
}

variable "execution_role_arn" {
  type = string
}

variable "listener_port" {
  type = number
  validation {
    condition     = var.listener_port >= 10001 && var.listener_port <= 10999
    error_message = "Listener ports are 10001-10999."
  }
}
