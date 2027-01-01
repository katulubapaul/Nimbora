# One environment on ECS Fargate behind the network's load balancer. OpenTofu creates the
# resources; Nimbora's deployments register task definitions and update the service through the
# AWS API, so OpenTofu ignores those fields after creation.

locals {
  name = "nimbora-${substr(var.environment_id, 0, 12)}"
}

resource "aws_ecr_repository" "app" {
  name                 = "nimbora/${substr(var.environment_id, 0, 12)}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true # destroying the environment removes its images
  image_scanning_configuration {
    scan_on_push = true
  }
  tags = { nimbora-environment = var.label }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 30 most recent releases"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 30 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/nimbora/${substr(var.environment_id, 0, 12)}"
  retention_in_days = 30
  tags              = { nimbora-environment = var.label }
}

resource "aws_security_group" "tasks" {
  name        = "${local.name}-tasks"
  description = "Nimbora app ${var.label}: traffic only from the load balancer."
  vpc_id      = var.vpc_id
  tags        = { nimbora-environment = var.label }
}

resource "aws_vpc_security_group_ingress_rule" "from_alb" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "From the load balancer only"
  ip_protocol                  = "tcp"
  from_port                    = 1
  to_port                      = 65535
  referenced_security_group_id = var.load_balancer_security_group_id
}

resource "aws_vpc_security_group_egress_rule" "out" {
  security_group_id = aws_security_group.tasks.id
  description       = "Outbound (image pulls, logs, the app's own calls)"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_lb_target_group" "app" {
  name                 = local.name
  port                 = 8080 # ECS registers each task with the release's own port
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = var.vpc_id
  deregistration_delay = 30
  health_check {
    path                = "/"
    matcher             = "200-499" # same rule as the local target: anything below 500
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
  tags = { nimbora-environment = var.label }
}

resource "aws_lb_listener" "app" {
  load_balancer_arn = var.load_balancer_arn
  port              = var.listener_port
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}

# Placeholder revision so the service can exist before the first deployment. It never runs
# (desired count 0); deployments register real revisions in the same family.
resource "aws_ecs_task_definition" "placeholder" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = var.execution_role_arn
  container_definitions = jsonencode([{
    name         = "app"
    image        = "${aws_ecr_repository.app.repository_url}:placeholder"
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
  }])
}

resource "aws_ecs_service" "app" {
  name                               = local.name
  cluster                            = var.cluster_arn
  task_definition                    = aws_ecs_task_definition.placeholder.arn
  desired_count                      = 0
  launch_type                        = "FARGATE"
  enable_ecs_managed_tags            = true
  propagate_tags                     = "SERVICE" # tasks carry nimbora-stack: their cost is attributed
  health_check_grace_period_seconds  = 60
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  deployment_circuit_breaker {
    enable   = true
    rollback = true # a failed rollout returns to the previous release by itself
  }
  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true # no NAT gateway: tasks reach ECR and logs directly
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.app.arn
    container_name   = "app"
    container_port   = 8080
  }
  lifecycle {
    ignore_changes = [task_definition, desired_count, load_balancer]
  }
  depends_on = [aws_lb_listener.app]
}

# --- Custom domains (Phase 5b): this environment's certificate and host rule on the shared
# HTTPS listener. The certificate is issued by ACM before Nimbora plans this. ---

locals {
  domains = length(var.hostnames) > 0
}

resource "aws_lb_listener_certificate" "domains" {
  count           = local.domains ? 1 : 0
  listener_arn    = var.https_listener_arn
  certificate_arn = var.certificate_arn
}

resource "aws_lb_listener_rule" "domains" {
  count        = local.domains ? 1 : 0
  listener_arn = var.https_listener_arn
  priority     = var.rule_priority
  condition {
    host_header {
      values = var.hostnames
    }
  }
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
  tags       = { nimbora-environment = var.label }
  depends_on = [aws_lb_listener_certificate.domains]
}
