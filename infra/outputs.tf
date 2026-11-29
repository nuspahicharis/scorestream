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