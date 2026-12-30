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

variable "bucket_name" {
  type = string
  validation {
    condition     = can(regex("^nimbora-site-[0-9]{12}-[0-9a-f]{12}$", var.bucket_name))
    error_message = "Invalid bucket name."
  }
}

variable "price_class" {
  type    = string
  default = "PriceClass_100"
  validation {
    condition     = contains(["PriceClass_100", "PriceClass_200", "PriceClass_All"], var.price_class)
    error_message = "Unsupported price class."
  }
}
