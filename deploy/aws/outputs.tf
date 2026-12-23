output "alb_dns_name" {
  description = "The internal load balancer's DNS name (point ui_hostname and api_hostname at it in the bank's DNS)."
  value       = aws_lb.main.dns_name
}

output "db_endpoint" {
  description = "The PostgreSQL endpoint (the one-time database setup step connects here)."
  value       = aws_db_instance.main.address
}

output "db_master_secret_arn" {
  description = "The RDS-managed master password's secret (used once, by the database setup step)."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "dms_bucket" {
  description = "The document store bucket."
  value       = aws_s3_bucket.dms.bucket
}

output "ecr_repositories" {
  description = "Where to push each image before passing its digest in image_digests."
  value       = { for k, r in aws_ecr_repository.service : k => r.repository_url }
}
