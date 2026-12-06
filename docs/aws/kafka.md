# Kafka on ECS with Cloud Map

## What it is

Kafka runs as a single-broker container on ECS Fargate. It uses KRaft mode, so there is no ZooKeeper: the same process acts as both broker and controller. **AWS Cloud Map** gives the broker a private DNS name, `kafka.betting-demo.local`, which always points at the task's current IP address.

Defined in `../../infra/discovery.tf` and `infra/kafka.tf`, with the image set by the `kafka_image` variable in `infra/variables.tf`.

## Why

- The application publishes `BetPlaced` events and consumes them, so it needs a Kafka broker in AWS just as it does in docker compose.
- A Fargate task gets a new private IP every time it restarts, so the app cannot hard-code one. Cloud Map keeps a DNS record up to date: ECS registers the IP when the task starts and removes it when the task stops.
- MSK (the managed Kafka service) exists but costs considerably more, so a single container is a deliberate demo trade-off.

## Resources

| Terraform resource | Purpose |
|---|---|
| `aws_service_discovery_private_dns_namespace.main` | private DNS zone `betting-demo.local`, visible only inside the VPC |
| `aws_service_discovery_service.kafka` | the `kafka` name inside that zone, with an A record and a 10-second TTL |
| `local.kafka_host` | `kafka.betting-demo.local`, built from the namespace and reused by the app task definition |
| `aws_ecs_task_definition.kafka` | the container recipe: image, 1 vCPU, 2 GB, environment, log destination |
| `aws_ecs_service.kafka` | keeps one Kafka task running and registers it in Cloud Map |

## Key settings

- **Image:** `var.kafka_image`, an official `apache/kafka` image. The version is a variable so it can match the one used locally.
- **Size:** 1024 CPU units and 2048 MB of memory, with the Java heap capped at 512 MB (`KAFKA_HEAP_OPTS`) so the process never uses all memory.
- **Roles:** the task uses the execution role (pull image, write logs) and the task role (ECS Exec).
- **Network:** `awsvpc` mode, so the task has its own network interface. It runs in the public subnets with a public IP, because there is no NAT gateway and the task must pull its image from the internet. The Kafka security group still accepts port 9092 only from the app's security group.
- **Listeners:**
  - `BROKER` on port 9092 is the one the application connects to.
  - `CONTROLLER` on port 9093 is internal, used for the single-node quorum (`1@localhost:9093`).
  - Both use `PLAINTEXT`.
- **Advertised listener:** `BROKER://kafka.betting-demo.local:9092`. This is the address the broker tells clients to use after the first connection.
- **Replication factor 1** for the offsets and transaction topics, and `MIN_ISR` 1, because there is only one broker.
- `enable_execute_command = true` allows opening a shell in the container for debugging.
- `service_registries` links the ECS service to the Cloud Map service.

## How it connects to other resources

- The app task definition sets `KAFKA_BOOTSTRAP_SERVERS` to `kafka.betting-demo.local:9092`, built from `local.kafka_host`. The bootstrap address and the advertised listener must be the same name.
- The Kafka security group allows port 9092 only from the app security group, and allows all outbound traffic so the task can pull its image.
- The app service uses `depends_on` on the Kafka service, so Terraform creates Kafka first. This orders creation only. It does not wait until Kafka is ready to accept connections.
- Logs go to the `/ecs/betting-demo/kafka` log group.
- The topics, including the dead-letter topic, are created by the application when it connects, as they are locally.

## What I learned

- Kafka clients connect in two steps: they contact the bootstrap address, the broker answers with its advertised listener, and the client reconnects to that address. If the advertised listener is wrong, the app connects and then fails.
- My compose file has separate listeners for the host machine and for other containers. On AWS the only client is the app, a container inside the VPC, so the `BROKER` listener plays the role of the compose listener used by other containers. No listener for the host machine is needed.
- Cloud Map exists because container IPs change on every restart. DNS stays the same while the IP behind it is kept up to date automatically.
- Fargate tasks in public subnets need a public IP to pull images when there is no NAT gateway. The security group, not the lack of an address, is what keeps Kafka private.
- Kafka stores its data on the container's disk, which disappears when the task stops. That is acceptable for a demo and unacceptable for production.
- A single broker means replication factor 1 on every internal topic, otherwise Kafka cannot create them.
- `depends_on` in Terraform orders resource creation but does not know whether a service is actually ready.

## Cost

Fargate is billed per second for as long as the task runs, so Kafka is one of the main costs while the stack is up. Cloud Map adds a small charge for the private DNS namespace. Everything is removed by `terraform destroy`.

## What production would change

- Use Amazon MSK, or a multi-broker cluster, instead of a single container.
- Persistent storage and a replication factor of 3 with `min.insync.replicas` of 2, so a broker failure loses no data.
- TLS and authentication on the listeners instead of `PLAINTEXT`.
- Private subnets with a NAT gateway or VPC endpoints, so the broker needs no public IP.
- Topic creation managed explicitly rather than by the application at startup.
- Monitoring of consumer lag and broker health.