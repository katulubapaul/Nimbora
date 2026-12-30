variable "region" {
  type = string
  validation {
    condition     = can(regex("^[a-z]{2}(-gov)?-[a-z]+-[0-9]$", var.region))
    error_message = "Invalid region."
  }
}

variable "stack_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.stack_id))
    error_message = "Invalid stack ID."
  }
}

variable "cidr_block" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.cidr_block)) && tonumber(split("/", var.cidr_block)[1]) >= 16 && tonumber(split("/", var.cidr_block)[1]) <= 20
    error_message = "Use a /16 to /20 network."
  }
}

variable "load_balancer" {
  type        = bool
  default     = false
  description = "Internet-facing load balancer and ECS cluster for apps (Phase 4c)."
}

variable "https" {
  type        = bool
  default     = false
  description = "HTTPS listener (443) and HTTP-to-HTTPS redirect (80) for custom domains (Phase 5b)."
}
