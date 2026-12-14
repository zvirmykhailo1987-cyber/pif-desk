# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir

variable "name" {
  description = "Name of every resource"
  type        = string
  default     = "pif-desk"
}

variable "region" {
  description = "AWS region (Milan by default)"
  type        = string
  default     = "eu-south-1"
}

variable "image" {
  description = "Container image with an immutable tag, e.g. <account>.dkr.ecr.eu-south-1.amazonaws.com/pif-desk:0.1.0"
  type        = string
  validation {
    condition     = can(regex(":[A-Za-z0-9._-]+$", var.image)) && !endswith(var.image, ":latest")
    error_message = "Use an explicit, immutable tag (not :latest)."
  }
}

variable "cpu" {
  description = "Fargate CPU units"
  type        = number
  default     = 512
}

variable "memory" {
  description = "Fargate memory (MiB)"
  type        = number
  default     = 1024
}

variable "desired_count" {
  description = "Tasks. Demo workspaces live in each task's own SQLite file: keep 1, or add sticky sessions"
  type        = number
  default     = 1
}

variable "allowed_cidrs" {
  description = "Who may reach the load balancer"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS; empty serves plain HTTP (local trials only)"
  type        = string
  default     = ""
}
