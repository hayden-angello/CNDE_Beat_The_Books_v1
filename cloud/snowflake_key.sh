#!/usr/bin/env bash
# Make the Snowflake service user's key pair, in Cloud Shell. The private key goes straight into Secret
# Manager (secret "snowflake-key") and a 0600 file in your Cloud Shell home; only the public half is
# written to the bucket, where cloud/snowflake_setup.sql step 3 reads it.
#   bash cloud/snowflake_key.sh BUCKET
set -euo pipefail
BUCKET="${1:?pass the bucket name}"
umask 077
openssl genrsa 2048 2>/dev/null | openssl pkcs8 -topk8 -nocrypt -out "$HOME/.mvm_sf_key.p8"
gcloud services enable secretmanager.googleapis.com
gcloud secrets describe snowflake-key >/dev/null 2>&1 && \
  gcloud secrets versions add snowflake-key --data-file="$HOME/.mvm_sf_key.p8" || \
  gcloud secrets create snowflake-key --data-file="$HOME/.mvm_sf_key.p8"
openssl rsa -in "$HOME/.mvm_sf_key.p8" -pubout 2>/dev/null | grep -v '^-----' | tr -d '\n' > /tmp/mvm_pub.txt
gcloud storage cp /tmp/mvm_pub.txt "gs://${BUCKET}/keys/mvm_pub.txt"
echo "public key uploaded; now run step 3 of cloud/snowflake_setup.sql"
