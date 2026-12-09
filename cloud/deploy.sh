#!/usr/bin/env bash
# Google Cloud steps, one at a time: cloud/deploy.sh <step>
# Needs the gcloud CLI signed in (gcloud auth login) and these in the environment or .env:
#   GCP_PROJECT, GCP_REGION (default us-central1), GCS_BUCKET
# Everything stays inside the free trial: no step enables a paid tier. Run `teardown` when the course ends.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && set -a && . ./.env && set +a
# The project's own values when nothing is set (not secrets; they are in docs/cloud.md), so a fresh Cloud Shell
# only needs `bash cloud/deploy.sh <step>`
GCP_PROJECT="${GCP_PROJECT:-project-6ce17250-dd85-46ca-858}"
GCS_BUCKET="${GCS_BUCKET:-cnde-btb-127429465661}"
REGION="${GCP_REGION:-us-east1}"  # next to Bluesky's us-east relays
APP="mvm-app"

# grant MEMBER ROLE GROUP NAME [FLAGS...]: add an IAM binding only when it is missing. Reading a policy needs only
# Editor; changing one needs Owner (or an admin role), so with the bindings already in place an Editor can deploy.
grant() {
  local member=$1 role=$2 group=$3 name=$4; shift 4
  local flags=() extra=()
  for arg in "$@"; do [ "$arg" = "--condition=None" ] && extra+=("$arg") || flags+=("$arg"); done
  # shellcheck disable=SC2086
  if gcloud $group get-iam-policy "$name" "${flags[@]}" --flatten='bindings[].members' \
       --format='csv[no-heading](bindings.role,bindings.members)' 2>/dev/null | grep -qxF "${role},${member}"; then
    return 0
  fi
  # shellcheck disable=SC2086
  gcloud $group add-iam-policy-binding "$name" "${flags[@]}" "${extra[@]}" --member "$member" --role "$role" >/dev/null
}

# oltp_access SA: when the operational store exists (cloud/cloudsql_up.sh), let SA connect to it, add its URL to
# SECRETS as OLTP_URL, and set OLTP_INSTANCE to the Cloud SQL instance to attach (empty when there is no store).
oltp_access() {
  OLTP_INSTANCE=""
  gcloud secrets describe cloudsql-oltp-url --project "$GCP_PROJECT" >/dev/null 2>&1 || return 0
  grant "serviceAccount:$1" roles/secretmanager.secretAccessor secrets cloudsql-oltp-url --project "$GCP_PROJECT"
  grant "serviceAccount:$1" roles/cloudsql.client projects "$GCP_PROJECT" --condition=None
  OLTP_INSTANCE=$(gcloud sql instances describe mvm-oltp --project "$GCP_PROJECT" --format 'value(connectionName)')
  SECRETS="${SECRETS},OLTP_URL=cloudsql-oltp-url:latest"
}

case "${1:-help}" in
  bucket)   # the landing zone: raw files and the warehouse stage files
    gcloud storage buckets create "gs://${GCS_BUCKET}" --project "$GCP_PROJECT" --location "$REGION" \
      --uniform-bucket-level-access ;;
  capture)  # the live capture service on Cloud Run: one always-on instance writing parts to the bucket
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud iam service-accounts describe "$SA" --project "$GCP_PROJECT" >/dev/null 2>&1 || \
      gcloud iam service-accounts create mvm-capture --project "$GCP_PROJECT" --display-name "Market vs. Model capture"
    grant "serviceAccount:${SA}" roles/storage.objectAdmin "storage buckets" "gs://${GCS_BUCKET}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run deploy mvm-capture --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --no-allow-unauthenticated --min-instances 1 --max-instances 1 \
      --no-cpu-throttling --cpu 1 --memory 1Gi --timeout 3600 \
      --set-env-vars "STREAM_SINK=gs://${GCS_BUCKET}/landing,BLUESKY_COLLECTIONS=all,PART_SECONDS=300" ;;
  firehose) # Bluesky's raw firehose (stream/firehose.py), its own always-on service so it can't touch mvm-capture
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    grant "serviceAccount:${SA}" roles/storage.objectAdmin "storage buckets" "gs://${GCS_BUCKET}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run deploy mvm-firehose --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --no-allow-unauthenticated --min-instances 1 --max-instances 1 \
      --no-cpu-throttling --cpu 1 --memory 1Gi --timeout 3600 --command python --args=-m,stream.firehose \
      --set-env-vars "STREAM_SINK=gs://${GCS_BUCKET}/landing,PART_SECONDS=300" ;;
  news)     # GDELT's world news as published, and its NFL rows (stream/gdelt.py live): its own always-on
            # service, so it can't touch mvm-capture. A timer would be cheaper but needs an IAM grant from an Owner.
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    grant "serviceAccount:${SA}" roles/storage.objectAdmin "storage buckets" "gs://${GCS_BUCKET}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run deploy mvm-news --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --no-allow-unauthenticated --min-instances 1 --max-instances 1 \
      --no-cpu-throttling --cpu 1 --memory 1Gi --timeout 3600 --command python --args=-m,stream.gdelt,live \
      --set-env-vars "STREAM_SINK=gs://${GCS_BUCKET}/landing" ;;
  news-history) # the NFL rows of GDELT's past files (stream/gdelt.py backfill), newest day first:
            # cloud/deploy.sh news-history [first UTC day] [last UTC day]. Runs for hours; a rerun skips what landed.
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    FIRST="${2:-2025-06-01}"; LAST="${3:-$(date -u +%F)}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run jobs deploy mvm-news-history --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --tasks "${NEWS_TASKS:-16}" --parallelism "${NEWS_TASKS:-16}" --cpu 1 --memory 1Gi \
      --task-timeout 24h --max-retries 3 --command python \
      --args="-m,stream.gdelt,backfill,--sink,gs://${GCS_BUCKET}/landing,--start,${FIRST},--end,${LAST}"
    gcloud run jobs execute mvm-news-history --project "$GCP_PROJECT" --region "$REGION" ;;
  news-whole) # GDELT's past files kept whole, as the live service keeps them (stream/gdelt.py backfill --stream
            # gdelt_news): cloud/deploy.sh news-whole [first UTC day] [last UTC day]. A job of its own, so the
            # NFL-rows job is not redeployed while it runs. A rerun skips what landed.
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    FIRST="${2:-2026-09-01}"; LAST="${3:-$(date -u +%F)}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run jobs deploy mvm-news-whole --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --tasks "${NEWS_TASKS:-16}" --parallelism "${NEWS_TASKS:-16}" --cpu 1 --memory 1Gi \
      --task-timeout 24h --max-retries 3 --command python \
      --args="-m,stream.gdelt,backfill,--stream,gdelt_news,--sink,gs://${GCS_BUCKET}/landing,--start,${FIRST},--end,${LAST}"
    gcloud run jobs execute mvm-news-whole --project "$GCP_PROJECT" --region "$REGION" ;;
  polymarket) # Polymarket's NFL markets, order books and its whole trade tape (stream/polymarket.py): its own
            # always-on service, so it can't touch mvm-capture
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    grant "serviceAccount:${SA}" roles/storage.objectAdmin "storage buckets" "gs://${GCS_BUCKET}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run deploy mvm-polymarket --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --no-allow-unauthenticated --min-instances 1 --max-instances 1 \
      --no-cpu-throttling --cpu 1 --memory 1Gi --timeout 3600 --command python --args=-m,stream.polymarket \
      --set-env-vars "STREAM_SINK=gs://${GCS_BUCKET}/landing,PART_SECONDS=300" ;;
  kalshi-history) # every past trade of Kalshi's priced NFL series (ingest/kalshi_trades_history.py), one task held
            # well under Kalshi's rate limit so the live capture is never starved. Runs for hours; a rerun resumes.
    SA="mvm-capture@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud run jobs deploy mvm-kalshi-history --project "$GCP_PROJECT" --region "$REGION" --source . \
      --service-account "$SA" --tasks 1 --cpu 1 --memory 2Gi --task-timeout 24h --max-retries 3 --command python \
      --args="-m,ingest.kalshi_trades_history,--sink,gs://${GCS_BUCKET}/landing,--since,${2:-2025-08-01}"
    gcloud run jobs execute mvm-kalshi-history --project "$GCP_PROJECT" --region "$REGION" ;;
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
    grant "serviceAccount:${SA}" roles/secretmanager.secretAccessor secrets snowflake-key --project "$GCP_PROJECT"
    SECRETS="/secrets/snowflake.p8=snowflake-key:latest"
    oltp_access "$SA"  # the pick tracker writes to the operational store
    gcloud run deploy "$APP" --project "$GCP_PROJECT" --region "$REGION" --source . --service-account "$SA" \
      --no-allow-unauthenticated --memory 2Gi --cpu 1 --max-instances 1 --timeout 300 \
      ${OLTP_INSTANCE:+--add-cloudsql-instances "$OLTP_INSTANCE"} --set-secrets "$SECRETS" \
      --set-env-vars "WAREHOUSE_TARGET=snowflake,SNOWFLAKE_ACCOUNT=${SNOWFLAKE_ACCOUNT:-PSBXEVH-YD10556},SNOWFLAKE_USER=MVM_SERVICE,SNOWFLAKE_ROLE=MVM_READER,SNOWFLAKE_WAREHOUSE=MVM_WH,SNOWFLAKE_DATABASE=MARKET_VS_MODEL,SNOWFLAKE_PRIVATE_KEY_FILE=/secrets/snowflake.p8" ;;
  refresh)  # the scheduled refresh as a Cloud Run job (cloud/refresh.py); the lake lives in gs://BUCKET/lake/
    SA="mvm-refresh@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud iam service-accounts describe "$SA" --project "$GCP_PROJECT" >/dev/null 2>&1 || \
      gcloud iam service-accounts create mvm-refresh --project "$GCP_PROJECT" --display-name "Market vs. Model refresh"
    grant "serviceAccount:${SA}" roles/storage.objectAdmin "storage buckets" "gs://${GCS_BUCKET}"
    SECRETS="/secrets/snowflake.p8=snowflake-key:latest"
    for secret in snowflake-key odds-api-key oddspapi-key; do
      gcloud secrets describe "$secret" --project "$GCP_PROJECT" >/dev/null 2>&1 || continue
      grant "serviceAccount:${SA}" roles/secretmanager.secretAccessor secrets "$secret" --project "$GCP_PROJECT"
    done
    # the sportsbook key is optional: without it the job skips the odds steps (create it with docs/cloud.md)
    gcloud secrets describe odds-api-key --project "$GCP_PROJECT" >/dev/null 2>&1 && \
      SECRETS="${SECRETS},ODDS_API_KEY=odds-api-key:latest"
    # so is the OddsPapi key (sharp prices for +EV, free plan): without it +EV uses our books' consensus only
    gcloud secrets describe oddspapi-key --project "$GCP_PROJECT" >/dev/null 2>&1 && \
      SECRETS="${SECRETS},ODDSPAPI_KEY=oddspapi-key:latest"
    oltp_access "$SA"  # each run writes its quotes and boards to the operational store; Snowflake is built from it
    gcloud run jobs deploy mvm-refresh --project "$GCP_PROJECT" --region "$REGION" --source . \
      --service-account "$SA" --cpu 2 --memory 8Gi --task-timeout 4h --max-retries 0 \
      ${OLTP_INSTANCE:+--set-cloudsql-instances "$OLTP_INSTANCE"} \
      --command python --args cloud/refresh.py,--mode,board --set-secrets "$SECRETS" \
      --set-env-vars "GCS_BUCKET=${GCS_BUCKET},SNOWFLAKE_ACCOUNT=${SNOWFLAKE_ACCOUNT:-PSBXEVH-YD10556},SNOWFLAKE_USER=MVM_SERVICE,SNOWFLAKE_ROLE=MVM_LOADER,SNOWFLAKE_WAREHOUSE=MVM_WH,SNOWFLAKE_DATABASE=MARKET_VS_MODEL,SNOWFLAKE_PRIVATE_KEY_FILE=/secrets/snowflake.p8" ;;
  schedule) # when the refresh runs (Chicago time). Board before each slate, closing prices before kickoff,
            # Kalshi + grading Tuesday and Friday mornings. Four Cloud Scheduler jobs, a few cents a month.
    SA="mvm-refresh@${GCP_PROJECT}.iam.gserviceaccount.com"
    gcloud services enable cloudscheduler.googleapis.com --project "$GCP_PROJECT"
    grant "serviceAccount:${SA}" roles/run.jobsExecutorWithOverrides "run jobs" mvm-refresh \
      --project "$GCP_PROJECT" --region "$REGION"  # the timers pass --mode
    URI="https://run.googleapis.com/v2/projects/${GCP_PROJECT}/locations/${REGION}/jobs/mvm-refresh:run"
    while IFS='|' read -r name cron mode; do
      body="{\"overrides\":{\"containerOverrides\":[{\"args\":[\"cloud/refresh.py\",\"--mode\",\"${mode}\"]}]}}"
      verb=create; gcloud scheduler jobs describe "$name" --project "$GCP_PROJECT" --location "$REGION" \
        >/dev/null 2>&1 && verb=update
      gcloud scheduler jobs "$verb" http "$name" --project "$GCP_PROJECT" --location "$REGION" \
        --schedule "$cron" --time-zone America/Chicago --http-method POST --uri "$URI" \
        --headers Content-Type=application/json --message-body "$body" \
        --oauth-service-account-email "$SA" >/dev/null && echo "$name: $cron ($mode)"
    done <<'JOBS'
mvm-board|0 9 * * 0,4|board
mvm-close-night|15 18 * * 1,4|close
mvm-close-sunday|0 11,14,18 * * 0|close
mvm-full|0 6 * * 2,5|full
JOBS
    ;;
  budget)   # an email to the billing owner at 50%, 90% and 100% of $100 a month of spend, before credits
    BA=$(gcloud billing projects describe "$GCP_PROJECT" --format='value(billingAccountName)')
    gcloud services enable billingbudgets.googleapis.com --project "$GCP_PROJECT"
    gcloud billing budgets list --billing-account "${BA#billingAccounts/}" --format='value(displayName)' \
      | grep -qx 'Market vs Model monthly' && { echo "budget already exists"; exit 0; }
    gcloud billing budgets create --billing-account "${BA#billingAccounts/}" --display-name 'Market vs Model monthly' \
      --budget-amount 100USD --threshold-rule percent=0.5 --threshold-rule percent=0.9 \
      --threshold-rule percent=1.0 --credit-types-treatment exclude-all-credits \
      --filter-projects "projects/${GCP_PROJECT}" --format='value(name)' ;;
  scan)     # one pass over the full Bluesky stream for posts naming players (stream/player_scan.py):
            # cloud/deploy.sh scan [first UTC day] [last UTC day]; 8 tasks in parallel, then the summary
    SA="mvm-refresh@${GCP_PROJECT}.iam.gserviceaccount.com"
    FIRST="${2:-2026-11-17}"; LAST="${3:-$(date -u -d yesterday +%F)}"; OUT="gs://${GCS_BUCKET}/lake/data/bluesky_player_scan"
    ROSTERS="gs://${GCS_BUCKET}/lake/landing/nflverse/weekly_rosters/roster_weekly_2026.parquet"
    gcloud run jobs deploy mvm-player-scan --project "$GCP_PROJECT" --region "$REGION" --source . \
      --service-account "$SA" --tasks "${SCAN_TASKS:-8}" --parallelism "${SCAN_TASKS:-8}" --cpu 2 --memory 4Gi \
      --task-timeout 3h --max-retries 1 --command python \
      --args="-m,stream.player_scan,scan,--source,gs://${GCS_BUCKET}/landing/bluesky,--rosters,${ROSTERS},--start,${FIRST},--end,${LAST},--out,${OUT},--workers,2"
    gcloud storage rm -r "${OUT}/mentions" "${OUT}/deletions" "${OUT}/stats" 2>/dev/null || true  # no leftovers from a past run
    gcloud run jobs execute mvm-player-scan --project "$GCP_PROJECT" --region "$REGION" --wait
    gcloud run jobs execute mvm-player-scan --project "$GCP_PROJECT" --region "$REGION" --wait --tasks 1 \
      --args="-m,stream.player_scan,summarize,--out,${OUT}"
    gcloud storage cat "${OUT}/summary/bluesky_player_scan.md" ;;
  decode-firehose)  # decode the raw firehose and count it beside Jetstream, by UTC hour (stream/firehose_decode.py):
            # cloud/deploy.sh decode-firehose FIRST_UTC_DAY [LAST_UTC_DAY] [HOURS, e.g. 13 or 0-23]
            # its own job; reads landing/ and writes gs://BUCKET/derived/, never touching mvm-capture or
            # mvm-firehose. DECODE_TASKS (default 8) tasks in parallel, 2 workers each; finished hours are skipped
            # (each option is --name=value: gcloud refuses an --args list that holds the same value twice).
            # DECODE_FORCE=1 redoes hours that are already done
    SA="mvm-refresh@${GCP_PROJECT}.iam.gserviceaccount.com"
    FIRST="${2:?first UTC day, e.g. 2026-12-05}"; LAST="${3:-$FIRST}"; HOURS="${4:-0-23}"
    OUT="gs://${GCS_BUCKET}/derived"; TASKS="${DECODE_TASKS:-8}"
    BUILD=$(mktemp -d) && cp -r stream "$BUILD/" && cp stream/Dockerfile "$BUILD/Dockerfile"
    gcloud run jobs deploy mvm-firehose-decode --project "$GCP_PROJECT" --region "$REGION" --source "$BUILD" \
      --service-account "$SA" --tasks "$TASKS" --parallelism "$TASKS" --cpu 2 --memory 4Gi \
      --task-timeout 3h --max-retries 1 --command python \
      --args="-m,stream.firehose_decode,run,--landing=gs://${GCS_BUCKET}/landing,--out=${OUT},--start=${FIRST},--end=${LAST},--hours=${HOURS},--workers=2${DECODE_FORCE:+,--force}"
    gcloud run jobs execute mvm-firehose-decode --project "$GCP_PROJECT" --region "$REGION" --wait
    gcloud run jobs execute mvm-firehose-decode --project "$GCP_PROJECT" --region "$REGION" --wait --tasks 1 \
      --args="-m,stream.firehose_decode,summarize,--out=${OUT}"
    gcloud storage cat "${OUT}/summary/firehose_decode.md" ;;
  run)      # run the refresh now: cloud/deploy.sh run board|close|rebuild|grade|full
            # rebuild reloads Snowflake from the lake and does not call Kalshi. full does.
    gcloud run jobs execute mvm-refresh --project "$GCP_PROJECT" --region "$REGION" \
      --args "cloud/refresh.py,--mode,${2:-board}" ;;
  status)   # one look at everything that runs (no bucket size: listing 100k+ objects takes minutes): capture revision, recent refresh runs, timers, today's parts
    echo "== services (revision, deployed)"
    for svc in mvm-capture mvm-firehose mvm-news mvm-polymarket "$APP"; do
      gcloud run services describe "$svc" --project "$GCP_PROJECT" --region "$REGION" \
        --format "value(metadata.name,status.latestReadyRevisionName,metadata.annotations.'serving.knative.dev/lastModifier',status.conditions[0].lastTransitionTime)" || true
    done
    echo "== last 6 refresh runs (name, succeeded, started)"
    gcloud run jobs executions list --job mvm-refresh --project "$GCP_PROJECT" --region "$REGION" --limit 6 \
      --format 'value(name,status.conditions[0].status,status.startTime)' || true
    echo "== timers"
    gcloud scheduler jobs list --project "$GCP_PROJECT" --location "$REGION" --format 'value(name.basename(),state,schedule)' || true
    echo "== parts landed today (UTC) per stream"
    for src in bluesky bluesky_nfl bluesky_firehose kalshi_quotes kalshi_market_details kalshi_trades \
               gdelt_news gdelt_nfl polymarket_events polymarket_markets polymarket_books polymarket_trades \
               polymarket_fills kalshi_trades_history; do
      printf '%s ' "$src"; gcloud storage ls "gs://${GCS_BUCKET}/landing/${src}/dt=$(date -u +%F)/**" 2>/dev/null | wc -l
    done ;;
  teardown) # remove what costs credits; the bucket is kept unless you delete it yourself
    for j in mvm-board mvm-close-night mvm-close-sunday mvm-full; do
      gcloud scheduler jobs delete "$j" --project "$GCP_PROJECT" --location "$REGION" --quiet || true; done
    gcloud run jobs delete mvm-refresh --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run jobs delete mvm-player-scan --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run jobs delete mvm-news-history --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run jobs delete mvm-news-whole --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run jobs delete mvm-kalshi-history --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run jobs delete mvm-firehose-decode --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete mvm-firehose --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete mvm-news --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete mvm-polymarket --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete "$APP" --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    gcloud run services delete mvm-capture --project "$GCP_PROJECT" --region "$REGION" --quiet || true
    echo "Delete the Cloud SQL instance in the console, and the bucket with: gcloud storage rm -r gs://${GCS_BUCKET}" ;;
  *) grep -E '^  [a-z-]+\)' "$0" | sed 's/)  *#/  /' ;;
esac
