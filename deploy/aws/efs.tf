# D5: each built-in module's own store. One encrypted file system per module (its NFS reachable from that module's
# group only), backed up, a mount target in every AZ, one access point (uid / gid 1000, root /data).

resource "aws_efs_file_system" "module" {
  for_each = local.modules

  creation_token = "${var.name_prefix}-${each.key}"
  encrypted      = true
  kms_key_id     = aws_kms_key.main.arn

  tags = { Name = "${var.name_prefix}-${each.key}" }
}

resource "aws_efs_backup_policy" "module" {
  for_each = local.modules

  file_system_id = aws_efs_file_system.module[each.key].id

  backup_policy {
    status = "ENABLED"
  }
}

resource "aws_efs_mount_target" "module" {
  for_each = { for pair in setproduct(keys(local.modules), var.availability_zones) : "${pair[0]}|${pair[1]}" => { module = pair[0], az = pair[1] } }

  file_system_id  = aws_efs_file_system.module[each.value.module].id
  subnet_id       = aws_subnet.private[each.value.az].id
  security_groups = [aws_security_group.efs[each.value.module].id]
}

resource "aws_efs_access_point" "module" {
  for_each = local.modules

  file_system_id = aws_efs_file_system.module[each.key].id

  posix_user {
    uid = 1000
    gid = 1000
  }

  root_directory {
    path = "/data"

    creation_info {
      owner_uid   = 1000
      owner_gid   = 1000
      permissions = "0700"
    }
  }
}

# Only that module's task role may mount its file system, and only over TLS through its access point.
resource "aws_efs_file_system_policy" "module" {
  for_each = local.modules

  file_system_id = aws_efs_file_system.module[each.key].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "ModuleTaskRoleMounts"
        Effect    = "Allow"
        Principal = { AWS = aws_iam_role.task[each.key].arn }
        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource  = aws_efs_file_system.module[each.key].arn
        Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.module[each.key].arn } }
      },
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = { AWS = "*" }
        Action    = "*"
        Resource  = aws_efs_file_system.module[each.key].arn
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      }
    ]
  })
}
