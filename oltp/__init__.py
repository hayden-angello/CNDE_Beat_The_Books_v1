"""The operational store: a normalized Postgres database for the live side of the project.

It holds what changes by the minute and what a person acts on: the sportsbook prices as they
are collected, the boards the model produces from them, and the picks someone chooses to track.
It keeps current state only (a traded player's team is overwritten); the warehouse is where
history and analysis live, and warehouse.export reads its quotes and picks from here.

In the cloud this is Cloud SQL for PostgreSQL; locally it is the postgres service in
docker-compose.yml. Set OLTP_URL in .env to turn it on. Without it the pipeline reads the same
data from files, so nothing else depends on a database being up.
"""
