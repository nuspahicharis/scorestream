$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

. (Join-Path $PSScriptRoot "load-env.ps1")

Write-Host "==> Destroying everything created by this project (you will be asked to confirm)"
terraform -chdir=infra destroy
if ($LASTEXITCODE -ne 0) { throw "terraform destroy failed" }

Write-Host ""
Write-Host "Done. Check the AWS console for leftovers and the Billing page tomorrow."