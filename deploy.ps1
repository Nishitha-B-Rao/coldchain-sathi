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

$EnvVars = "GEMINI_API_KEY=$($env:GEMINI_API_KEY),GEMINI_LIVE_MODEL=$LiveModel,GEMINI_EMBEDDING_MODEL=$EmbedModel"
if ($env:DATABASE_URL) { $EnvVars += ",DATABASE_URL=$($env:DATABASE_URL)" }
if ($env:GCS_BUCKET_NAME) { $EnvVars += ",GCS_BUCKET_NAME=$($env:GCS_BUCKET_NAME)" }

Write-Host "Deploying $ServiceName to Google Cloud Run ($Region) with --timeout=300 and --session-affinity..."
gcloud run deploy $ServiceName `
  --source . `
  --region $Region `
  --platform managed `
  --allow-unauthenticated `
  --port 8080 `
  --memory 1Gi `
  --cpu 2 `
  --timeout=300 `
  --session-affinity `
  --set-env-vars $EnvVars
