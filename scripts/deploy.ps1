$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

. (Join-Path $PSScriptRoot "load-env.ps1")

function Assert-Ok([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" }
}

foreach ($cmd in "aws", "docker", "terraform") {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "Missing required tool: $cmd" }
}
if (-not $env:AWS_REGION) { throw "AWS_REGION is not set (check your .env)" }

aws sts get-caller-identity *> $null
if ($LASTEXITCODE -ne 0) { throw "AWS credentials are not working. Check AWS_PROFILE in .env." }

Write-Host "==> Terraform init"
terraform -chdir=infra init -input=false
Assert-Ok "terraform init"

Write-Host "==> Creating the image repository"
terraform -chdir=infra apply -target="aws_ecr_repository.app" -auto-approve
Assert-Ok "terraform apply (ecr)"

Write-Host "==> Building and pushing the image"
$repo = terraform -chdir=infra output -raw ecr_repository_url
Assert-Ok "terraform output"
$registry = $repo.Split('/')[0]

aws ecr get-login-password --region $env:AWS_REGION | docker login --username AWS --password-stdin $registry
Assert-Ok "docker login"
docker build -t "${repo}:latest" ./betting
Assert-Ok "docker build"
docker push "${repo}:latest"
Assert-Ok "docker push"

Write-Host "==> Creating the rest of the infrastructure (you will be asked to confirm)"
terraform -chdir=infra apply
Assert-Ok "terraform apply"

$url = terraform -chdir=infra output -raw alb_url
Write-Host ""
Write-Host "Deployed. URL: $url"
Write-Host "Remember to run scripts/destroy.ps1 when you are done."