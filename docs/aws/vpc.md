# VPC and subnets

**Job in this project:** the private network that everything else (load balancer, containers, database) lives in.

## What it is
A VPC (Virtual Private Cloud) is my own private network inside AWS. I split it into two subnets, each in a different availability zone (a separate data center). An internet gateway connects the VPC to the internet, and a route table says where traffic goes.

| Piece | Terraform resource | Value |
|---|---|---|
| VPC | `aws_vpc.main` | `10.0.0.0/16` |
| Subnets | `aws_subnet.public` (count 2) | `10.0.0.0/24`, `10.0.1.0/24` in two zones |
| Internet gateway | `aws_internet_gateway.main` | attached to the VPC |
| Route table | `aws_route_table.public` | `0.0.0.0/0` to the gateway |
| Associations | `aws_route_table_association.public` | one per subnet |

## Why a subnet is "public"
Only because its route table sends `0.0.0.0/0` to an internet gateway. Without the association, a subnet falls back to the VPC's main route table, which only has the local route. `map_public_ip_on_launch` gives things launched in it a public IP, which they also need to be reachable.

## Why this design
- **Two subnets in two zones:** the load balancer and the database subnet group both require at least two zones.
- **Public subnets only, no NAT gateway:** a NAT gateway costs money per hour, so I skipped it for the demo. The containers get public IPs to pull images from ECR, and security groups keep them closed to the outside.
- **Own VPC instead of the default one:** it is created from code, controlled by me, and removed cleanly by `terraform destroy`.

## Key settings
- `cidr_block = var.vpc_cidr` (default `10.0.0.0/16`)
- `enable_dns_support` and `enable_dns_hostnames = true`, so names resolve inside the VPC (needed for RDS and Cloud Map)
- `cidrsubnet(var.vpc_cidr, 8, count.index)` carves the `/24` subnets out of the `/16`

## What broke and what I learned
`terraform plan` failed with a 403 and "explicit deny in a service control policy" on `ec2:DescribeAvailabilityZones`, even though my IAM user has `AdministratorAccess`. A service control policy is set by an AWS Organization and overrides IAM permissions. My account was created with AWS's new sign-up flow, which ties the account to one region based on the contact country, and that region is `eu-north-1` (Stockholm) for Bosnia, not `eu-central-1` as I had assumed. I confirmed with `aws ec2 describe-availability-zones --region eu-north-1`, switched the region everywhere (`.env`, `.env.example`, the variable default, the CLI profile), and the plan then showed 7 resources to add.

Lesson: an explicit deny always wins over any allow, and the region of an account is worth checking before building.

## Cost
Free. The VPC, subnets, route tables and internet gateway have no charge. (A NAT gateway would, which is why it is left out.)

## For production I would
- Put the app and database in private subnets, with a NAT gateway (or VPC endpoints) for outbound access
- Use three availability zones
- Add VPC flow logs
- Keep the network in its own Terraform state or module

## Interview answer (30 seconds)
"I built a VPC with two public subnets in separate availability zones, an internet gateway and a route table. A subnet is public because its route table points at the gateway. I skipped private subnets and the NAT gateway to keep the demo cheap, and I would use them in production. I also hit a service control policy that blocked my region, traced it from the error message, and switched to the region assigned to my account."