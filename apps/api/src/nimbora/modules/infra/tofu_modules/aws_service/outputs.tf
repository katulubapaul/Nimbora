output "repository_name" {
  value = aws_ecr_repository.app.name
}

output "repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "log_group" {
  value = aws_cloudwatch_log_group.app.name
}

output "target_group_arn" {
  value = aws_lb_target_group.app.arn
}

output "service_name" {
  value = aws_ecs_service.app.name
}

output "task_family" {
  value = aws_ecs_task_definition.placeholder.family
}

output "task_security_group_id" {
  value = aws_security_group.tasks.id
}
