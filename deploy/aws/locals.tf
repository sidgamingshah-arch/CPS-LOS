# Everything per service comes from the ONE catalogue (services.json); nothing below names a service.
locals {
  catalogue = jsondecode(file("${path.module}/services.json"))
  services  = local.catalogue.services

  # Two or more tasks behind Service Connect / the load balancer (S1), and the single-task modules (D5).
  replicated = { for k, v in local.services : k => v if v.kind != "MODULE" }
  modules    = { for k, v in local.services : k => v if v.kind == "MODULE" }
  java       = { for k, v in local.services : k => v if v.kind == "JAVA" }
  behind_alb = { for k, v in local.services : k => v if v.kind == "GATEWAY" || v.kind == "UI" }

  # Service-to-service edges: caller -> callee on the callee's port, from each entry's *_SERVICE_URLs (N4, N5).
  edges = merge([
    for caller, s in local.services : {
      for env, url in s.calls : "${caller}>${split(":", trimprefix(url, "http://"))[0]}" => {
        caller = caller
        callee = split(":", trimprefix(url, "http://"))[0]
      }
    }
  ]...)

  private_subnet_cidrs = [for i, az in var.availability_zones : cidrsubnet(var.vpc_cidr, 4, i)]
  alb_subnet_cidrs     = [for i, az in var.availability_zones : cidrsubnet(var.vpc_cidr, 8, 240 + i)]

  dms_bucket = "${var.name_prefix}-dms-${data.aws_caller_identity.current.account_id}-${var.region}"

  # The closed placeholder set of the catalogue's environment.
  placeholders = {
    "{region}"               = var.region
    "{dms_bucket}"           = local.dms_bucket
    "{db_endpoint}"          = aws_db_instance.main.address
    "{ui_hostname}"          = var.ui_hostname
    "{api_hostname}"         = var.api_hostname
    "{alb_subnet_cidrs}"     = join(",", local.alb_subnet_cidrs)
    "{private_subnet_cidrs}" = join(",", local.private_subnet_cidrs)
  }

  # Each entry's rendered environment: its catalogue environment with the placeholders filled, plus its
  # *_SERVICE_URLs verbatim (the Service Connect client aliases answer those names).
  rendered_env = {
    for k, v in local.services : k => merge(v.calls, {
      for name, value in v.environment : name => replace(replace(replace(replace(replace(replace(replace(value,
        "{region}", local.placeholders["{region}"]),
        "{dms_bucket}", local.placeholders["{dms_bucket}"]),
        "{db_endpoint}", local.placeholders["{db_endpoint}"]),
        "{ui_hostname}", local.placeholders["{ui_hostname}"]),
        "{api_hostname}", local.placeholders["{api_hostname}"]),
        "{alb_subnet_cidrs}", local.placeholders["{alb_subnet_cidrs}"]),
      "{private_subnet_cidrs}", local.placeholders["{private_subnet_cidrs}"])
    })
  }

  # The container health check of each kind, on the catalogue's health path.
  health_command = {
    for k, v in local.services : k => (
      v.kind == "UI" ? ["CMD", "wget", "-q", "-Y", "off", "-O", "/dev/null", "http://127.0.0.1:${v.port}${v.health}"] :
      v.kind == "MODULE" ? ["CMD", "python", "-c", "import sys,urllib.request as u; o=u.build_opener(u.ProxyHandler({})); sys.exit(0 if o.open('http://127.0.0.1:${v.port}${v.health}', timeout=5).status == 200 else 1)"] :
      ["CMD", "java", "-Xmx32m", "-XX:TieredStopAtLevel=1", "-cp", "/opt/helix-probe", "HealthProbe", "http://127.0.0.1:${v.port}${v.health}"]
    )
  }

  interface_endpoints = toset(["ecr.api", "ecr.dkr", "logs", "secretsmanager", "kms", "ecs", "ecs-agent", "ecs-telemetry"])
}
