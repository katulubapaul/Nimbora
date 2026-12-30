# PostgreSQL on RDS for one environment. Private subnets only; only the environment's app tasks
# can connect. AWS generates and keeps the password in Secrets Manager (manage_master_user_password),
# so it never passes through Nimbora or OpenTofu state.

locals {
  name = "nimbora-${substr(var.environment_id, 0, 12)}"
}

resource "aws_security_group" "db" {
  name        = "${local.name}-db"
  description = "Nimbora database ${var.label}: PostgreSQL from the app only."
  vpc_id      = var.vpc_id
  tags        = { nimbora-environment = var.label }
}

resource "aws_vpc_security_group_ingress_rule" "from_app" {
  security_group_id            = aws_security_group.db.id
  description                  = "PostgreSQL from the environment's app tasks"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = var.app_security_group_id
}

resource "aws_db_subnet_group" "db" {
  name       = local.name
  subnet_ids = var.private_subnet_ids
  tags       = { nimbora-environment = var.label }
}

resource "aws_db_instance" "db" {
  identifier     = local.name
  engine         = "postgres"
  engine_version = var.engine_version
  instance_class = var.instance_class

  allocated_storage     = var.storage_gb
  max_allocated_storage = var.storage_gb * 2
  storage_type          = "gp3"
  storage_encrypted     = true

  db_name                       = "app"
  username                      = "app"
  manage_master_user_password   = true
  master_user_secret_kms_key_id = var.kms_key_id

  db_subnet_group_name   = aws_db_subnet_group.db.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = false
  multi_az               = false

  backup_retention_period    = 7
  copy_tags_to_snapshot      = true
  auto_minor_version_upgrade = true
  apply_immediately          = false

  # Destroying the database (after typed confirmation and approval) keeps a final snapshot.
  deletion_protection       = false
  skip_final_snapshot       = false
  final_snapshot_identifier = "${local.name}-final-${var.stack_id}"

  tags = { nimbora-environment = var.label }

  lifecycle {
    ignore_changes = [final_snapshot_identifier]
  }
}
