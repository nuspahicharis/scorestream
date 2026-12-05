# IAM roles for ECS

## What it is

IAM (Identity and Access Management) controls who may do what in AWS. This project uses two IAM **roles**, identities with no password that a service temporarily assumes. Each role has two parts:

- a **trust policy** that says who may assume the role
- **permission policies** that say what the role can do once assumed

Defined in `infra/iam.tf`.

## Why two roles

An ECS task acts in two phases, and each phase uses a different role.

| | Execution role | Task role |
|---|---|---|
| Name | `betting-demo-ecs-execution` | `betting-demo-ecs-task` |
| Used by | ECS, before and around the container | the application code inside the container |
| Used for | pulling the image from ECR, writing container logs, reading the database secret | AWS API calls made by the app (none today), and ECS Exec |
| Permissions | AWS managed policy plus `read-db-secret` | `ecs-exec` only |

Rule of thumb: if ECS is acting, the execution role applies. If the application code is acting, the task role applies.

## Resources

| Terraform resource | Purpose |
|---|---|
| `data.aws_iam_policy_document.ecs_tasks_assume` | trust policy shared by both roles: only `ecs-tasks.amazonaws.com` may assume them |
| `aws_iam_role.execution` | the execution role |
| `aws_iam_role_policy_attachment.execution_managed` | attaches `AmazonECSTaskExecutionRolePolicy` (ECR pull and CloudWatch Logs write) |
| `data.aws_iam_policy_document.execution_secrets` | allows `secretsmanager:GetSecretValue` on the database password secret only |
| `aws_iam_role_policy.execution_secrets` | attaches that policy to the execution role as an inline policy named `read-db-secret` |
| `aws_iam_role.task` | the task role |
| `data.aws_iam_policy_document.task_exec` | allows the four `ssmmessages` actions that ECS Exec needs |
| `aws_iam_role_policy.task_exec` | attaches that policy to the task role as an inline policy named `ecs-exec` |

## Key settings

- **Trust policy:** principal type `Service`, identifier `ecs-tasks.amazonaws.com`, action `sts:AssumeRole`. Only ECS tasks can use these roles.
- **Managed vs inline policy:** the managed policy is a standalone policy maintained by AWS. The inline policies are written by us and live inside one role.
- **Least privilege:** the secret permission is limited to one secret ARN, not to all secrets in the account.
- **`ssmmessages` actions** use `resources = ["*"]` because these actions do not support resource-level restrictions.
- `data "aws_iam_policy_document"` renders policy JSON from HCL, so no JSON is written by hand.

## How it connects to other resources

- The ECS task definitions (Kafka and app) reference both roles through `execution_role_arn` and `task_role_arn`.
- The app task definition's `secrets` block only holds the secret's ARN. At startup, ECS uses the execution role to read the value and passes it to the container as the `DB_PASSWORD` environment variable. The password does not appear in the Terraform code or the task definition.
- Terraform orders creation from references: the secret exists before the policy that mentions it, and the role exists before its policies.

## Cost

IAM roles and policies are free.

## What production would change

- Separate roles per service, each with only the permissions it needs.
- A permissions boundary or organization policies to limit what any role can ever be granted.
- Customer-managed KMS key on the secret, with the execution role also allowed to decrypt with that key.
- Audit access with CloudTrail and review unused permissions regularly.
