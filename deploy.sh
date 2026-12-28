#!/usr/bin/env bash
# Deploy Twilio HirePrep AI to Google Cloud Run (us-east1)
# Usage:
#   export GCP_PROJECT_ID="<your-gcp-project-id>"
#   export PUBLIC_BASE_URL="https://<your-cloud-run-url>"
#   # Only after the Firestore setup in README.md; both default to off:
#   export STORE_BACKEND=firestore
#   export ENABLE_OUTBOUND=true
#   ./deploy.sh

set -euo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID before running deploy.sh}"
REGION="${GCP_REGION:-us-east1}"
SERVICE_NAME="${SERVICE_NAME:-twilio-hireprep-ai}"
RUN_SA="${RUN_SA:-hireprep-run-sa@${GCP_PROJECT_ID}.iam.gserviceaccount.com}"
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-}"
ENABLE_WS_SIGNATURE_CHECK="${ENABLE_WS_SIGNATURE_CHECK:-true}"
STORE_BACKEND="${STORE_BACKEND:-memory}"
ENABLE_OUTBOUND="${ENABLE_OUTBOUND:-false}"
GCS_RECORDINGS_BUCKET="${GCS_RECORDINGS_BUCKET:-}"
GEMINI_EVAL_MODEL="${GEMINI_EVAL_MODEL:-gemini-3.8-flash}"
NO_CPU_THROTTLING="${NO_CPU_THROTTLING:-true}"
MEMORY="${MEMORY:-1Gi}"

echo "Deploying ${SERVICE_NAME} to project ${GCP_PROJECT_ID} (${REGION})..."

ENV_VARS="GCP_PROJECT_ID=${GCP_PROJECT_ID},GEMINI_LIVE_MODEL=gemini-live-1,GEMINI_EVAL_MODEL=${GEMINI_EVAL_MODEL},ENABLE_OUTBOUND=${ENABLE_OUTBOUND},STORE_BACKEND=${STORE_BACKEND},MAX_CALL_SECONDS=300,WRAP_UP_SECONDS=270,MAX_CONCURRENT_CALLS=3,ENABLE_TWILIO_SIGNATURE_CHECK=true,ENABLE_WS_SIGNATURE_CHECK=${ENABLE_WS_SIGNATURE_CHECK}"
if [ -n "${PUBLIC_BASE_URL}" ]; then
  ENV_VARS="${ENV_VARS},PUBLIC_BASE_URL=${PUBLIC_BASE_URL}"
fi
if [ -n "${GCS_RECORDINGS_BUCKET}" ]; then
  ENV_VARS="${ENV_VARS},GCS_RECORDINGS_BUCKET=${GCS_RECORDINGS_BUCKET}"
fi

CPU_FLAG="--cpu-throttling"
if [ "${NO_CPU_THROTTLING}" = "true" ]; then
  CPU_FLAG="--no-cpu-throttling"
fi

SECRETS="GEMINI_API_KEY=GEMINI_API_KEY:1,TWILIO_ACCOUNT_SID=TWILIO_ACCOUNT_SID:1,TWILIO_AUTH_TOKEN=TWILIO_AUTH_TOKEN:1,TWILIO_PHONE_NUMBER=TWILIO_PHONE_NUMBER:1"

# Pin GSM secret versions (A4) instead of :latest so judging behavior is deterministic.
gcloud run deploy "${SERVICE_NAME}" \
  --project="${GCP_PROJECT_ID}" \
  --region="${REGION}" \
  --source="." \
  --service-account="${RUN_SA}" \
  --allow-unauthenticated \
  --timeout=900 \
  --min-instances=0 \
  --max-instances=1 \
  --memory="${MEMORY}" \
  --cpu=1 \
  "${CPU_FLAG}" \
  --set-env-vars="${ENV_VARS}" \
  --set-secrets="${SECRETS}"

echo ""
echo "Deployment complete. First deploy? Re-run with PUBLIC_BASE_URL=https://<service-url> ./deploy.sh"
