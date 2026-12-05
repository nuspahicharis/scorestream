# Application Load Balancer

## What it is

An **Application Load Balancer (ALB)** is the public entry point to the service. It is a managed reverse proxy and load balancer in one: it accepts HTTP requests from the internet, decides where to send them, and forwards them to healthy containers. It works at layer 7, so it understands HTTP paths and headers.

It has three parts:
- the **load balancer** itself, with a public DNS name
- a **listener**, which accepts connections on a port
- a **target group**, the set of containers to forward to, plus the health check

Defined in `infra/alb.tf`, with the `alb_url` output in `infra/outputs.tf`.

## Why

- Container IPs are private and change on every restart, so clients cannot call them directly.
- The ALB gives one stable public URL and only forwards to containers that pass the health check.
- It lets ECS replace a failing container without clients noticing.
- It spans two availability zones, so losing one zone does not take the entry point down.

## Resources

| Terraform resource | Purpose |
|---|---|
| `aws_lb.main` | the load balancer: internet-facing, in both public subnets, with the ALB security group |
| `aws_lb_target_group.app` | the containers to forward to: port 8080, `target_type = "ip"`, with the health check |
| `aws_lb_listener.http` | accepts HTTP on port 80 and forwards everything to the target group |
| `output "alb_url"` | `http://<alb dns name>`, the URL used for testing |

## Key settings

- **Scheme:** `internal = false`, so the ALB is reachable from the internet.
- **Subnets:** both public subnets, which gives two availability zones. An ALB requires at least two.
- **Security group:** the ALB group allows port 80 from `0.0.0.0/0`. The app group allows port 8080 only from the ALB group, so the containers are not reachable directly.
- **Target type `ip`:** required for Fargate, because targets are task IP addresses and not EC2 instances.
- **Health check:** the path comes from `var.health_check_path` (default `/actuator/health`). A target needs 2 passing checks in a row to become healthy and 3 failures to become unhealthy. The check runs every 30 seconds with a 5-second timeout and expects HTTP 200.
- **Deregistration delay:** 30 seconds instead of the default 300, so deploys and destroys do not wait five minutes for old connections to drain.
- **Listener:** HTTP only, with a default action that forwards to the target group.

## How it connects to other resources

- The ECS app service has a `load_balancer` block that registers each task's IP and port 8080 in the target group when the task starts, and removes it when the task stops.
- The service lists the listener in `depends_on`, so the load balancer is wired up before tasks start.
- The CloudWatch alarms read ALB metrics: `UnHealthyHostCount` and `HTTPCode_Target_5XX_Count`.
- The health path depends on Spring Boot Actuator in the application.

## What I learned

- An ALB is a reverse proxy and a load balancer together. It terminates the client connection, chooses a target, and forwards the request. A Network Load Balancer works at layer 4 (TCP) and cannot route by HTTP path.
- Listener, target group and load balancer are separate objects. The listener decides what to do with a request, the target group decides where it goes.
- With no healthy targets the URL returns 503. That is the correct behavior until the app has started and passed its health checks.
- The health check decides whether traffic reaches a container at all, which is why the app needs a real health endpoint that also fails when the database is down.
- Referencing security groups instead of IP ranges (app accepts traffic only from the ALB group) keeps the rule correct even when IP addresses change.
- Listener rules can route by path later, for example `/api/*` to one service and another path to a different one.

## Cost

An ALB is billed per hour while it exists, plus a small charge for the traffic it processes. It is one of the main costs of the stack, so the project is destroyed at the end of each session.

## What production would change

- HTTPS: an ACM certificate on a port 443 listener, with port 80 redirecting to it.
- A custom domain in Route 53 pointing at the ALB.
- AWS WAF in front of the ALB for basic request filtering.
- Access logs to S3.
- Multiple tasks across availability zones, with autoscaling based on load.