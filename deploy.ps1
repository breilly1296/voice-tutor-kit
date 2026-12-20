# Deploy the tutor website to Google Cloud Run: runs the offline tests, then builds the container from this
# folder on Google Cloud (only the code is uploaded: see .gcloudignore) and rolls it out.
#
#   .\deploy.ps1               test, then deploy
#   .\deploy.ps1 -SkipTests    deploy without running the tests first
#   .\deploy.ps1 -DryRun       show the gcloud command this would run, and stop (no tests, nothing deployed)
#   .\deploy.ps1 -NoIap        the first deploy in a new project with no organization (a personal account's):
#                              Google's sign-in has to be set up in the Cloud Console first (see
#                              docs/hosting-google-cloud.md). The site is private meanwhile: nobody can open it.
#
# Which project it goes to, and the time zone its study days follow, are yours to say: once, in the .env file
#   TUTOR_DEPLOY_PROJECT=my-tutor-1234
#   TUTOR_DEPLOY_TZ=Europe/London          (left out: this computer's time zone)
#   TUTOR_DEPLOY_REGION=europe-west1       (left out: us-central1)
# or for one deploy with -Project, -TimeZone and -Region.
#
# Every deploy states the whole configuration, the data bucket's mount included, so there is no separate
# first-time form (-Setup is still accepted and changes nothing).
# The one-time project setup (bucket, secrets, service account, sign-in access, domain) is in
# docs/hosting-google-cloud.md.
param(
  [string]$Project = "",
  [string]$Region = "",
  [string]$TimeZone = "",
  [string]$Service = "ai-tutor",
  [switch]$SkipTests,
  [switch]$DryRun,
  [switch]$NoIap,
  [switch]$Setup
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# A setting from the .env file here (the app itself ignores the TUTOR_DEPLOY_ ones).
function Get-EnvSetting([string]$Name) {
  if (Test-Path ".env") {
    foreach ($line in Get-Content ".env") {
      if ($line -match "^\s*$Name\s*=\s*(.*?)\s*$") { return $Matches[1].Trim('"').Trim("'") }
    }
  }
  return ""
}

if (-not $Project) { $Project = Get-EnvSetting "TUTOR_DEPLOY_PROJECT" }
if (-not $Project) {
  throw ("Which Google Cloud project? Put TUTOR_DEPLOY_PROJECT=<your project's ID> in the .env file, or run " +
         ".\deploy.ps1 -Project <your project's ID>. Setting a project up is in docs/hosting-google-cloud.md.")
}
if (-not $Region) { $Region = Get-EnvSetting "TUTOR_DEPLOY_REGION" }
if (-not $Region) { $Region = "us-central1" }
if (-not $TimeZone) { $TimeZone = Get-EnvSetting "TUTOR_DEPLOY_TZ" }
if (-not $TimeZone) {
  # This computer's time zone, under the name Linux knows it by (Windows has its own names; PowerShell 7 can
  # translate them, Windows PowerShell 5 can't).
  $TimeZone = [TimeZoneInfo]::Local.Id
  $iana = ""
  try { if ([TimeZoneInfo]::TryConvertWindowsIdToIanaId($TimeZone, [ref]$iana)) { $TimeZone = $iana } } catch { }
  if ($TimeZone -notmatch "^[A-Za-z_]+(/[A-Za-z0-9_+-]+)+$" -and $TimeZone -ne "UTC") {
    throw ("Which time zone should the hosted app's study days follow? Put TUTOR_DEPLOY_TZ=<zone> in the .env " +
           "file (a name such as America/Chicago or Europe/London), or run .\deploy.ps1 -TimeZone <zone>.")
  }
}

if ($DryRun) {
  Write-Host "Dry run: no tests, nothing deployed."
} elseif ($SkipTests) {
  Write-Host "Skipping the tests."
} elseif (Test-Path ".venv\Scripts\python.exe") {
  & .\.venv\Scripts\python.exe tests\run_all.py
  if ($LASTEXITCODE -ne 0) { throw "Not deployed: a test failed (see above). Fix it, or deploy anyway with -SkipTests." }
} else {
  Write-Warning "No .venv here, so the tests were not run before deploying (run.ps1 creates it)."
}

$gcloudArgs = @(
  "beta", "run", "deploy", $Service,
  "--project", $Project, "--region", $Region, "--source", ".",
  "--service-account", "tutor-runtime@$Project.iam.gserviceaccount.com",
  # Private: Google sign-in (IAP) in front, no anonymous access.
  $(if ($NoIap) { "--no-iap" } else { "--iap" }), "--no-allow-unauthenticated",
  # One server at a time: sessions live in its memory, and it is the only writer of the data files.
  "--max-instances", "1", "--min-instances", "0",
  "--cpu", "1", "--memory", "1Gi", "--no-cpu-throttling", "--timeout", "3600",
  "--execution-environment", "gen2",
  "--set-secrets", "ANTHROPIC_API_KEY=anthropic-api-key:latest,ELEVENLABS_API_KEY=elevenlabs-api-key:latest",
  "--set-env-vars", "TZ=$TimeZone",
  # The data bucket, mounted as belonging to the user the container runs as (10001, see the Dockerfile):
  # without uid and gid the files belong to root and the app could read its data but not save any.
  # Naming a volume that is already there replaces its settings, so this is safe to repeat.
  "--add-volume", "name=data,type=cloud-storage,bucket=$Project-data,mount-options=implicit-dirs;uid=10001;gid=10001",
  "--add-volume-mount", "volume=data,mount-path=/data",
  "--quiet"
)

if ($DryRun) {
  Write-Host ("gcloud " + ($gcloudArgs -join " "))
  return
}
& gcloud @gcloudArgs
if ($LASTEXITCODE -ne 0) {
  throw ("Deploy failed (see the messages above). The version that was running is still the one being served. " +
         "If the new one wouldn't start, its log says why: gcloud run services logs read $Service --project $Project --region $Region --limit 30")
}
$number = & gcloud projects describe $Project --format "value(projectNumber)"
Write-Host "Deployed. Open https://$Service-$number.$Region.run.app"
