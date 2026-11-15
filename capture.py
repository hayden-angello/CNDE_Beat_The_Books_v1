"""
Market vs. Model: Sunday capture.

Captures Kalshi NFL markets (REST polling, public, no login) and the Bluesky
Jetstream post stream. Writes raw messages as JSON lines to
./capture/<source>/<YYYYMMDD-HH>.jsonl (append-only Bronze sample) and logs
per-minute message counts and bytes to ./capture/stats.csv (Risk 1 evidence).

Usage:
  pip install websockets requests
  python capture.py --discover                      # find NFL series tickers
  python capture.py --series KXNFLGAME ...          # run the capture
  python capture.py --series KXNFLGAME --orderbooks # also pull order books
Stop with Ctrl+C. Leave it running through the last game.
"""
import argparse
import asyncio
import csv
import json
import os
import time
from collections import defaultdict
from datetime import datetime, timezone

import requests
import websockets

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
JETSTREAM = ("wss://jetstream2.us-east.bsky.network/subscribe"
             "?wantedCollections=app.bsky.feed.post")
OUT = "capture"

stats = defaultdict(lambda: [0, 0])  # source -> [messages, bytes] this minute
totals = defaultdict(lambda: [0, 0])


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class HourlyWriter:
    """Append raw lines to one file per source per UTC hour."""

    def __init__(self, source):
        self.source, self.hour, self.f = source, None, None
        os.makedirs(f"{OUT}/{source}", exist_ok=True)

    def write(self, record: dict):
        line = json.dumps(record, separators=(",", ":"))
        hour = datetime.now(timezone.utc).strftime("%Y%m%d-%H")
        if hour != self.hour:
            if self.f:
                self.f.close()
            self.f = open(f"{OUT}/{self.source}/{hour}.jsonl", "a", encoding="utf-8")
            self.hour = hour
        self.f.write(line + "\n")
        n = len(line.encode())
        for d in (stats, totals):
            d[self.source][0] += 1
            d[self.source][1] += n


def kalshi_get(path, params=None):
    """GET with simple backoff on rate limits."""
    for attempt in range(5):
        r = requests.get(f"{KALSHI}{path}", params=params, timeout=15)
        if r.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Rate limited on {path}")


def discover():
    """Page through open events and print series tickers that look like NFL."""
    found, cursor = {}, None
    while True:
        params = {"status": "open", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = kalshi_get("/events", params)
        for e in data.get("events", []):
            text = f"{e.get('series_ticker', '')} {e.get('title', '')}".upper()
            if "NFL" in text or "FOOTBALL" in text:
                found.setdefault(e["series_ticker"], e.get("title", ""))
        cursor = data.get("cursor")
        if not cursor:
            break
    for s, title in sorted(found.items()):
        print(f"{s:30s} e.g. {title}")
    print(f"\n{len(found)} candidate series. Pass the ones you want to --series.")


async def poll_kalshi(series, interval, orderbooks):
    markets_out = HourlyWriter("kalshi_markets")
    books_out = HourlyWriter("kalshi_orderbooks") if orderbooks else None
    while True:
        started = time.time()
        tickers = []
        for s in series:
            cursor = None
            while True:
                params = {"series_ticker": s, "status": "open", "limit": 1000}
                if cursor:
                    params["cursor"] = cursor
                try:
                    data = await asyncio.to_thread(kalshi_get, "/markets", params)
                except Exception as ex:
                    print(f"[kalshi] {s}: {ex}")
                    break
                for m in data.get("markets", []):
                    markets_out.write({"received_at": now_iso(), "series": s, "market": m})
                    tickers.append(m["ticker"])
                cursor = data.get("cursor")
                if not cursor:
                    break
        if books_out:
            for t in tickers:
                try:
                    ob = await asyncio.to_thread(kalshi_get, f"/markets/{t}/orderbook")
                    books_out.write({"received_at": now_iso(), "ticker": t, "orderbook": ob})
                except Exception as ex:
                    print(f"[kalshi] orderbook {t}: {ex}")
                await asyncio.sleep(0.1)  # stay well under public rate limits
        await asyncio.sleep(max(0, interval - (time.time() - started)))


async def stream_bluesky():
    out = HourlyWriter("bluesky")
    while True:
        try:
            async with websockets.connect(JETSTREAM, max_size=2**22) as ws:
                print("[bluesky] connected")
                async for msg in ws:
                    # Keep the raw message untouched; Silver parses and filters.
                    out.write({"received_at": now_iso(), "raw": msg})
        except Exception as ex:
            print(f"[bluesky] disconnected ({ex}); reconnecting in 5s")
            await asyncio.sleep(5)


async def log_stats():
    path = f"{OUT}/stats.csv"
    new = not os.path.exists(path)
    os.makedirs(OUT, exist_ok=True)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["minute_utc", "source", "messages", "bytes", "msgs_per_sec"])
        while True:
            await asyncio.sleep(60)
            minute = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
            for src, (n, b) in list(stats.items()):
                w.writerow([minute, src, n, b, round(n / 60, 2)])
                tn, tb = totals[src]
                print(f"{minute} {src:18s} {n/60:8.1f} msg/s  "
                      f"{b/1e6:7.2f} MB/min  total {tb/1e9:.3f} GB")
            f.flush()
            stats.clear()


async def main(args):
    tasks = [log_stats(), stream_bluesky()]
    if args.series:
        tasks.append(poll_kalshi(args.series, args.interval, args.orderbooks))
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--discover", action="store_true", help="list NFL series tickers")
    p.add_argument("--series", nargs="*", default=[], help="Kalshi series tickers")
    p.add_argument("--interval", type=int, default=15, help="seconds between Kalshi polls")
    p.add_argument("--orderbooks", action="store_true", help="also poll order books")
    a = p.parse_args()
    if a.discover:
        discover()
    else:
        try:
            asyncio.run(main(a))
        except KeyboardInterrupt:
            print("\nStopped. Totals:")
            for src, (n, b) in totals.items():
                print(f"  {src}: {n:,} messages, {b/1e9:.3f} GB")
