# ECR (Elastic Container Registry)

**Job in this project:** stores the Docker image of the betting service so that ECS can pull and run it.

## What it is
ECR is AWS's private Docker registry, comparable to Docker Hub but inside my own AWS account. I build the image on my machine, push it to ECR, and the container service pulls it from there. Access is controlled by IAM, so there are no registry passwords to manage.

## Why this and not an alternative
- **Docker Hub:** works, but needs separate credentials and the image would live outside my account. ECR integrates with IAM and ECS.
- **Building on AWS (for example CodeBuild):** more moving parts. For a manual demo, building locally and pushing is simpler, and it keeps AWS keys out of any pipeline.

## How it is built
Terraform resource `aws_ecr_repository.app` in `infra/ecr.tf`:

| Setting | Value | Reason |
|---|---|---|
| `name` | `<project_name>/betting` | the slash groups repositories by project |
| `image_tag_mutability` | `MUTABLE` | the `latest` tag can be overwritten while developing |
| `force_delete` | `true` | demo only: `terraform destroy` can remove a repository that still contains images |
| `scan_on_push` | `true` | basic vulnerability scan on every push |

The repository URL is exposed as the output `ecr_repository_url`. It is marked `sensitive` because it contains the AWS account ID.

## Push workflow
```powershell
$repo = terraform -chdir=infra output -raw ecr_repository_url
$registry = $repo.Split('/')[0]

aws ecr get-login-password --region $env:AWS_REGION | docker login --username AWS --password-stdin $registry
docker build -t "${repo}:latest" ./betting
docker push "${repo}:latest"
```
1. `get-login-password` asks AWS for a temporary token, using the CLI profile.
2. `docker login` uses that token for the registry.
3. `docker build` builds the multi-stage image (JDK to build, JRE to run) and tags it with the repository URL.
4. `docker push` uploads only the layers that changed.

## Gotchas
- The login token expires after 12 hours. If a push fails with "no basic auth credentials", log in again.
- `AWS_REGION` must be set in the terminal (load `.env` first), or the login command targets the wrong region.
- Fargate runs x86_64 by default. An image built on an ARM machine (for example Apple Silicon) fails at start with `exec format error`, unless built with `--platform linux/amd64`.
- `force_delete = true` is needed for `terraform destroy` to succeed once an image has been pushed. Without it, destroy fails with `RepositoryNotEmptyException`.
- Destroying the repository deletes its images, so the image has to be pushed again after every `destroy`/`apply` cycle.
- `sensitive = true` only hides the output from normal listings. `output -raw` still prints it, so it must stay out of screenshots and logs.

## Cost
Storage is billed per GB per month, which is very small for one image. Data transfer within the same region to ECS is not charged.

## For production I would
- Use `IMMUTABLE` tags and version tags (for example the git commit SHA) instead of `latest`
- Add a lifecycle policy to delete old images
- Enable enhanced scanning and act on the findings
- Remove `force_delete` so an accidental destroy can't delete the images
- Build and push from a pipeline with short-lived credentials (OIDC) instead of a laptop