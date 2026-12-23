# N1-N3: one VPC, private subnets only, no route to the internet, VPC endpoints for everything the tasks use.

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.name_prefix}-vpc" }
}

# Task subnets, one per Availability Zone.
resource "aws_subnet" "private" {
  for_each = { for i, az in var.availability_zones : az => i }

  vpc_id                  = aws_vpc.main.id
  availability_zone       = each.key
  cidr_block              = local.private_subnet_cidrs[each.value]
  map_public_ip_on_launch = false

  tags = { Name = "${var.name_prefix}-private-${each.key}" }
}

# Dedicated load balancer subnets (their CIDRs are the gateway's trusted proxies, F3).
resource "aws_subnet" "alb" {
  for_each = { for i, az in var.availability_zones : az => i }

  vpc_id                  = aws_vpc.main.id
  availability_zone       = each.key
  cidr_block              = local.alb_subnet_cidrs[each.value]
  map_public_ip_on_launch = false

  tags = { Name = "${var.name_prefix}-alb-${each.key}" }
}

# One route table with the local route only (N2): no internet or NAT gateway exists to route to.
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.name_prefix}-private" }
}

resource "aws_route_table_association" "private" {
  for_each = aws_subnet.private

  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

resource "aws_route_table_association" "alb" {
  for_each = aws_subnet.alb

  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

# Through the S3 endpoint a task reaches only the document store's objects and the regional ECR layer bucket (image
# pulls), never another bucket: no other account's bucket can be written through it (N3).
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DocumentStoreObjects"
        Effect    = "Allow"
        Principal = "*"
        Action    = ["s3:GetObject", "s3:PutObject"]
        Resource  = ["${aws_s3_bucket.dms.arn}/*"]
      },
      {
        Sid       = "EcrImageLayers"
        Effect    = "Allow"
        Principal = "*"
        Action    = ["s3:GetObject"]
        Resource  = ["arn:${data.aws_partition.current.partition}:s3:::prod-${var.region}-starport-layer-bucket/*"]
      }
    ]
  })

  tags = { Name = "${var.name_prefix}-s3" }
}

# ECR (api + dkr), CloudWatch Logs, Secrets Manager, KMS, and the three ECS endpoints Service Connect's agent and
# telemetry use (AWS: "Amazon ECS interface VPC endpoints (AWS PrivateLink)"). Only this account's principals may use
# them (N3): a process holding another account's credentials cannot reach that account's logs, secrets or keys through
# them. The condition is on the caller's account: aws:ResourceAccount is not in the request of every action
# (ecr:GetAuthorizationToken takes no resource), and the roles' own policies scope the resources (S8).
resource "aws_vpc_endpoint" "interface" {
  for_each = local.interface_endpoints

  vpc_id              = aws_vpc.main.id
  service_name        = "com.amazonaws.${var.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [for s in aws_subnet.private : s.id]
  security_group_ids  = [aws_security_group.endpoints.id]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "OwnAccountPrincipalsOnly"
        Effect    = "Allow"
        Principal = "*"
        Action    = "*"
        Resource  = "*"
        Condition = { StringEquals = { "aws:PrincipalAccount" = data.aws_caller_identity.current.account_id } }
      }
    ]
  })

  tags = { Name = "${var.name_prefix}-${each.key}" }
}
