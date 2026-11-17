#!/usr/bin/env bash
# The operational store on Cloud SQL for PostgreSQL, from nothing to loaded. Run in Cloud Shell:
#   bash cloud/cloudsql_up.sh            (safe to run again; every step skips what exists)
# The smallest shared-core instance (db-f1-micro, about $9 a month of trial credit), no backups, one zone.
# The database password is generated here, stored in Secret Manager ("cloudsql-mvm-password") and never
# printed. Connections go through Google's Cloud SQL Auth Proxy, so no IP address is opened to the internet.
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT=$(gcloud config get-value project 2>/dev/null)
REGION="${GCP_REGION:-us-east1}"
INSTANCE=mvm-oltp
gcloud services enable sqladmin.googleapis.com secretmanager.googleapis.com
if ! gcloud sql instances describe "$INSTANCE" >/dev/null 2>&1; then
  gcloud sql instances create "$INSTANCE" --database-version=POSTGRES_16 --edition=ENTERPRISE --tier=db-f1-micro \
    --region="$REGION" --storage-size=10 --no-backup --availability-type=zonal
fi
gcloud sql databases describe mvm --instance "$INSTANCE" >/dev/null 2>&1 || gcloud sql databases create mvm --instance "$INSTANCE"
if ! gcloud secrets describe cloudsql-mvm-password >/dev/null 2>&1; then
  PASSWORD=$(openssl rand -base64 32 | tr -dc 'A-Za-z0-9' | head -c 28)
  printf '%s' "$PASSWORD" | gcloud secrets create cloudsql-mvm-password --data-file=-
  gcloud sql users create mvm --instance "$INSTANCE" --password "$PASSWORD"
fi
PASSWORD=$(gcloud secrets versions access latest --secret cloudsql-mvm-password)
CONNECTION=$(gcloud sql instances describe "$INSTANCE" --format 'value(connectionName)')
# the URL the dashboard on Cloud Run uses: Cloud Run mounts the instance as a Unix socket under /cloudsql
if ! gcloud secrets describe cloudsql-oltp-url >/dev/null 2>&1; then
  printf 'postgresql://mvm:%s@/mvm?host=/cloudsql/%s' "$PASSWORD" "$CONNECTION" | \
    gcloud secrets create cloudsql-oltp-url --data-file=-
fi
if [ ! -x "$HOME/cloud-sql-proxy" ]; then
  curl -sSfo "$HOME/cloud-sql-proxy" \
    https://storage.googleapis.com/cloud-sql-connectors/cloud-sql-proxy/v2.14.1/cloud-sql-proxy.linux.amd64
  chmod +x "$HOME/cloud-sql-proxy"
fi
"$HOME/cloud-sql-proxy" --port 5433 "$CONNECTION" >/tmp/cloudsql-proxy.log 2>&1 &
PROXY=$!
trap 'kill $PROXY 2>/dev/null' EXIT
sleep 4
OLTP_URL="postgresql://mvm:${PASSWORD}@127.0.0.1:5433/mvm" python3 -m oltp.load --from-stage "${1:-data/warehouse_stage}"
echo "loaded into $CONNECTION"
