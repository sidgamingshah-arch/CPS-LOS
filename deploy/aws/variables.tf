variable "region" {
  description = "The AWS region every resource is created in. No default: data residency is the bank's decision."
  type        = string
}

variable "name_prefix" {
  description = "Prefix of every resource name."
  type        = string
  default     = "helix"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.name_prefix))
    error_message = "name_prefix must be 2-21 lower-case letters, digits or hyphens, starting with a letter."
  }
}

variable "availability_zones" {
  description = "The Availability Zones the private subnets span (at least two, N1)."
  type        = list(string)

  validation {
    condition     = length(var.availability_zones) >= 2
    error_message = "At least two Availability Zones are required (N1)."
  }
}

variable "vpc_cidr" {
  description = "The VPC's address range. Task subnets take the first /20s, the load balancer subnets the /24s above them."
  type        = string
  default     = "10.40.0.0/16"
}

variable "client_cidrs" {
  description = "The bank's networks allowed to reach the internal load balancer on 443. Required; never the internet."
  type        = list(string)

  validation {
    condition     = length(var.client_cidrs) > 0 && alltrue([for c in var.client_cidrs : can(cidrhost(c, 0)) && c != "0.0.0.0/0" && c != "::/0"])
    error_message = "client_cidrs must be one or more CIDRs of the bank's own networks; 0.0.0.0/0 and ::/0 are refused."
  }
}

variable "certificate_arn" {
  description = "The ACM certificate of the load balancer's HTTPS listener (both host names)."
  type        = string
}

variable "ui_hostname" {
  description = "The host name the UI is served on (the load balancer's host rule to the frontend)."
  type        = string
}

variable "api_hostname" {
  description = "The host name the gateway is served on (the load balancer's host rule to the gateway)."
  type        = string
}

variable "image_digests" {
  description = "One image per catalogue entry, by digest (S2): <repository>@sha256:<64 hex>. Keyed exactly by services.json."
  type        = map(string)

  validation {
    condition     = alltrue([for k, v in var.image_digests : can(regex("^[^@\\s]+@sha256:[0-9a-f]{64}$", v))])
    error_message = "Every image must be referenced by digest: <repository>@sha256:<64 lower-case hex>. A tag is refused (S2)."
  }
}

variable "secret_arns" {
  description = "Secrets Manager ARN of each secret name the catalogue lists (HELIX_DB_PASSWORD, HELIX_FIELD_KEY, HELIX_AUTH_SECRET, HELIX_TOKENISATION_KEY). Terraform never holds a secret value."
  type        = map(string)

  validation {
    condition     = alltrue([for k, v in var.secret_arns : can(regex("^arn:aws[a-z-]*:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+$", v))])
    error_message = "Every secret must be one Secrets Manager secret's full ARN (no wildcard: the execution role reads exactly these, S8)."
  }
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days (owner question: the bank's retention)."
  type        = number

  validation {
    condition     = contains([90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.log_retention_days)
    error_message = "log_retention_days must be a CloudWatch retention value of at least 90 days."
  }
}

variable "waf_rate_limit" {
  description = "Requests per five minutes from one address before the WAF rate rule blocks it (a high backstop; the gateway's own limits are the limit of record)."
  type        = number
  default     = 20000

  validation {
    condition     = var.waf_rate_limit >= 2000
    error_message = "waf_rate_limit must be at least 2000 requests per five minutes."
  }
}

variable "db_engine_version" {
  description = "RDS for PostgreSQL engine version (16.x, D1)."
  type        = string
  default     = "16.6"

  validation {
    condition     = can(regex("^16\\.", var.db_engine_version))
    error_message = "The database must be PostgreSQL 16 (D1)."
  }
}

variable "db_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.r6g.large"
}

variable "db_allocated_storage" {
  description = "RDS allocated storage in GiB."
  type        = number
  default     = 100
}

variable "cpu_architecture" {
  description = "The tasks' CPU architecture (owner question): X86_64 or ARM64. The images must be built for it."
  type        = string
  default     = "X86_64"

  validation {
    condition     = contains(["X86_64", "ARM64"], var.cpu_architecture)
    error_message = "cpu_architecture must be X86_64 or ARM64."
  }
}
