$ErrorActionPreference = "Stop"

if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        if ($_ -match "^\s*([^#][^=]+)=(.*)$") {
            [System.Environment]::SetEnvironmentVariable($matches[1].Trim(), $matches[2].Trim(), "Process")
        }
    }
}

$ServiceName = if ($env:SERVICE_NAME) { $env:SERVICE_NAME } else { "coldchain-sathi" }
$Region = if ($env:REGION) { $env:REGION } else { "us-central1" }
$LiveModel = if ($env:GEMINI_LIVE_MODEL) { $env:GEMINI_LIVE_MODEL } else { "gemini-3.8-live" }
$EmbedModel = if ($env:GEMINI_EMBEDDING_MODEL) { $env:GEMINI_EMBEDDING_MODEL } else { "gemini-embedding-2" }

if (-not $env:GEMINI_API_KEY) {
    Write-Error "GEMINI_API_KEY is required. Add it to .env or set `$env:GEMINI_API_KEY first."
}

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "ERROR: Google Cloud CLI ('gcloud') is not installed in this Windows terminal yet." -ForegroundColor Red
    Write-Host "Fastest option (Zero Install): Push to GitHub, open https://shell.cloud.google.com , clone your repo, and run: ./deploy.sh" -ForegroundColor Yellow
    Write-Host "Or install gcloud on Windows with: winget install Google.CloudSDK" -ForegroundColor Cyan
    exit 1
}

$EnvVars = "GEMINI_API_KEY=$($env:GEMINI_API_KEY),GEMINI_LIVE_MODEL=$LiveModel,GEMINI_EMBEDDING_MODEL=$EmbedModel"

# Only forward DATABASE_URL if it points to a cloud database (skip localhost / Docker 'db')
if ($env:DATABASE_URL -and ($env:DATABASE_URL -notmatch "@localhost|@127\.0\.0\.1|@db:")) {
    $EnvVars += ",DATABASE_URL=$($env:DATABASE_URL)"
}
if ($env:GCS_BUCKET_NAME) {
    $EnvVars += ",GCS_BUCKET_NAME=$($env:GCS_BUCKET_NAME)"
}

Write-Host "Enabling Cloud Run & Cloud Build APIs..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

Write-Host "Deploying $ServiceName to Google Cloud Run ($Region) with WebSocket session affinity..."
gcloud run deploy $ServiceName `
  --source . `
  --region $Region `
  --platform managed `
  --allow-unauthenticated `
  --port 8080 `
  --memory 1Gi `
  --cpu 2 `
  --max-instances 1 `
  --timeout=300 `
  --session-affinity `
  --set-env-vars $EnvVars
