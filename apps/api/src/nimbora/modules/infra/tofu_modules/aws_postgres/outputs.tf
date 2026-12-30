output "host" {
  value = aws_db_instance.db.address
}

output "port" {
  value = aws_db_instance.db.port
}

output "database" {
  value = aws_db_instance.db.db_name
}

output "username" {
  value = aws_db_instance.db.username
}

output "secret_arn" {
  description = "Secrets Manager secret holding the AWS-managed password (JSON: username, password)."
  value       = aws_db_instance.db.master_user_secret[0].secret_arn
}
