"""Second prop-pricing model. Reads its inputs from the warehouse (Snowflake on GCP, DuckDB locally),
Kalshi's live stream included, and loads its results back with model_v2.publish.

Nothing in pipeline/, evaluation/, or sql/ is imported for training. The comparison
harness, added later, is the only place that calls the original model.
"""
