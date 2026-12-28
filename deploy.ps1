# Deploy the tutor website to Google Cloud Run: runs the offline tests, then builds the container from this
# folder on Google Cloud (only the code is uploaded: see .gcloudignore) and rolls it out.
#
#   .\deploy.ps1               test, then deploy
#   .\deploy.ps1 -SkipTests    deploy without running the tests first
#   .\deploy.ps1 -Yes          deploy without asking, even if somebody is studying (it asks when a session was used
#                              in the last few minutes)
#   .\deploy.ps1 -NoIap        the first deploy in a new project with no organization (a personal account's):
#                              Google's sign-in has to be set up in the Cloud Console first (see README.md).
#                              The site is private meanwhile: nobody can open it.
#   .\deploy.ps1 -Project x    the Google Cloud project to deploy to (needed every time; it asks when it is left out)
#   .\deploy.ps1 -LinkSubject organic-chemistry
#                              the subject the day planner follows (README.md, "The day planner's link"); "" for none
#
# After the website, the same build goes live as the day planner's link: a second, small service that can only read.
#
# Every deploy states the whole configuration, the data bucket's mount included, so there is no separate
# first-time form (-Setup is still accepted and changes nothing).
# The one-time project setup (bucket, secrets, service account, sign-in access, domain) is in README.md.
param(
  [Parameter(Mandatory)][string]$Project,
  [string]$Region = "us-central1",
  [string]$Service = "ai-tutor",
  [string]$LinkSubject = "",
  [string]$Planner = "",
  [switch]$SkipTests,
  [switch]$Yes,
  [switch]$NoIap,
  [switch]$Setup
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($SkipTests) {
  Write-Host "Skipping the tests."
} elseif (Test-Path ".venv\Scripts\python.exe") {
  & .\.venv\Scripts\python.exe tests\run_all.py
  if ($LASTEXITCODE -ne 0) { throw "Not deployed: a test failed (see above). Fix it, or deploy anyway with -SkipTests." }
} else {
  Write-Warning "No .venv here, so the tests were not run before deploying (run.ps1 creates it)."
}

# Sessions used in the last few minutes, out of a listing of the bucket ("  5120  2026-12-23T14:05:09Z  gs://.../x"),
# as "bookkeeping-basics, 3 min ago".
function Get-RecentSession([string[]]$Listing, [DateTimeOffset]$Now, [int]$Minutes = 15) {
  foreach ($line in $Listing) {
    if ($line -match "\s(\d{4}-\d\d-\d\dT\S+)\s+gs://[^/]+/subjects/([^/]+)/sessions/") {
      $subject = $Matches[2]
      $ago = $Now - [DateTimeOffset]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture)
      if ($ago.TotalMinutes -lt $Minutes) { "$subject, $([Math]::Max(0, [Math]::Floor($ago.TotalMinutes))) min ago" }
    }
  }
}

# While the new version takes over, the old one may still be giving a reply, each with the session in its own memory:
# what was said last could be lost. So not in the middle of a session, unless that is meant.
if (-not $Yes) {
  $listing = & gcloud storage ls --long "gs://$Project-data/subjects/*/sessions/*.jsonl" --project $Project
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "Couldn't look whether a session is open (see above). On a first deploy there is nothing to see yet."
  }
  $recent = @(Get-RecentSession $listing ([DateTimeOffset]::UtcNow))
  if ($recent) {
    Write-Host "A session was used just now: $($recent -join '; '). Deploying can cut off the reply it is giving."
    if ((Read-Host "Deploy all the same? (y/n)") -notmatch "^\s*y") {
      Write-Host "Not deployed. End the session (or leave it for a quarter of an hour), then run this again."
      exit 1
    }
  }
}

$number = (& gcloud projects describe $Project --format "value(projectNumber)" | Out-String).Trim()
if (-not $number) { throw "Not deployed: Google Cloud doesn't say which project $Project is (see above)." }
$site = "https://$Service-$number.$Region.run.app"
# The day planner is told when what it reads has changed (tutor/notice.py).
$settings = "TZ=America/New_York"
if ($LinkSubject) { $settings += ",TUTOR_LINK_SUBJECT=$LinkSubject" }
if ($LinkSubject -and $Planner) { $settings += ",TUTOR_NOTIFY_URL=$Planner/inner/changed" }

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
  "--set-env-vars", $settings,
  # The data bucket, mounted as belonging to the user the container runs as (10001, see the Dockerfile):
  # without uid and gid the files belong to root and the app could read its data but not save any.
  # Naming a volume that is already there replaces its settings, so this is safe to repeat.
  "--add-volume", "name=data,type=cloud-storage,bucket=$Project-data,mount-options=implicit-dirs;uid=10001;gid=10001",
  "--add-volume-mount", "volume=data,mount-path=/data",
  "--quiet"
)

& gcloud @gcloudArgs
if ($LASTEXITCODE -ne 0) {
  throw ("Deploy failed (see the messages above). The version that was running is still the one being served. " +
         "If the new one wouldn't start, its log says why: gcloud run services logs read $Service --project $Project --region $Region --limit 30")
}
Write-Host "Deployed. Open $site"
if (-not $LinkSubject) { return }

# The link: the same build, started as another program. Its account can read the data and not write it, the data is mounted
# to be read only, and nobody gets in without Google's word that they may (README.md says who was let in).
# A file's details aren't kept, as they are by default for a minute: the planner reads right after something was saved.
$image = (& gcloud run services describe $Service --project $Project --region $Region --format "value(spec.template.spec.containers[0].image)" | Out-String).Trim()
if (-not $image) { throw "The website is live, but not the link: Google Cloud doesn't say what was built (see above)." }
$linkArgs = @(
  "run", "deploy", "tutor-link",
  "--project", $Project, "--region", $Region, "--image", $image,
  "--command", "python", "--args=-m,tutor.link",
  "--service-account", "tutor-link@$Project.iam.gserviceaccount.com", "--no-allow-unauthenticated",
  "--max-instances", "1", "--min-instances", "0",
  "--cpu", "1", "--memory", "512Mi", "--cpu-throttling", "--cpu-boost", "--timeout", "60",
  "--execution-environment", "gen2",
  "--set-env-vars", "TZ=America/New_York,TUTOR_LINK_SUBJECT=$LinkSubject,TUTOR_SITE=$site",
  "--add-volume", "name=data,type=cloud-storage,bucket=$Project-data,readonly=true,mount-options=implicit-dirs;metadata-cache-ttl-secs=0;stat-cache-max-size-mb=0;type-cache-max-size-mb=0",
  "--add-volume-mount", "volume=data,mount-path=/data",
  "--quiet"
)
& gcloud @linkArgs
if ($LASTEXITCODE -ne 0) { throw "The website is live, but its link for the day planner isn't up to date (see the messages above)." }
Write-Host "The day planner's link: https://tutor-link-$number.$Region.run.app/mcp"
