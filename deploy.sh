#!/usr/bin/env bash
set -euo pipefail

# Load .env if present
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

SERVICE_NAME="${SERVICE_NAME:-coldchain-sathi}"
REGION="${REGION:-us-central1}"
GEMINI_LIVE_MODEL="${GEMINI_LIVE_MODEL:-gemini-3.8-live}"
GEMINI_EMBEDDING_MODEL="${GEMINI_EMBEDDING_MODEL:-gemini-embedding-2}"

if [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "ERROR: GEMINI_API_KEY is not set. Export GEMINI_API_KEY or set it in .env before deploying."
  exit 1
fi

echo "Deploying ${SERVICE_NAME} to Google Cloud Run (${REGION})..."

ENV_VARS="GEMINI_API_KEY=${GEMINI_API_KEY},GEMINI_LIVE_MODEL=${GEMINI_LIVE_MODEL},GEMINI_EMBEDDING_MODEL=${GEMINI_EMBEDDING_MODEL}"

# Only forward DATABASE_URL if it points to a cloud database (not localhost / docker 'db')
if [ -n "${DATABASE_URL:-}" ] && [[ "${DATABASE_URL}" != *"@localhost"* ]] && [[ "${DATABASE_URL}" != *"@127.0.0.1"* ]] && [[ "${DATABASE_URL}" != *"@db:"* ]]; then
  ENV_VARS="${ENV_VARS},DATABASE_URL=${DATABASE_URL}"
fi
if [ -n "${GCS_BUCKET_NAME:-}" ]; then
  ENV_VARS="${ENV_VARS},GCS_BUCKET_NAME=${GCS_BUCKET_NAME}"
fi

gcloud run services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com 2>/dev/null || \
  gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

gcloud run deploy "${SERVICE_NAME}" \
  --source . \
  --region "${REGION}" \
  --platform managed \
  --allow-unauthenticated \
  --port 8080 \
  --memory 1Gi \
  --cpu 2 \
  --max-instances 1 \
  --timeout=300 \
  --session-affinity \
  --set-env-vars "${ENV_VARS}"

echo "Deployment complete!"
