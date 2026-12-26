# D4: the document store. Versioned, SSE-KMS with the CMK and a bucket key, every public access block on, TLS only,
# every object request (any s3:* action on <bucket>/*) only through the VPC's S3 endpoint, never force-destroyed, and
# NO lifecycle configuration at all: retention is G3's governed sweep, never a bucket rule. Bucket-level actions
# (listing, configuration) are not tied to the endpoint: the deploying principal manages the bucket from outside the
# VPC (Terraform reads a bucket with HeadBucket, which is s3:ListBucket), and no task role holds a bucket-level
# permission. Each service's task role reaches only its own <service>/ prefix (iam.tf).

resource "aws_s3_bucket" "dms" {
  bucket        = local.dms_bucket
  force_destroy = false
}

resource "aws_s3_bucket_ownership_controls" "dms" {
  bucket = aws_s3_bucket.dms.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "dms" {
  bucket = aws_s3_bucket.dms.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "dms" {
  bucket = aws_s3_bucket.dms.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.main.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "dms" {
  bucket = aws_s3_bucket.dms.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "dms" {
  bucket = aws_s3_bucket.dms.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.dms.arn, "${aws_s3_bucket.dms.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "DenyOutsideTheVpcEndpoint"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = ["${aws_s3_bucket.dms.arn}/*"]
        Condition = { StringNotEquals = { "aws:SourceVpce" = aws_vpc_endpoint.s3.id } }
      }
    ]
  })
}
