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

# Custom domains (Phase 5b). Empty: the environment has none.
variable "hostnames" {
  type    = list(string)
  default = []
  validation {
    condition     = length(var.hostnames) <= 5 && alltrue([for h in var.hostnames : can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", h))])
    error_message = "Up to 5 lowercase host names."
  }
}

variable "certificate_arn" {
  type    = string
  default = ""
  validation {
    condition     = var.certificate_arn == "" || can(regex("^arn:aws[a-z-]*:acm:[a-z0-9-]+:[0-9]{12}:certificate/[0-9a-f-]+$", var.certificate_arn))
    error_message = "Invalid certificate ARN."
  }
}

variable "https_listener_arn" {
  type    = string
  default = ""
}

variable "rule_priority" {
  type    = number
  default = 1
  validation {
    condition     = var.rule_priority >= 1 && var.rule_priority <= 999
    error_message = "Rule priorities are 1-999."
  }
}
