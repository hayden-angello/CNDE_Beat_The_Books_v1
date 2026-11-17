"""Bring the operational store up to date. Run: python -m oltp.load"""
import logging

from oltp import store

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not store.configured():
        raise SystemExit("OLTP_URL is not set. Put OLTP_URL=postgresql://user:password@host:5432/dbname in .env "
                         "(docker compose up postgres starts a local one).")
    connection = store.connect()
    try:
        for table, rows in store.load_all(connection).items():
            print(f"{table:14s} {rows:>8,}")
    finally:
        connection.close()
