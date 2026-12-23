# D1-D3, D6: RDS for PostgreSQL 16, Multi-AZ (a synchronous standby in a second AZ: RPO 0 on the loss of an AZ),
# encrypted with the CMK, 35-day backups, never public, the master password managed by RDS in Secrets Manager.
# The C-collation `helix` database, one schema per service and the application role are a documented step
# (docs/DEPLOYMENT-AWS.md §4), not Terraform: no password is ever written here.

resource "aws_db_subnet_group" "main" {
  name       = "${var.name_prefix}-db"
  subnet_ids = [for s in aws_subnet.private : s.id]
}

resource "aws_db_parameter_group" "main" {
  name   = "${var.name_prefix}-postgres16"
  family = "postgres16"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  # The EOD batch takes many keyed advisory locks in one transaction (docs/DEPLOYMENT-HA-DR.md §8).
  parameter {
    name         = "max_locks_per_transaction"
    value        = "256"
    apply_method = "pending-reboot"
  }

  # D6: at least sum(desiredCount x (poolSize + 1)) x 2 (a rolling deploy runs old and new tasks side by side).
  parameter {
    name         = "max_connections"
    value        = "500"
    apply_method = "pending-reboot"
  }
}

resource "aws_db_instance" "main" {
  identifier     = "${var.name_prefix}-db"
  engine         = "postgres"
  engine_version = var.db_engine_version
  instance_class = var.db_instance_class

  allocated_storage = var.db_allocated_storage
  storage_type      = "gp3"
  storage_encrypted = true
  kms_key_id        = aws_kms_key.main.arn

  username                      = "helix_admin"
  manage_master_user_password   = true
  master_user_secret_kms_key_id = aws_kms_key.main.key_id

  db_subnet_group_name   = aws_db_subnet_group.main.name
  parameter_group_name   = aws_db_parameter_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]

  multi_az                   = true
  publicly_accessible        = false
  deletion_protection        = true
  backup_retention_period    = 35
  skip_final_snapshot        = false
  final_snapshot_identifier  = "${var.name_prefix}-db-final"
  copy_tags_to_snapshot      = true
  auto_minor_version_upgrade = true
}
