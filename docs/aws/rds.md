# RDS PostgreSQL and Secrets Manager

**Job in this project:** the database for the betting service, and the safe place its password lives.

## What they are
- **RDS (Relational Database Service):** managed PostgreSQL. AWS runs the server and handles patching and the underlying infrastructure. I don't run a database container or get shell access. I only get an address and a port to connect to.
- **Secrets Manager:** a managed vault for small sensitive values. Nothing runs in it. It stores a value and hands it to services that have permission to read it.

Locally, Postgres is a container in `../../docker-compose.yml`. On AWS, RDS replaces it, and the same environment variables (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`) point the app at it.

## Why these and not alternatives
- **Postgres in a container on ECS:** possible, but containers lose data when they stop, and I would have to handle storage, backups and upgrades myself. RDS is the realistic choice for real data.
- **Password in `.env` or in code:** it would end up in the repo or the image. Terraform generates it, and only the services that need it can read it.

## How it is built
Resources in `../../infra/rds.tf`:

| Resource | Purpose |
|---|---|
| `random_password.db` | generates a 24-character password (no special characters, so it is safe inside connection strings) |
| `aws_secretsmanager_secret.db_password` | the vault entry, named `<project>/db-password` |
| `aws_secretsmanager_secret_version.db_password` | the actual password value inside the secret |
| `aws_db_subnet_group.main` | tells RDS which subnets it may use (needs at least two zones) |
| `aws_db_instance.main` | the PostgreSQL 16 database |

Outputs: `db_endpoint` (the address) and `db_secret_arn` (the secret's unique ID).

## Key settings
- `engine_version = "16"`: matches the `postgres:16` image used locally
- `instance_class = var.db_instance_class` (default `db.t4g.micro`), `allocated_storage = 20`, `storage_type = "gp3"`
- `db_name = "betting"` and `username = "betting"`: match the app's defaults in `application.yml`
- `publicly_accessible = false` together with the database security group, so only the app's security group can reach port 5432
- `recovery_window_in_days = 0` on the secret: it is deleted immediately on `terraform destroy`, so the name can be reused

Demo-only settings, which are wrong for production: `skip_final_snapshot = true`, `backup_retention_period = 0`, `deletion_protection = false`, `apply_immediately = true`.

## How the password reaches the app
1. Terraform generates the password and stores it in Secrets Manager.
2. The ECS task definition does not contain the password. Its `secrets` field holds only the secret's ARN, mapped to the variable `DB_PASSWORD`.
3. When a task starts, ECS fetches the value using the **execution role** and sets it as an environment variable in the container.
4. The Spring app reads `DB_PASSWORD` through `application.yml`.

The execution role needs `secretsmanager:GetSecretValue` on this secret. This is the rule for secrets injected through the task definition. The task role is only for AWS calls made by the application code, which this app does not make.

## Schema
RDS starts empty. Flyway runs when the app first starts and applies the migrations (V1, V2), so no manual database setup is needed.

## Gotchas
- The generated password is stored in plain text in the Terraform state file. That is why `*.tfstate` is gitignored. State must never be committed or shared.
- If a plan ever shows `-/+` (replace) on `aws_db_instance`, stop: replacing the database deletes its data.
- Creating the database takes 5 to 10 minutes, and so does destroying it. Terraform printing "Still creating..." is normal.
- Without `recovery_window_in_days = 0`, a deleted secret keeps its name reserved for 7 to 30 days, and creating a secret with the same name fails.
- `db_name` is only used when the database is first created. Changing it later does not rename it.
- `engine_version = "16"` lets AWS pick the latest 16.x minor version, so a later plan may show a version difference after an automatic upgrade. Pinning an exact version avoids that.
- `backup_retention_period = 0` turns backups off.
- If the task cannot read the secret, it fails to start, and the service's Events tab shows the error.

## Cost
RDS is the first resource in this project that costs money while it runs: the instance is billed per hour, and storage per GB per month. Secrets Manager costs a small amount per secret per month plus API calls. Both are removed by `terraform destroy`, which is run at the end of every session.

## For production I would
- Put the database in private subnets, with Multi-AZ for failover
- Turn on automated backups, deletion protection and a final snapshot
- Let RDS manage and rotate the master password (`manage_master_user_password = true`) instead of generating it with Terraform, which keeps it out of the state file
- Store the state in an encrypted remote backend with locking
- Use a separate, least-privilege database user for the application instead of the owner account
- Enable encryption at rest with a customer-managed key, and enhanced monitoring