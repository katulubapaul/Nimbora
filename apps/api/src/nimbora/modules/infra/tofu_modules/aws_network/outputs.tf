output "vpc_id" {
  value = aws_vpc.main.id
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  value = aws_subnet.private[*].id
}

output "availability_zones" {
  value = local.azs
}

output "load_balancer_arn" {
  value = var.load_balancer ? aws_lb.apps[0].arn : null
}

output "load_balancer_dns_name" {
  value = var.load_balancer ? aws_lb.apps[0].dns_name : null
}

output "load_balancer_security_group_id" {
  value = var.load_balancer ? aws_security_group.alb[0].id : null
}

output "cluster_arn" {
  value = var.load_balancer ? aws_ecs_cluster.apps[0].arn : null
}

output "https_listener_arn" {
  value = local.https ? aws_lb_listener.https[0].arn : null
}
