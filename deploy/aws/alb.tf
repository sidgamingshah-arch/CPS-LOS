# E1-E4: an INTERNAL application load balancer (a literal: an internet-facing one is a deliberate edit, never a
# variable), HTTPS only on a TLS 1.2+ policy, invalid header fields dropped, an idle timeout at least the gateway's
# longest route timeout (900 s, decision-service-long), and X-Forwarded-For APPENDED (the gateway trusts the last
# entry from these subnets only, F3). Host rules: the UI host to the frontend, the API host to the gateway.

resource "aws_lb" "main" {
  name                       = "${var.name_prefix}-alb"
  load_balancer_type         = "application"
  internal                   = true
  subnets                    = [for s in aws_subnet.alb : s.id]
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  idle_timeout               = 900
  xff_header_processing_mode = "append"
  enable_deletion_protection = true
}

resource "aws_lb_target_group" "service" {
  for_each = local.behind_alb

  name        = "${var.name_prefix}-${each.value.kind == "UI" ? "ui" : "api"}"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"
  protocol    = "HTTP"
  port        = each.value.port

  health_check {
    path                = each.value.health
    matcher             = "200"
    interval            = 15
    timeout             = 10
    healthy_threshold   = 2
    unhealthy_threshold = 5
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn

  default_action {
    type = "fixed-response"

    fixed_response {
      content_type = "text/plain"
      message_body = "Not found"
      status_code  = "404"
    }
  }
}

resource "aws_lb_listener_rule" "host" {
  for_each = local.behind_alb

  listener_arn = aws_lb_listener.https.arn
  priority     = each.value.kind == "UI" ? 10 : 20

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.service[each.key].arn
  }

  condition {
    host_header {
      values = [each.value.kind == "UI" ? var.ui_hostname : var.api_hostname]
    }
  }
}
