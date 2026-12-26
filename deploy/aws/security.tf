# N4: one security group per catalogue entry. Ingress only from the groups of the entries that call it, on its own
# port (the modules: exactly their catalogue callers). Egress only to callee groups, the endpoint group, the S3
# prefix list, the database (5432) and the module's file system (2049). No internet-wide CIDR anywhere: a group
# created without egress blocks has AWS's default allow-all egress removed.

resource "aws_security_group" "service" {
  for_each = local.services

  name        = "${var.name_prefix}-${each.key}"
  description = "Helix ${each.key} (${each.value.kind})"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "alb" {
  name        = "${var.name_prefix}-alb"
  description = "Helix internal load balancer"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "endpoints" {
  name        = "${var.name_prefix}-endpoints"
  description = "Helix VPC interface endpoints"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "rds" {
  name        = "${var.name_prefix}-rds"
  description = "Helix PostgreSQL"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "efs" {
  for_each = local.modules

  name        = "${var.name_prefix}-efs-${each.key}"
  description = "Helix ${each.key} store (NFS from that module only)"
  vpc_id      = aws_vpc.main.id
}

# ---- service to service (from the catalogue's *_SERVICE_URLs) ----

resource "aws_vpc_security_group_ingress_rule" "edge" {
  for_each = local.edges

  security_group_id            = aws_security_group.service[each.value.callee].id
  referenced_security_group_id = aws_security_group.service[each.value.caller].id
  ip_protocol                  = "tcp"
  from_port                    = local.services[each.value.callee].port
  to_port                      = local.services[each.value.callee].port
  description                  = "${each.value.caller} calls ${each.value.callee}"
}

resource "aws_vpc_security_group_egress_rule" "edge" {
  for_each = local.edges

  security_group_id            = aws_security_group.service[each.value.caller].id
  referenced_security_group_id = aws_security_group.service[each.value.callee].id
  ip_protocol                  = "tcp"
  from_port                    = local.services[each.value.callee].port
  to_port                      = local.services[each.value.callee].port
  description                  = "${each.value.caller} calls ${each.value.callee}"
}

# ---- the load balancer: 443 from the bank's networks, to the gateway and the UI only ----

resource "aws_vpc_security_group_ingress_rule" "alb_clients" {
  for_each = toset(var.client_cidrs)

  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "the bank's network ${each.value}"
}

resource "aws_vpc_security_group_egress_rule" "alb_targets" {
  for_each = local.behind_alb

  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
  description                  = "to ${each.key}"
}

resource "aws_vpc_security_group_ingress_rule" "from_alb" {
  for_each = local.behind_alb

  security_group_id            = aws_security_group.service[each.key].id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
  description                  = "from the load balancer"
}

# ---- AWS services through the VPC endpoints ----

resource "aws_vpc_security_group_egress_rule" "to_endpoints" {
  for_each = local.services

  security_group_id            = aws_security_group.service[each.key].id
  referenced_security_group_id = aws_security_group.endpoints.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  description                  = "VPC interface endpoints"
}

resource "aws_vpc_security_group_ingress_rule" "endpoints" {
  for_each = local.services

  security_group_id            = aws_security_group.endpoints.id
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  description                  = "from ${each.key}"
}

resource "aws_vpc_security_group_egress_rule" "to_s3" {
  for_each = local.services

  security_group_id = aws_security_group.service[each.key].id
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "S3 through the gateway endpoint (image layers, the document store)"
}

# ---- the database: 5432 from the Java services only ----

resource "aws_vpc_security_group_egress_rule" "to_rds" {
  for_each = local.java

  security_group_id            = aws_security_group.service[each.key].id
  referenced_security_group_id = aws_security_group.rds.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  description                  = "PostgreSQL"
}

resource "aws_vpc_security_group_ingress_rule" "rds" {
  for_each = local.java

  security_group_id            = aws_security_group.rds.id
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  description                  = "from ${each.key}"
}

# ---- each module's file system: NFS from that module only ----

resource "aws_vpc_security_group_egress_rule" "to_efs" {
  for_each = local.modules

  security_group_id            = aws_security_group.service[each.key].id
  referenced_security_group_id = aws_security_group.efs[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
  description                  = "its own store (EFS)"
}

resource "aws_vpc_security_group_ingress_rule" "efs" {
  for_each = local.modules

  security_group_id            = aws_security_group.efs[each.key].id
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
  description                  = "from ${each.key}"
}
