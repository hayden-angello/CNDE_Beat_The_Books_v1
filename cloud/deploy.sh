#!/usr/bin/env bash
# Google Cloud steps, one at a time: cloud/deploy.sh <step>
# Needs the gcloud CLI signed in (gcloud auth login) and these in the environment or .env:
#   GCP_PROJECT, GCP_REGION (default us-central1), GCS_BUCKET
# Everything stays inside the free trial: no step enables a paid tier. Run `teardown` when the course ends.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && set -a && . ./.env && set +a
: "${GCP_PROJECT:?set GCP_PROJECT}" "${GCS_BUCKET:?set GCS_BUCKET}"
REGION="${GCP_REGION:-us-east1}"  # next to Bluesky's us-east relays
APP="mvm-app"

case "${1:-help}" in
  bucket)   # the landing zone: raw files and the warehouse stage files
    gcloud storage buckets create "gs://${GCS_BUCKET}" --project "$GCP_PROJECT" --location "$REGION" \
      --uniform-bucket-level-access ;;
  capture)  # the live capture service on Cloud Run: one always-on instance writing parts to the bucket
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud iam service-accounts describe "$SA" --project "$GCP_PROJECT" >/dev/null 2>&1 || \
      gcloud iam service-accounts create mvm-capture --project "$GCP_PROJECT" --display-name "Market vs. Model capture"
    gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET}" --member "serviceAccount:${SA}" \
      --role roles/storage.objectAdmin >/dev/null
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run deploy mvm-capture --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --no-allow-unauthenticated --min-instances 1 --max-instances 1 \
      --no-cpu-throttling --cpu 1 --memory 1Gi --timeout 3600 \
      --set-env-vars "STREAM_SINK=gs://${GCS_BUCKET}/landing,BLUESKY_COLLECTIONS=all,PART_SECONDS=300" ;;
  capture-status)  # how much the streams have landed, from the manifests
    gcloud storage du -s "gs://${GCS_BUCKET}/landing/bluesky" "gs://${GCS_BUCKET}/landing/kalshi_quotes" || true
    gcloud run services logs read mvm-capture --project "$GCP_PROJECT" --region "$REGION" --limit 20 || true ;;
  upload)   # land the raw files and the stage files; rsync only sends what changed
    gcloud storage rsync -r landing "gs://${GCS_BUCKET}/landing"
    [ -d capture ] && gcloud storage rsync -r capture "gs://${GCS_BUCKET}/capture"
    gcloud storage rsync -r data/warehouse_stage "gs://${GCS_BUCKET}/stage" ;;
  grant-snowflake)  # let Snowflake's service account read the bucket (the account comes from snowflake_setup.sql)
    gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET}" \
      --member "serviceAccount:${2:?pass the STORAGE_GCP_SERVICE_ACCOUNT value}" --role roles/storage.objectViewer ;;
  app)      # the dashboard on Cloud Run, reading Snowflake as the read-only role. Private by default:
            # open it with `gcloud run services proxy mvm-app --region $REGION --port 8080` and Web Preview.
    SA="mvm-app@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud iam service-accounts describe "$SA" --project "$GCP_PROJECT" >/dev/null 2>&1 || \
      gcloud iam service-accounts create mvm-app --project "$GCP_PROJECT" --display-name "Market vs. Model dashboard"
    gcloud secrets add-iam-policy-binding snowflake-key --project "$GCP_PROJECT" --member "serviceAccount:${SA}" \
      --role roles/secretmanager.secretAccessor >/dev/null
    # the operational store (cloud/cloudsql_up.sh), when it exists: the pick tracker writes there
    OLTP_FLAGS=() SECRETS="/secrets/snowflake.p8=snowflake-key:latest"
    if gcloud secrets describe cloudsql-oltp-url --project "$GCP_PROJECT" >/dev/null 2>&1; then
      gcloud secrets add-iam-policy-binding cloudsql-oltp-url --project "$GCP_PROJECT" \
        --member "serviceAccount:${SA}" --role roles/secretmanager.secretAccessor >/dev/null
      gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:${SA}" \
        --role roles/cloudsql.client --condition None >/dev/null
      OLTP_FLAGS=(--add-cloudsql-instances "$(gcloud sql instances describe mvm-oltp --project "$GCP_PROJECT" \
        --format 'value(connectionName)')")
      SECRETS="${SECRETS},OLTP_URL=cloudsql-oltp-url:latest"
    fi
    gcloud run deploy "$APP" --project "$GCP_PROJECT" --region "$REGION" --source . --service-account "$SA" \
      --no-allow-unauthenticated --memory 2Gi --cpu 1 --max-instances 1 --timeout 300 "${OLTP_FLAGS[@]}" \
      --set-secrets "$SECRETS" \
      --set-env-vars "WAREHOUSE_TARGET=snowflake,SNOWFLAKE_ACCOUNT=${SNOWFLAKE_ACCOUNT:-FYQPVSG-MX47817},SNOWFLAKE_USER=MVM_SERVICE,SNOWFLAKE_ROLE=MVM_READER,SNOWFLAKE_WAREHOUSE=MVM_WH,SNOWFLAKE_DATABASE=MARKET_VS_MODEL,SNOWFLAKE_PRIVATE_KEY_FILE=/secrets/snowflake.p8" ;;
  status)
    gcloud storage du -s "gs://${GCS_BUCKET}" || true
    gcloud run services describe "$APP" --project "$GCP_PROJECT" --region "$REGION" --format 'value(status.url)' || true ;;
  teardown) # remove what costs credits; the bucket is kept unless you delete it yourself
    gcloud run services delete "$APP" --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete mvm-capture --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    echo "Delete the Cloud SQL instance in the console, and the bucket with: gcloud storage rm -r gs://${GCS_BUCKET}" ;;
  *) grep -E '^  [a-z-]+\)' "$0" | sed 's/)  *#/  /' ;;
esac
