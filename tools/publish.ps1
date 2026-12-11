param(
  [Parameter(Mandatory = $true)][string]$Url,
  [string]$Repo = "yuyuyutyu/hg-src",
  [string]$Dir  = "src",
  [string]$Tag  = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not $Tag) {
  $Tag = "v" + (Get-Date).ToString("yyyyMMddHHmm")
}

if (-not ("GHMachineCred" -as [type])) {
  Add-Type -Path (Join-Path $here "cred.cs")
}

$tok = $env:GITHUB_TOKEN
if (-not $tok) {
  $tok = [GHMachineCred]::Get("git:https://github.com")
}
if (-not $tok) {
  Write-Host "[x] no GitHub token: set GITHUB_TOKEN=ghp_xxx first" -ForegroundColor Red
  exit 1
}

$env:GITHUB_TOKEN = $tok
$env:PYTHONIOENCODING = "utf-8"

Write-Host "[i] site : $Url"
Write-Host "[i] repo : $Repo/$Dir  tag=$Tag"
Write-Host "----------------------------------------"

& python (Join-Path $here "publish.py") $Url --repo $Repo --dir $Dir --tag $Tag
exit $LASTEXITCODE