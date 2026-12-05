variable "aws_region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "eu-north-1"
}

variable "project_name" {
  description = "Prefix for resource names and the project tag."
  type        = string
  default     = "betting-demo"
}

variable "environment" {
  description = "Environment name, used in tags."
  type        = string
  default     = "dev"
}

variable "db_instance_class" {
  description = "RDS instance class (used in a later phase)."
  type        = string
  default     = "db.t4g.micro"
}

variable "desired_count" {
  description = "Number of app tasks to run (used in a later phase)."
  type        = number
  default     = 1
}

variable "alarm_email" {
  description = "Email for alarm notifications. Leave empty to skip."
  type        = string
  default     = ""
}

variable "vpc_cidr" {
  description = "IP range for the VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "kafka_image" {
  description = "Kafka container image."
  type        = string
  default     = "apache/kafka:3.9.0"
}

variable "health_check_path" {
  description = "Path the load balancer polls to check the app is healthy."
  type        = string
  default     = "/actuator/health"
}