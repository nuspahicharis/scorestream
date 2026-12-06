output "account_id" {
  description = "Account Terraform is talking to (hidden in output on purpose)."
  value       = data.aws_caller_identity.current.account_id
  sensitive   = true
}

output "caller_arn" {
  description = "Identity Terraform is using (hidden in output on purpose)."
  value       = data.aws_caller_identity.current.arn
  sensitive   = true
}

output "ecr_repository_url" {
  value     = aws_ecr_repository.app.repository_url
  sensitive = true # contains your account ID
}

output "db_endpoint" {
  value = aws_db_instance.main.address
}

output "db_secret_arn" {
  value = aws_secretsmanager_secret.db_password.arn
}

output "alb_url" {
  value = "http://${aws_lb.main.dns_name}"
}