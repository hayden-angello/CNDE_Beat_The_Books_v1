-- One-time Snowflake setup, as run on 17 Nov 2026 in the first account and again on 25 Nov in PSBXEVH-YD10556
-- (AWS us-east-2) as ACCOUNTADMIN, after the first account's trial ended. A new account only needs this file,
-- the bucket grant it prints, and a refresh run: everything in Snowflake is rebuilt from Cloud Storage.
-- Safe to run again. Nothing here stores a secret: the service user signs in with a key pair whose
-- private half lives only in Google Secret Manager (secret "snowflake-key").

-- 1. Compute, database and two roles: one that loads and builds, one that only reads (app, MCP).
CREATE WAREHOUSE IF NOT EXISTS MVM_WH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE;
CREATE DATABASE IF NOT EXISTS MARKET_VS_MODEL;
CREATE SCHEMA IF NOT EXISTS MARKET_VS_MODEL.RAW;
CREATE ROLE IF NOT EXISTS MVM_LOADER;
CREATE ROLE IF NOT EXISTS MVM_READER;
GRANT USAGE ON WAREHOUSE MVM_WH TO ROLE MVM_LOADER;
GRANT USAGE ON WAREHOUSE MVM_WH TO ROLE MVM_READER;
GRANT ALL ON DATABASE MARKET_VS_MODEL TO ROLE MVM_LOADER;
GRANT ALL ON SCHEMA MARKET_VS_MODEL.RAW TO ROLE MVM_LOADER;
GRANT USAGE ON DATABASE MARKET_VS_MODEL TO ROLE MVM_READER;
GRANT USAGE ON FUTURE SCHEMAS IN DATABASE MARKET_VS_MODEL TO ROLE MVM_READER;
GRANT SELECT ON FUTURE TABLES IN DATABASE MARKET_VS_MODEL TO ROLE MVM_READER;
GRANT SELECT ON FUTURE VIEWS IN DATABASE MARKET_VS_MODEL TO ROLE MVM_READER;
-- RAW exists before the future-schema grant above, so that grant never reached it (found 8 Dec). Grant it here.
-- New RAW tables still get SELECT from the database-level future grant: add no schema-level future grant on RAW,
-- since it would replace the database-level ones there.
GRANT USAGE ON SCHEMA MARKET_VS_MODEL.RAW TO ROLE MVM_READER;
GRANT SELECT ON ALL TABLES IN SCHEMA MARKET_VS_MODEL.RAW TO ROLE MVM_READER;
GRANT SELECT ON ALL EXTERNAL TABLES IN SCHEMA MARKET_VS_MODEL.RAW TO ROLE MVM_READER;
GRANT SELECT ON ALL VIEWS IN SCHEMA MARKET_VS_MODEL.RAW TO ROLE MVM_READER;
GRANT ROLE MVM_READER TO ROLE MVM_LOADER;
GRANT ROLE MVM_LOADER TO ROLE SYSADMIN;
GRANT EXECUTE TASK ON ACCOUNT TO ROLE MVM_LOADER;

-- 2. Read access to the landing bucket. DESC prints a Google service account; give it read access:
--    gcloud storage buckets add-iam-policy-binding gs://<BUCKET> --member serviceAccount:<it> --role roles/storage.objectViewer
CREATE STORAGE INTEGRATION IF NOT EXISTS MVM_GCS TYPE = EXTERNAL_STAGE STORAGE_PROVIDER = 'GCS' ENABLED = TRUE
    STORAGE_ALLOWED_LOCATIONS = ('gcs://<BUCKET>/');
GRANT USAGE ON INTEGRATION MVM_GCS TO ROLE MVM_LOADER;
DESC STORAGE INTEGRATION MVM_GCS;

-- 3. The pipeline's own user: TYPE = SERVICE has no password and cannot sign in to Snowsight.
CREATE USER IF NOT EXISTS MVM_SERVICE TYPE = SERVICE DEFAULT_ROLE = MVM_LOADER DEFAULT_WAREHOUSE = MVM_WH
    DEFAULT_NAMESPACE = MARKET_VS_MODEL.RAW COMMENT = 'Market vs. Model pipeline: key-pair sign-in only';
GRANT ROLE MVM_LOADER TO USER MVM_SERVICE;
GRANT ROLE MVM_READER TO USER MVM_SERVICE;
-- Its public key, generated in Cloud Shell (cloud/snowflake_key.sh) and read here from the bucket so it
-- is never copied by hand:
CREATE STAGE IF NOT EXISTS MARKET_VS_MODEL.RAW.KEYS URL = 'gcs://<BUCKET>/keys/' STORAGE_INTEGRATION = MVM_GCS
    FILE_FORMAT = (TYPE = CSV);
EXECUTE IMMEDIATE $$
DECLARE k STRING;
BEGIN
    SELECT $1 INTO :k FROM @MARKET_VS_MODEL.RAW.KEYS/mvm_pub.txt;
    EXECUTE IMMEDIATE 'ALTER USER MVM_SERVICE SET RSA_PUBLIC_KEY = ' || CHR(39) || k || CHR(39);
    RETURN LENGTH(k);
END;
$$;
DROP STAGE IF EXISTS MARKET_VS_MODEL.RAW.KEYS;

-- 4. The stage the batch tables load from (python -m warehouse.build --target snowflake).
CREATE STAGE IF NOT EXISTS MARKET_VS_MODEL.RAW.GCS_STAGE URL = 'gcs://<BUCKET>/stage/' STORAGE_INTEGRATION = MVM_GCS
    FILE_FORMAT = (TYPE = PARQUET);
-- Then, as MVM_LOADER: sql/snowflake/stream_ingest.sql for the live streams.
