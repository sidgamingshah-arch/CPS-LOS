# S1-S6, D5: ECS on Fargate. Every task definition and service is generated from the catalogue.

resource "aws_service_discovery_http_namespace" "main" {
  name        = "${var.name_prefix}.internal"
  description = "Helix Service Connect namespace: the *_SERVICE_URL names (N5)"
}

resource "aws_ecs_cluster" "main" {
  name = var.name_prefix

  service_connect_defaults {
    namespace = aws_service_discovery_http_namespace.main.arn
  }
}

resource "aws_ecs_task_definition" "service" {
  for_each = local.services

  family                   = "${var.name_prefix}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task[each.key].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([
    {
      name       = each.key
      image      = var.image_digests[each.key]
      essential  = true
      privileged = false
      # Owner question: a read-only root filesystem is unproven for the JVMs and the modules.
      readonlyRootFilesystem = false
      portMappings = [
        {
          name          = "http"
          containerPort = each.value.port
          protocol      = "tcp"
        }
      ]
      environment = [for name, value in local.rendered_env[each.key] : { name = name, value = value }]
      secrets     = [for name in each.value.secrets : { name = name, valueFrom = var.secret_arns[name] }]
      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }
      healthCheck = {
        command     = local.health_command[each.key]
        startPeriod = 300
        interval    = 30
        timeout     = 10
        retries     = 10
      }
      mountPoints = each.value.kind == "MODULE" ? [{ sourceVolume = "store", containerPath = "/data", readOnly = false }] : []
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service[each.key].name
          awslogs-region        = var.region
          awslogs-stream-prefix = each.key
        }
      }
    }
  ])

  dynamic "volume" {
    for_each = each.value.kind == "MODULE" ? [each.key] : []

    content {
      name = "store"

      efs_volume_configuration {
        file_system_id     = aws_efs_file_system.module[volume.value].id
        transit_encryption = "ENABLED"

        authorization_config {
          access_point_id = aws_efs_access_point.module[volume.value].id
          iam             = "ENABLED"
        }
      }
    }
  }
}

# Java services, the gateway and the UI: two or more tasks, rolled out with the circuit breaker.
resource "aws_ecs_service" "replicated" {
  for_each = local.replicated

  name                               = each.key
  cluster                            = aws_ecs_cluster.main.id
  task_definition                    = aws_ecs_task_definition.service[each.key].arn
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  desired_count                      = each.value.desiredCount
  deployment_maximum_percent         = 200
  deployment_minimum_healthy_percent = 100
  health_check_grace_period_seconds  = 300
  enable_execute_command             = false
  propagate_tags                     = "SERVICE"

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = [for s in aws_subnet.private : s.id]
    security_groups  = [aws_security_group.service[each.key].id]
    assign_public_ip = false
  }

  # Service Connect: each Java service serves its compose name and port; every task resolves the others.
  dynamic "service_connect_configuration" {
    for_each = each.value.kind == "UI" ? [] : [each.key]

    content {
      enabled   = true
      namespace = aws_service_discovery_http_namespace.main.arn

      dynamic "service" {
        for_each = each.value.kind == "JAVA" ? [each.key] : []

        content {
          port_name      = "http"
          discovery_name = each.key

          client_alias {
            dns_name = each.key
            port     = each.value.port
          }
        }
      }
    }
  }

  dynamic "load_balancer" {
    for_each = contains(keys(local.behind_alb), each.key) ? [each.key] : []

    content {
      target_group_arn = aws_lb_target_group.service[each.key].arn
      container_name   = each.key
      container_port   = each.value.port
    }
  }

  lifecycle {
    precondition {
      condition     = each.value.desiredCount >= 2
      error_message = "S1: ${each.key} must run two or more tasks."
    }

    precondition {
      condition     = length(setsubtract(keys(local.services), keys(var.image_digests))) == 0 && length(setsubtract(keys(var.image_digests), keys(local.services))) == 0
      error_message = "S2: image_digests must be keyed exactly by the catalogue's entries."
    }

    precondition {
      condition     = length(setsubtract(flatten([for s in local.services : s.secrets]), keys(var.secret_arns))) == 0
      error_message = "S3: secret_arns must name every secret the catalogue lists."
    }
  }
}

# The built-in modules: EXACTLY one task on its own file system. Maximum 100 % and minimum 0 % mean the old task stops
# before the new one starts, so two writers never share one SQLite store, even during a deploy; the image's
# single-writer guard (docker/module_single_writer.py) refuses a second one anyway. The grace period covers the
# guard's wait (180 s) plus the slowest module's boot (AI CAM, 180 s).
resource "aws_ecs_service" "module" {
  for_each = local.modules

  name                               = each.key
  cluster                            = aws_ecs_cluster.main.id
  task_definition                    = aws_ecs_task_definition.service[each.key].arn
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  desired_count                      = 1
  deployment_maximum_percent         = 100
  deployment_minimum_healthy_percent = 0
  health_check_grace_period_seconds  = 600
  enable_execute_command             = false
  propagate_tags                     = "SERVICE"

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = [for s in aws_subnet.private : s.id]
    security_groups  = [aws_security_group.service[each.key].id]
    assign_public_ip = false
  }

  service_connect_configuration {
    enabled   = true
    namespace = aws_service_discovery_http_namespace.main.arn

    service {
      port_name      = "http"
      discovery_name = each.key

      client_alias {
        dns_name = each.key
        port     = each.value.port
      }
    }
  }
}
