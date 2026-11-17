"""Bring the operational store up to date.

Run: python -m oltp.load                    (from the lake files the pipeline writes)
     python -m oltp.load --from-stage DIR   (from warehouse stage files, e.g. in Cloud Shell)
Needs OLTP_URL=postgresql://user:password@host:5432/dbname in .env or the environment.
"""
import argparse
import logging

from oltp import store

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from-stage", metavar="DIR", help="load from warehouse stage files instead of the lake")
    args = parser.parse_args()
    if not store.configured():
        raise SystemExit("OLTP_URL is not set. Put OLTP_URL=postgresql://user:password@host:5432/dbname in .env "
                         "(docker compose up postgres starts a local one).")
    connection = store.connect()
    try:
        result = store.load_from_stage(connection, args.from_stage) if args.from_stage else store.load_all(connection)
        for table, rows in result.items():
            print(f"{table:14s} {rows:>8,}")
    finally:
        connection.close()
