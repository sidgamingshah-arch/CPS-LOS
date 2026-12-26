# S2: immutable, scanned, KMS-encrypted repositories. The tasks reference images only by digest (var.image_digests).

resource "aws_ecr_repository" "service" {
  for_each = local.services

  name                 = "${var.name_prefix}/${each.key}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.main.arn
  }
}
