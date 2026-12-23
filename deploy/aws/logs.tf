# D7: one KMS-encrypted log group per catalogue entry, retention from a validated variable (owner question).

resource "aws_cloudwatch_log_group" "service" {
  for_each = local.services

  name              = "/${var.name_prefix}/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}

# WAF logs: the name must start with aws-waf-logs-. The authorization header and cookies are redacted (waf.tf).
resource "aws_cloudwatch_log_group" "waf" {
  name              = "aws-waf-logs-${var.name_prefix}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}
