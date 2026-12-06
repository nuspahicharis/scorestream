# Betting Service

A small backend service for placing and managing bets, built with Java 21, Spring Boot, PostgreSQL and Kafka. Placing a bet publishes an event to Kafka, and a consumer uses that event to keep per-selection statistics. The project runs locally with Docker Compose, and it can be deployed to AWS (ECS Fargate, RDS, an Application Load Balancer) with Terraform and two scripts.

It is a learning project. The goal was to build a realistic slice of a betting backend, to be able to explain every design decision in it, and to learn AWS by building the infrastructure from code.

## Contents

1. [Features](#features)
2. [Architecture and how it works](#architecture-and-how-it-works)
3. [Run locally with Docker Compose](#run-locally-with-docker-compose)
4. [Deploy to AWS](#deploy-to-aws)
5. [What gets created on AWS](#what-gets-created-on-aws)
6. [How the AWS pieces work together](#how-the-aws-pieces-work-together)
7. [What I learned about AWS](#what-i-learned-about-aws)
8. [Limitations and what production would change](#limitations-and-what-production-would-change)
9. [Project structure](#project-structure)
10. [Further reading](#further-reading)

## Features

- Place a bet with `POST /api/v1/bets` and an `Idempotency-Key` header. Retrying the same request returns the original bet instead of creating a second one.
- Get, cancel and settle a bet. A bet moves through a small state machine and invalid transitions are rejected.
- Money is `BigDecimal` and `NUMERIC`. The potential payout is `stake x odds`, rounded to 2 decimals with `HALF_UP`.
- Concurrent cancel and settle calls are protected by optimistic locking.
- A `BetPlaced` event is published to Kafka after a new bet is saved.
- A consumer reads that event and updates `selection_stats` (bet count and total stake per selection). Delivery is at-least-once, but the effect is applied once.
- Failed messages are retried with exponential backoff and then parked in a dead-letter topic.
- Errors come back in one consistent JSON shape, with a list of field violations for validation failures.
- The schema is versioned with Flyway. Configuration comes from environment variables.
- `GET /actuator/health` is available for health checks.

## Architecture and how it works

### Bet lifecycle and endpoints

A bet is created in the `PLACED` status. From there it can move once, to `CANCELLED`, `WON` or `LOST`. Any other transition is rejected with `409`.

| Method | Path | Purpose | Status codes |
|---|---|---|---|
| `POST` | `/api/v1/bets` | Place a bet. Requires the `Idempotency-Key` header. | `201` new bet (with a `Location` header), `200` replay of a known key, `400` validation error or missing header, `409` same key with a different payload |
| `GET` | `/api/v1/bets/{id}` | Read a bet. | `200`, `400` id is not a UUID, `404` unknown id |
| `POST` | `/api/v1/bets/{id}/cancel` | Cancel a `PLACED` bet. Cancelling an already cancelled bet returns it unchanged. | `200`, `404`, `409` bet is `WON` or `LOST`, or it was changed by another request at the same time |
| `POST` | `/api/v1/bets/{id}/settle` | Settle a `PLACED` bet. Body: `{"result":"WON"}` or `{"result":"LOST"}`. | `200`, `400` result missing or not `WON`/`LOST`, `404`, `409` bet is not `PLACED`, or it was changed by another request at the same time |
| `GET` | `/actuator/health` | Health check used by the load balancer. | `200` when healthy |

The place request body:

```json
{ "userId": "user-1", "selectionId": "match-1", "stake": 10.00, "odds": 2.00 }
```

`stake` must be at least `0.01` with at most 2 decimals. `odds` must be at least `1.01` with at most 3 decimals. `userId` and `selectionId` must not be blank and are limited to 100 characters.

Error responses look like this (`violations` is empty except for validation errors):

```json
{
  "timestamp": "2026-01-01T12:00:00Z",
  "status": 400,
  "error": "Bad Request",
  "message": "Validation failed",
  "path": "/api/v1/bets",
  "violations": [{ "field": "stake", "message": "stake must be at least 0.01" }]
}
```

### Placing a bet

```mermaid
sequenceDiagram
    participant C as Client
    participant API as BetController / BetService
    participant DB as PostgreSQL
    participant K as Kafka
    participant L as BetPlacedListener
    participant S as SelectionStatsService

    C->>API: POST /api/v1/bets (Idempotency-Key)
    API->>DB: find bet by idempotency key
    alt key already known
        DB-->>API: existing bet
        API-->>C: 200 same bet (409 if payload differs)
    else new key
        API->>DB: saveAndFlush (own short transaction)
        DB-->>API: committed
        API->>K: send to bets.placed.v1, key = bet id
        API-->>C: 201 Created
        K->>L: BetPlaced event
        L->>S: apply(event)
        S->>DB: claim event id in processed_events
        S->>DB: upsert selection_stats
    end
```

### Idempotency

The `Idempotency-Key` is stored with the bet under a unique constraint (`uq_bets_idempotency_key`).

- A repeated key with the same user, selection, stake and odds returns the existing bet with `200` and publishes nothing.
- A repeated key with a different payload returns `409`.
- If two identical requests race, the unique constraint lets exactly one insert win. The loser catches the constraint violation, reads the winner's row and returns it as a replay.

`BetService.place` is deliberately not `@Transactional`. The save runs in its own short transaction, which keeps the constraint-violation handling clean (in PostgreSQL a failed statement aborts the surrounding transaction) and means the Kafka publish only happens for a bet that is already committed.

### Optimistic locking

The `Bet` entity has a `@Version` field (the `version` column). If two requests change the same bet at once, the second one fails with an optimistic locking error, which the API returns as `409`.

### Publishing events to Kafka

- Topic: `bets.placed.v1` by default (`BET_PLACED_TOPIC`), created by the application with 3 partitions and replication factor 1.
- Record key: the bet id, so all events for one bet land on the same partition in order.
- Event id: derived deterministically from the bet id, so publishing the same bet twice produces the same event id.
- Producer settings: `acks=all`, idempotence enabled, `max.block.ms=3000` (a Kafka outage cannot hang a request thread for long) and `delivery.timeout.ms=60000`.
- Timing: the event is sent after `saveAndFlush` has committed the bet. The send is asynchronous, and a failure is only logged.

Known gap: saving the bet and publishing the event are two separate steps and are not atomic. If Kafka is down when a bet is placed, the bet exists and the request still returns `201`, but its event is lost. I reproduced this and left it visible on purpose. The production fix is the transactional outbox: write the event to an `outbox` table in the same transaction as the bet, and let a relay publish from that table. Redelivery is then safe because the consumer is already idempotent.

### The consumer

`BetPlacedListener` reads `bets.placed.v1` in the consumer group `selection-stats` and calls `SelectionStatsService.apply`.

- Idempotent processing: in one transaction it runs `INSERT INTO processed_events ... ON CONFLICT DO NOTHING`. If no row was inserted, the event was already processed and is skipped. Otherwise it upserts `selection_stats` with `ON CONFLICT (selection_id) DO UPDATE SET bet_count = bet_count + 1, ...`. If the update fails, the claim is rolled back too, so the event can be retried.
- Retries: 1 initial attempt and 3 retries, with exponential backoff of 0.5s, 1s and 2s.
- Dead-letter topic: after the retries, the record is published to `bets.placed.v1.DLT` on the same partition, with the error in the record headers, and the consumer moves on. A payload that cannot be parsed (a Jackson exception) skips the retries and goes straight to the dead-letter topic.

### Database and migrations

Flyway applies the SQL files in `betting/src/main/resources/db/migration` at startup. Hibernate runs with `ddl-auto: validate`, so it only checks that the entities match the schema.

| Table | Migration | Contents |
|---|---|---|
| `bets` | `V1__create_bets.sql` | One row per bet: ids, user and selection, stake, odds, potential payout, status, idempotency key (unique), `version`, timestamps. `CHECK` constraints on stake, odds and status. Index on `user_id`. |
| `processed_events` | `V2__consumer_tables.sql` | The event ids the consumer has already handled. |
| `selection_stats` | `V2__consumer_tables.sql` | Bet count and total stake per selection. |

## Run locally with Docker Compose

### Prerequisites

- Docker with Docker Compose.
- Java 21, only if you want to run the tests or start the app outside Docker. The Docker image builds the app itself.
- Windows (PowerShell) or Linux or macOS. Commands are given for both where they differ.

### Setup

```bash
cp .env.example .env
```

```powershell
Copy-Item .env.example .env
```

Docker Compose reads `.env` automatically. The same file also holds the AWS settings, which the local setup ignores.

### Start

Everything in Docker (PostgreSQL, Kafka and the app):

```bash
docker compose --profile app up -d --build
docker compose logs -f app   # wait for "Started BettingApplication"
```

Or only the infrastructure in Docker, with the app started from Maven:

```bash
docker compose up -d         # PostgreSQL and Kafka only
cd betting
./mvnw spring-boot:run       # Windows: .\mvnw.cmd spring-boot:run
```

The Maven-started app does not read `.env`. It uses the defaults in `application.yml`, including the database password `betting`. If your `.env` sets a different `DB_PASSWORD` (the example file uses `change-me`), set the same value in your shell before starting the app, for example `export DB_PASSWORD=change-me`, or `$env:DB_PASSWORD = "change-me"` in PowerShell.

### What starts

| Container | Image | Host port | Notes |
|---|---|---|---|
| `betting-postgres` | `postgres:16` | `5432` | Data in the `postgres-data` volume |
| `betting-kafka` | `apache/kafka:3.9.0` | `9092` | One broker in KRaft mode, 3 partitions by default |
| `betting-app` | built from `./betting` | `8080` | Only with `--profile app` |

Kafka has two listeners: `localhost:9092` for tools and apps on your machine, and `kafka:29092` for containers on the Compose network.

### Check health

```bash
curl http://localhost:8080/actuator/health
```

```powershell
Invoke-RestMethod http://localhost:8080/actuator/health
```

### Place a bet

curl (Linux, macOS, or `curl.exe` in PowerShell):

```bash
curl -i -X POST http://localhost:8080/api/v1/bets \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-1" \
  -d '{"userId":"user-1","selectionId":"match-1","stake":10.00,"odds":2.00}'
```

PowerShell:

```powershell
$body = '{"userId":"user-1","selectionId":"match-1","stake":10.00,"odds":2.00}'
Invoke-WebRequest -Method Post -Uri http://localhost:8080/api/v1/bets `
  -Headers @{ "Idempotency-Key" = "demo-1" } -ContentType "application/json" `
  -Body $body -SkipHttpErrorCheck | Select-Object StatusCode, Content
```

The first call returns `201`. Sending the exact same request again returns the same bet with `200` and publishes nothing new. Changing the `stake` while keeping the key returns `409`.

Read, cancel or settle a bet with the `id` from the response:

```bash
curl http://localhost:8080/api/v1/bets/<id>
curl -X POST http://localhost:8080/api/v1/bets/<id>/cancel
curl -X POST http://localhost:8080/api/v1/bets/<id>/settle \
  -H "Content-Type: application/json" -d '{"result":"WON"}'
```

### See the effect of the consumer

```bash
docker exec -it betting-postgres psql -U betting -d betting -c "SELECT * FROM selection_stats;"
```

### See Kafka topics and the dead-letter topic

```bash
docker exec betting-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
docker exec betting-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 \
  --topic bets.placed.v1.DLT --from-beginning --property print.headers=true
```

Both topics, `bets.placed.v1` and `bets.placed.v1.DLT`, are created by the application at startup. The second command waits for new records and does not exit by itself; press Ctrl+C to stop it.

### Run the tests

```bash
cd betting
./mvnw test        # Windows: .\mvnw.cmd test
```

The unit tests (`BetTest`, `BetServiceTest`, `BetPlacedListenerTest`) use Mockito and need nothing running. `BettingApplicationTests` loads the full Spring context, so it needs `docker compose up -d` first.

### Stop and clean up

```bash
docker compose --profile app down      # stop and remove the containers
docker compose --profile app down -v   # also delete the database volume
```

## Deploy to AWS

The same service runs on AWS from the Terraform code in `infra/`, driven by the scripts in `scripts/`.

### Prerequisites

- An AWS account.
- The AWS CLI with a named profile, for example `aws configure --profile betting-demo`.
- Terraform 1.6.0 or newer (`infra/versions.tf`). The AWS provider is `~> 6.0` and the random provider is `~> 3.6`.
- Docker, to build and push the image.
- Python 3, to run the smoke test. It uses only the standard library.
- On Linux or macOS, bash. On Windows, PowerShell.

### Account notes

Accounts created through AWS's newer sign-up flow can be limited to a single region. In that case a call in any other region fails with a 403 and an "explicit deny in a service control policy" message, even with administrator permissions. Find out which region your account is allowed to use, and set that region in `.env` (see below).

### Configuration

```bash
cp .env.example .env
```

The deploy scripts load `.env` into the shell, so nothing else needs exporting. These are the AWS variables in `.env.example`:

| Variable | Example | Purpose |
|---|---|---|
| `AWS_PROFILE` | `betting-demo` | Name of the AWS CLI profile that holds your credentials. |
| `AWS_REGION` | `eu-north-1` | Region used by the AWS CLI and by `docker login` to ECR. Must match your account's allowed region. |
| `TF_VAR_aws_region` | `eu-north-1` | Region used by Terraform. Keep it equal to `AWS_REGION`. |
| `TF_VAR_project_name` | `betting-demo` | Prefix for resource names and the `project` tag. It is also the Cloud Map domain, `<name>.local`. |
| `TF_VAR_environment` | `dev` | Value of the `environment` tag. |
| `TF_VAR_db_instance_class` | `db.t4g.micro` | RDS instance class. |
| `TF_VAR_desired_count` | `1` | Number of app tasks. |
| `TF_VAR_alarm_email` | empty | Optional. An email address for alarm notifications. Leave it empty to create no subscription. |

If you set `TF_VAR_alarm_email`, AWS sends a confirmation email to that address. The subscription stays inactive until you click the link in it.

The `DB_*`, `KAFKA_BOOTSTRAP_SERVERS` and `BET_PLACED_TOPIC` variables in the same file are for the local setup. On AWS the task definition sets them itself, and the database password comes from Secrets Manager.

### Deploy and destroy

Linux or macOS:

```bash
bash scripts/deploy.sh
bash scripts/destroy.sh
```

Windows (PowerShell):

```powershell
.\scripts\deploy.ps1
.\scripts\destroy.ps1
```

What `deploy` does, in order:

1. Checks that `aws`, `docker` and `terraform` are installed and that the credentials work.
2. `terraform init`.
3. Creates only the image repository: `terraform apply -target=aws_ecr_repository.app`.
4. Logs in to ECR, builds the image from `./betting` and pushes it as `:latest`.
5. Runs `terraform apply` for everything else. You are asked to confirm this step.
6. Prints the load balancer URL.

`destroy` runs `terraform destroy` and asks you to confirm.

The image is built for `X86_64`, which is what the Fargate task definitions use. Building it on an ARM machine without cross-building produces an image that fails on Fargate with `exec format error`.

You can print the URL again at any time:

```bash
terraform -chdir=infra output -raw alb_url
```

### Smoke test

After deploying, from the repository root:

```bash
python scripts/smoke_test.py
```

It reads `.env`, takes the URL from the `alb_url` Terraform output and runs these checks in order:

1. `/actuator/health` reports `UP` (it waits for the load balancer targets to become healthy).
2. Placing a bet returns a `PLACED` bet with an id.
3. Replaying the same `Idempotency-Key` returns the same bet id.
4. The same key with a different stake returns `409`.
5. The bet id appears in the application's CloudWatch logs.
6. The consumer logged that it applied the event.

Options:

| Option | Default | Purpose |
|---|---|---|
| `--url URL` | `terraform output alb_url` | Base URL of the load balancer. |
| `--project NAME` | `TF_VAR_project_name`, else `betting-demo` | Project name used to find the log group `/ecs/<name>/app`. |
| `--bets-path PATH` | `/api/v1/bets` | Path of the bets endpoint. |
| `--consumer-pattern TERMS` | `Applied event\|match-3` | Terms, separated by `\|`, that must all appear in the consumer's log line. |
| `--wait SECONDS` | `300` | How long to wait for the app to become healthy. |
| `--skip-logs` | off | Skip the two CloudWatch checks. |

The script exits with `1` if any check fails. The two log checks call the AWS CLI.

### Cost warning

The load balancer, the Fargate tasks and the RDS instance cost money for as long as they exist. Run the destroy script when you are finished, every time. Terraform state is stored locally in `infra/` (there is no remote backend), so you must destroy from the same folder you deployed from. If the state file is lost, Terraform no longer knows what to delete and you would have to remove the resources by hand.

### Security approach

- AWS credentials live only in the AWS CLI profile on your machine. They are never in the repository, and `.env` and Terraform state are gitignored.
- The database password is generated by Terraform, stored in Secrets Manager and injected into the container at start. It is not written in code.
- Deployment is manual on purpose. The repository has no CI workflow that deploys, so no AWS keys are stored on GitHub.

## What gets created on AWS

| File | Creates | Why |
|---|---|---|
| `main.tf` | AWS provider with default tags (`project`, `environment`, `managed_by`) | Credentials come from the CLI profile. Tags make resources easy to find. |
| `network.tf` | VPC, internet gateway, two public subnets in two availability zones, route table | The private network everything lives in. |
| `security.tf` | Security groups for the load balancer, app, Kafka and database, plus their rules | Control which component may talk to which. |
| `ecr.tf` | ECR repository `<project>/betting` | Holds the application image. |
| `rds.tf` | Random password, Secrets Manager secret, DB subnet group, RDS PostgreSQL 16 instance | The database, and the password kept out of code. |
| `iam.tf` | ECS execution role and task role | Execution role: pull the image, write logs, read the one secret. Task role: ECS Exec. |
| `logs.tf` | CloudWatch log groups for the app and Kafka, 7-day retention | Container logs. |
| `discovery.tf` | Cloud Map private DNS namespace `<project>.local` and the `kafka` service | A stable DNS name for the Kafka task. |
| `kafka.tf` | Kafka task definition and ECS service (1 vCPU, 2 GB) | The single Kafka broker the app needs. |
| `ecs.tf` | ECS cluster, app task definition (0.5 vCPU, 1 GB) and app service | Runs the application and registers it with the load balancer. |
| `alb.tf` | Application Load Balancer, target group, HTTP listener on port 80 | Public entry point and health checks. |
| `monitoring.tf` | SNS topic, optional email subscription, alarms for unhealthy targets, target 5xx errors and application `ERROR` log lines | Notifications when something is wrong. |
| `variables.tf`, `versions.tf`, `outputs.tf` | Inputs, version constraints, outputs (`alb_url`, `db_endpoint`, `db_secret_arn`, and sensitive account and ECR values) | Configuration and results. |

```mermaid
flowchart TB
    internet["Internet"] -->|"HTTP :80"| alb["Application Load Balancer"]

    subgraph vpc["VPC with two public subnets and an internet gateway"]
        alb -->|":8080, /actuator/health"| app["ECS Fargate task: betting app"]
        app -->|":9092 via kafka.project-name.local"| kafka["ECS Fargate task: Kafka broker"]
        app -->|":5432"| rds[("RDS PostgreSQL, not publicly accessible")]
        cloudmap["Cloud Map private DNS"] -.->|"A record"| kafka
    end

    ecr["ECR image repository"] -.->|"image pull"| app
    secrets["Secrets Manager: DB password"] -.->|"DB_PASSWORD at task start"| app
    app -->|"logs"| cw["CloudWatch Logs"]
    kafka -->|"logs"| cw
    cw --> alarms["CloudWatch alarms"]
    alb --> alarms
    alarms --> sns["SNS topic: email"]
```

## How the AWS pieces work together

**VPC and public subnets, no NAT gateway.** The VPC has two subnets in two availability zones, because the load balancer and the database subnet group both need two zones. The subnets are public: their route table sends `0.0.0.0/0` to an internet gateway. A NAT gateway costs money every hour, so I left it out. Fargate tasks get public IPs so they can pull their image from ECR and write logs. Reachability is controlled by security groups, not by the lack of an address.

**Security groups reference each other.** Only the load balancer group accepts traffic from the internet (port 80). The app group accepts port 8080 only from the load balancer group. The Kafka group accepts 9092 only from the app group. The database group accepts 5432 only from the app group. Rules refer to groups, not IP ranges, so they stay correct when task IPs change.

**ECR and the push order.** The task definition points at `<repository>:latest`. If the repository is empty, the ECS service has nothing to start. That is why `deploy` first creates only the repository, pushes the image, and only then applies the rest.

**RDS and the secret.** Terraform generates a 24-character password with the `random` provider, stores it in Secrets Manager and gives the same value to RDS. The instance is not publicly accessible and is reached only from the app security group. The secret has `recovery_window_in_days = 0`, so destroy removes it immediately and the name can be reused.

**Execution role versus task role.** The execution role is used by ECS itself, before and around the container: it pulls the image from ECR, writes logs (AWS managed policy `AmazonECSTaskExecutionRolePolicy`) and reads the one database secret. The task role is used by code inside the container. Today it only holds the permissions ECS Exec needs.

**How the secret reaches the container.** The app task definition has a `secrets` entry with only the ARN of the secret. At startup ECS reads the value with the execution role and sets it as the `DB_PASSWORD` environment variable. The value is not in the task definition or in the code.

**Cloud Map and Kafka's advertised listener.** A Fargate task gets a new private IP each time it starts. Cloud Map keeps an A record, `kafka.<project>.local`, pointing at the current IP, with a 10-second TTL. The app connects to `kafka.<project>.local:9092`. The broker advertises `BROKER://kafka.<project>.local:9092`, the same name. Kafka clients connect to the bootstrap address, are told the advertised address, and reconnect to that, so the two must match.

**Load balancer.** A listener on port 80 forwards to a target group (port 8080, target type `ip`). The target group checks `/actuator/health` every 30 seconds and expects `200`. A target needs 2 passing checks to become healthy and 3 failing checks to become unhealthy.

**Health check grace period.** The app service sets `health_check_grace_period_seconds = 120`. Spring Boot needs time to start, and without the grace period ECS could kill a task that is still starting because the load balancer reported it as unhealthy.

## What I learned about AWS

- **A new account can be limited to one region.** My first `terraform plan` failed with a 403 and "explicit deny in a service control policy", even though my user had `AdministratorAccess`. An explicit deny beats any allow. I had guessed the wrong region. After checking with `aws ec2 describe-availability-zones --region <region>` I changed the region in `.env`, `.env.example`, the Terraform variable default and the CLI profile, and the plan then worked. Now I check the account's region before building anything.
- **Execution role and task role are different things.** One role is for ECS starting the task (pull the image, write logs, read the secret), the other is for the application code.
- **Secrets are injected, never written.** The task definition holds only the secret's ARN. The password does not appear in the Terraform code, in the task definition or in the logs.
- **The advertised listener must match the address clients use.** Kafka connects in two steps. If the advertised address is wrong, the app reaches the broker and then fails to reconnect.
- **Creation order matters.** The ECR image has to exist before the ECS service starts, so the deploy script does it in two Terraform applies. `depends_on` only orders creation. It does not wait for Kafka to be ready, so the app relies on its client retries.
- **Read `terraform plan` carefully.** A `-/+` (replace) on `aws_db_instance` deletes the data. The RDS notes say to stop if a plan ever shows it.
- **Destroy after every session.** The load balancer, Fargate tasks and RDS bill by the hour. I run `destroy` at the end of each session and check the Billing page the next day.
- **Fargate needs a route to pull images.** Without a NAT gateway that means a public IP, and the security group is what keeps the task closed.
- **The image architecture must match the task.** An image built on an ARM machine fails on `X86_64` Fargate with `exec format error`.
- **Terraform cannot confirm an email subscription.** AWS sends a confirmation email, and nothing is delivered until the link is clicked. A metric filter also only counts log lines written after it exists.

## Limitations and what production would change

- **HTTP only.** The listener is on port 80 with no TLS and no domain. Production would terminate HTTPS on the load balancer with an ACM certificate and redirect port 80.
- **Public subnets, no NAT.** The app, Kafka and the database subnet group are in public subnets. Production would use private subnets with a NAT gateway or VPC endpoints.
- **One Kafka broker, no persistence.** Kafka runs as a single Fargate task with replication factor 1 and stores data on the container's disk, which is lost when the task stops. Production would use Amazon MSK or a multi-broker cluster with replication factor 3 and `min.insync.replicas=2`, plus TLS and authentication.
- **No database backups, no Multi-AZ.** `backup_retention_period = 0`, `skip_final_snapshot = true` and `deletion_protection = false` make the demo fast to create and destroy.
- **One app task, no autoscaling.** `desired_count` defaults to 1 and there is no scaling policy.
- **Topics are created by the application.** Production would create them with infrastructure as code and disable auto-creation on the brokers.
- **Dual write.** The bet is saved and the event is published in two steps. The transactional outbox is the fix (see [Publishing events to Kafka](#publishing-events-to-kafka)).
- **The dead-letter path was tested locally, not on AWS.** The smoke test does not exercise it.
- **No CI/CD deployment, on purpose.** Deployment is manual so that no AWS credentials are stored on GitHub.
- **Local Terraform state.** Production would use a remote backend.
- **Not included:** authentication, pagination, metrics and tracing. Tests are unit tests only, with no controller tests and no integration tests against real PostgreSQL and Kafka (Testcontainers would be the next step).

## Project structure

```text
.
├── docker-compose.yml          PostgreSQL, Kafka and (profile "app") the service
├── .env.example                local and AWS environment variables
├── betting/                    the Spring Boot service
│   ├── Dockerfile              multi-stage build (JDK to build, JRE to run)
│   ├── pom.xml
│   └── src
│       ├── main/java/com/haris/betting
│       │   ├── bet/            entity, repository, service, controller, DTOs, exceptions
│       │   ├── common/         error response, API path constant, global exception handler
│       │   └── kafka/          event, publisher, listener, stats service, Kafka config
│       ├── main/resources
│       │   ├── application.yml
│       │   └── db/migration/   Flyway migrations V1 and V2
│       └── test/java/...       unit tests and a context-load test
├── infra/                      Terraform for the AWS deployment
├── scripts/                    deploy, destroy and load-env (.sh and .ps1), smoke_test.py
└── docs/aws/                   one page per AWS service used
```

## Further reading

Notes on each AWS service as used in this project: what it is, the Terraform resources, what I learned and what production would change.

- [VPC and subnets](docs/aws/vpc.md)
- [Security groups](docs/aws/security-groups.md)
- [ECR](docs/aws/ecr.md)
- [RDS and Secrets Manager](docs/aws/rds.md)
- [IAM roles for ECS](docs/aws/iam.md)
- [ECS](docs/aws/ecs.md)
- [Kafka on ECS with Cloud Map](docs/aws/kafka.md)
- [Application Load Balancer](docs/aws/alb.md)
- [CloudWatch and SNS](docs/aws/cloudwatch.md)
