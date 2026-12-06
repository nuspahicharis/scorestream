# ECS cluster, task definition and service

## What it is

**Amazon ECS (Elastic Container Service)** runs containers. This project uses the **Fargate** launch type, where AWS runs the containers without any servers to manage. Three things work together:

- a **cluster**, a logical group for services and tasks
- a **task definition**, the recipe for the container: image, CPU and memory, environment, secrets, logs
- a **service**, which keeps the desired number of tasks running and registers them with the load balancer

This page covers the cluster and the application's task definition and service. Kafka uses the same mechanism and is described in `kafka.md`.

Defined in `infra/ecs.tf`.

## Why

- The task definition says **what** runs, and the service says **how many** and **where**. Changing a setting creates a new task definition revision, and the service rolls out new tasks.
- The service replaces tasks that stop or fail their health check, so the application recovers without manual work.
- Fargate removes server patching and capacity planning, which fits a short-lived demo.

## Resources

| Terraform resource | Purpose |
|---|---|
| `aws_ecs_cluster.main` | the cluster `betting-demo` |
| `aws_ecs_task_definition.app` | the application container recipe |
| `aws_ecs_service.app` | keeps the app running behind the load balancer |

## Key settings

**Task definition**
- `requires_compatibilities = ["FARGATE"]` and `network_mode = "awsvpc"`: each task gets its own network interface and IP, so security groups apply to the task directly.
- **Size:** 512 CPU units (half a vCPU) and 1024 MB of memory.
- **Platform:** `X86_64` Linux. The image must be built for the same architecture, otherwise the task fails with `exec format error`.
- **Image:** `<ECR repository URL>:latest`, built from the repository resource so no account ID is typed anywhere.
- **Port:** container port 8080.
- **Plain settings** (`environment`): `DB_HOST` (the RDS address), `DB_PORT`, `DB_NAME`, `DB_USER` and `KAFKA_BOOTSTRAP_SERVERS` (the Cloud Map name with port 9092). These are the variables `application.yml` reads.
- **Secret** (`secrets`): `DB_PASSWORD` comes from the Secrets Manager secret. The task definition holds only the secret's ARN, and the execution role reads the value when the task starts.
- **Logs:** the `awslogs` driver sends output to the `/ecs/betting-demo/app` log group with the stream prefix `app`.
- **Roles:** the execution role (pull image, write logs, read the secret) and the task role (ECS Exec). See `iam.md`.

**Service**
- `desired_count` comes from a variable (default 1).
- `launch_type = "FARGATE"`, running in both public subnets with the app security group and a public IP. The public IP is needed to pull the image because there is no NAT gateway. Inbound access is still limited to the load balancer by the security group.
- `load_balancer` block: registers each task in the target group on port 8080.
- `health_check_grace_period_seconds = 120`: the load balancer's health failures are ignored for the first two minutes, so the Spring Boot application has time to start and is not killed in a loop.
- `enable_execute_command = true` allows a debug shell in the container.
- `depends_on` the HTTP listener and the Kafka service, so both are created first.

## How it connects to other resources

- **ECR** provides the image. It must exist and contain an image before the service starts.
- **RDS and Secrets Manager** provide the database address and the password.
- **Cloud Map and Kafka** provide the Kafka address.
- **IAM** provides the two roles the task uses.
- **ALB target group** receives the task IPs and health-checks them.
- **CloudWatch** receives the logs, and the log metric filter and alarms read from them.

## What I learned

- The task definition and the service are separate. The task definition is the recipe, the service is the process that keeps tasks running and replaces them when they fail.
- Plain configuration goes in `environment`, and sensitive values go in `secrets` as a reference. The password never appears in code, in the task definition or in the logs.
- ECS reads the secret at startup using the execution role. The application only sees an environment variable.
- A Fargate task needs a route to the internet to pull its image. Without a NAT gateway, that means a public IP, and the security group is what keeps it closed.
- The image architecture must match the task's CPU architecture. An image built on an ARM machine fails on `X86_64` Fargate with `exec format error`.
- The health check grace period matters for Spring Boot, which takes time to start.
- `depends_on` orders creation only. It does not wait until Kafka is ready, so the app may start before Kafka accepts connections and relies on its client retries.
- Pushing a new image under the same `latest` tag does not change the task definition, so a new rollout has to be forced.

## Cost

Fargate is billed per second for the CPU and memory of every running task, so the app and Kafka tasks cost money while the stack is up. The cluster itself is free. Logs have a small storage cost. Everything is removed by `terraform destroy`.

## What production would change

- Private subnets with a NAT gateway or VPC endpoints, so tasks need no public IP.
- Immutable image tags (a commit hash or version) instead of `latest`, so every deployment is traceable and rollbacks are possible.
- At least two tasks in different availability zones, with autoscaling on CPU or request count.
- Rolling deployments with the deployment circuit breaker enabled, so a bad release rolls back automatically.
- Separate task definitions for configuration per environment.
- Database migrations as a separate step instead of at application start.