# One network per connection and region: 2 public and 2 private subnets in 2 availability zones.
# No NAT gateway: services run in public subnets behind security groups; private subnets hold
# databases, which need no internet access.

data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  azs = slice(sort(data.aws_availability_zones.available.names), 0, 2)
}

resource "aws_vpc" "main" {
  cidr_block           = var.cidr_block
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "nimbora-${substr(var.stack_id, 0, 12)}" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
}

resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  availability_zone       = local.azs[count.index]
  cidr_block              = cidrsubnet(var.cidr_block, 4, count.index)
  map_public_ip_on_launch = false
  tags                    = { Name = "nimbora-public-${local.azs[count.index]}", tier = "public" }
}

resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.main.id
  availability_zone = local.azs[count.index]
  cidr_block        = cidrsubnet(var.cidr_block, 4, count.index + 8)
  tags              = { Name = "nimbora-private-${local.azs[count.index]}", tier = "private" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
}

resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

# --- Apps (optional): one internet-facing ALB per network, one listener port per environment ---

locals {
  short = substr(var.stack_id, 0, 12)
}

resource "aws_security_group" "alb" {
  count       = var.load_balancer ? 1 : 0
  name        = "nimbora-alb-${local.short}"
  description = "Nimbora load balancer: app ports from anywhere, traffic only into the VPC."
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_ingress_rule" "alb_apps" {
  count             = var.load_balancer ? 1 : 0
  security_group_id = aws_security_group.alb[0].id
  description       = "App listener ports (one per environment)"
  ip_protocol       = "tcp"
  from_port         = 10001
  to_port           = 10999
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_vpc" {
  count             = var.load_balancer ? 1 : 0
  security_group_id = aws_security_group.alb[0].id
  description       = "To app tasks inside the VPC only"
  ip_protocol       = "tcp"
  from_port         = 1
  to_port           = 65535
  cidr_ipv4         = var.cidr_block
}

resource "aws_lb" "apps" {
  count                      = var.load_balancer ? 1 : 0
  name                       = "nimbora-${local.short}"
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = aws_subnet.public[*].id
  security_groups            = [aws_security_group.alb[0].id]
  drop_invalid_header_fields = true
  idle_timeout               = 60
}

resource "aws_ecs_cluster" "apps" {
  count = var.load_balancer ? 1 : 0
  name  = "nimbora-${local.short}"
}

# --- HTTPS for custom domains (Phase 5b, optional) -------------------------------------------
# One HTTPS listener per load balancer. Each environment adds its own ACM certificate and a
# host rule (aws_service). The default certificate is a self-signed placeholder: it is only
# served to clients asking for a name Nimbora does not host, together with a 404. Its private
# key exists only in this stack's state (the customer's state bucket).

locals {
  https = var.load_balancer && var.https
}

resource "tls_private_key" "placeholder" {
  count       = local.https ? 1 : 0
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_self_signed_cert" "placeholder" {
  count                 = local.https ? 1 : 0
  private_key_pem       = tls_private_key.placeholder[0].private_key_pem
  validity_period_hours = 87600
  allowed_uses          = ["digital_signature", "server_auth"]
  subject {
    common_name  = "unknown-host.invalid"
    organization = "Nimbora placeholder"
  }
}

resource "aws_acm_certificate" "placeholder" {
  count            = local.https ? 1 : 0
  private_key      = tls_private_key.placeholder[0].private_key_pem
  certificate_body = tls_self_signed_cert.placeholder[0].cert_pem
  tags             = { Name = "nimbora-placeholder-${local.short}" }
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  count             = local.https ? 1 : 0
  security_group_id = aws_security_group.alb[0].id
  description       = "HTTPS for custom domains"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  count             = local.https ? 1 : 0
  security_group_id = aws_security_group.alb[0].id
  description       = "HTTP, redirected to HTTPS"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_lb_listener" "https" {
  count             = local.https ? 1 : 0
  load_balancer_arn = aws_lb.apps[0].arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate.placeholder[0].arn
  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Unknown host."
      status_code  = "404"
    }
  }
}

resource "aws_lb_listener" "http_redirect" {
  count             = local.https ? 1 : 0
  load_balancer_arn = aws_lb.apps[0].arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type = "redirect"
    redirect {
      protocol    = "HTTPS"
      port        = "443"
      status_code = "HTTP_301"
    }
  }
}
