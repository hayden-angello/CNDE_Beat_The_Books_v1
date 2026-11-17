#!/usr/bin/env bash
# One command, run in Cloud Shell, that takes the live capture from nothing to running:
# enables the APIs, creates the landing bucket, and deploys the capture service on Cloud Run.
#   bash cloud/capture_up.sh [PROJECT_ID]
# Safe to run again: every step skips what already exists.
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="${1:-$(gcloud config get-value project 2>/dev/null)}"
[ -n "$PROJECT" ] || PROJECT=$(gcloud projects list --format='value(projectId)' --limit 1)
gcloud config set project "$PROJECT" >/dev/null
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
export GCP_PROJECT="$PROJECT" GCP_REGION="${GCP_REGION:-us-east1}" GCS_BUCKET="${GCS_BUCKET:-cnde-btb-${NUMBER}}"
echo "project $GCP_PROJECT, region $GCP_REGION, bucket gs://$GCS_BUCKET"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  storage.googleapis.com iam.googleapis.com logging.googleapis.com
gcloud storage buckets describe "gs://$GCS_BUCKET" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$GCS_BUCKET" --location "$GCP_REGION" --uniform-bucket-level-access
# Builds run as the default compute account in new projects; it needs to read the source and push the image.
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:${NUMBER}-compute@developer.gserviceaccount.com" \
  --role roles/run.builder --condition None >/dev/null 2>&1 || true
gcloud config set run/region "$GCP_REGION" >/dev/null
CLOUDSDK_CORE_DISABLE_PROMPTS=1 bash cloud/deploy.sh capture
echo "capture is running; check with: python3 -m stream.profile gs://$GCS_BUCKET/landing"
