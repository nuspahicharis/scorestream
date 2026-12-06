# Security groups

**Job in this project:** the firewall between the pieces. Only the load balancer faces the internet, and each layer accepts traffic only from the one in front of it.

## What it is
A security group is a stateful firewall attached to a resource. I list what is allowed in (ingress) and out (egress), and everything else is blocked. "Stateful" means that if a request is allowed in, the response is automatically allowed back out. Security groups only allow traffic; there is no deny rule.

## The four groups and their rules

| Group | Allows in | From | Allows out |
|---|---|---|---|
| `betting-demo-alb` | TCP 80 | the internet (`0.0.0.0/0`) | everything |
| `betting-demo-app` | TCP 8080 | the ALB group | everything |
| `betting-demo-kafka` | TCP 9092 | the app group | everything |
| `betting-demo-db` | TCP 5432 | the app group | nothing (never starts connections) |

Traffic path: internet, then ALB (80), then app (8080), then Kafka (9092) and database (5432).

## Why this design
- **Only the load balancer is public.** If one layer is compromised, the others still reject outside traffic.
- **Rules refer to other security groups, not IP ranges** (`referenced_security_group_id`). Container IP addresses change every time they start, so IP-based rules would break or be too wide. A group reference stays correct.
- **Rules are separate resources** (`aws_vpc_security_group_ingress_rule` and `..._egress_rule`) instead of inline blocks. They can refer to each other without circular dependencies, and mixing inline and separate rules for the same group makes Terraform delete rules.
- **One `for_each` for the egress rules** instead of repeating the block three times.

## Key settings
- `ip_protocol = "tcp"` with `from_port` and `to_port` set to the same port
- `ip_protocol = "-1"` on egress means all protocols
- `cidr_ipv4 = "0.0.0.0/0"` only on the load balancer's inbound rule and the outbound rules

## Gotchas
- **Terraform removes the default "allow all outbound" rule** that AWS adds to a new security group. That is why the egress rules are written explicitly. Forgetting them is a classic cause of a container that cannot pull its image or times out.
- Changing a group's `name` or `description` forces a replacement, and a group still attached to something cannot be deleted (`DependencyViolation`).
- Don't mix inline `ingress {}` blocks with separate rule resources on the same group.
- Port 80 over plain HTTP is fine for a demo only.
- Routing decides whether a path exists, and security groups decide whether traffic on it is allowed. Both must permit it.

## What broke and what I learned
Nothing broke on the first apply

## Cost
Free.

## For production I would
- Terminate HTTPS on the load balancer (port 443 with an ACM certificate) and redirect port 80
- Put the app, Kafka and the database in private subnets
- Restrict the egress rules to what is needed (for example, only HTTPS out) instead of allowing everything
- Add a WAF in front of the load balancer
- Review rules regularly and tag every group with its owner
