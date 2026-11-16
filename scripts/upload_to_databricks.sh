#!/usr/bin/env bash
# Push landing/ (Bronze input) and data/ (local Silver/Gold) to a Unity Catalog Volume.
# Uses the Databricks CLI profile in ~/.databrickscfg; no credentials live in this repo.
# Usage: VOLUME=/Volumes/workspace/market_vs_model/raw bash scripts/upload_to_databricks.sh
set -euo pipefail
VOLUME="${VOLUME:?set VOLUME to a Unity Catalog Volume path, e.g. /Volumes/workspace/market_vs_model/raw}"
databricks fs mkdirs "dbfs:${VOLUME}"
databricks fs cp -r --overwrite landing "dbfs:${VOLUME}/landing"
databricks fs cp -r --overwrite data "dbfs:${VOLUME}/data"
echo "Uploaded to ${VOLUME}"
