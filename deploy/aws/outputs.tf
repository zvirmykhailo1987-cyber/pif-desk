# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir

output "url" {
  description = "Address of the console"
  value       = "${local.https ? "https" : "http"}://${aws_lb.app.dns_name}"
}

output "documents_bucket" {
  description = "Bucket for the fetched EU documents and the derived slice"
  value       = aws_s3_bucket.documents.bucket
}

output "repository_url" {
  description = "Push the image here"
  value       = aws_ecr_repository.app.repository_url
}
