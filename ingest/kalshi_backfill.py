"""Backfill settled Kalshi NFL markets and their hourly price candles to landing/kalshi/.

Kalshi splits data into two tiers at a moving cutoff (see GET /historical/cutoff):
markets settled before it are served from /historical/*, newer ones from the
normal endpoints. We pull both and tag each record with its tier.

Usage:
  python -m ingest.kalshi_backfill markets                 # metadata for all series
  python -m ingest.kalshi_backfill candles --workers 8     # price history per market
Both steps are resumable: candles skips markets whose file already exists.
"""
import argparse
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ingest import LANDING
from ingest.http_client import RateLimitedSession

log = logging.getLogger("kalshi")

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ["KXNFLGAME", "KXNFLRSHYDS", "KXNFLRECYDS"]
TIERS = ["historical", "live"]
CANDLE_MINUTES = 60
LOOKBACK = timedelta(days=8)  # hourly bars this far before close; covers the pre-kickoff week
MARKETS_DIR = LANDING / "kalshi" / "markets"
CANDLES_DIR = LANDING / "kalshi" / "candles"


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_markets(session: RateLimitedSession, series: str, tier: str) -> list[dict]:
    """Page through every settled market in one series and tier."""
    path = "/historical/markets" if tier == "historical" else "/markets"
    markets, cursor = [], None
    while True:
        params = {"series_ticker": series, "limit": 1000}
        if tier == "live":
            params["status"] = "settled"
        if cursor:
            params["cursor"] = cursor
        page = session.get_json(KALSHI + path, params)
        markets.extend(page.get("markets", []))
        cursor = page.get("cursor")
        if not cursor:
            return markets


def backfill_markets(session: RateLimitedSession) -> None:
    """Write one JSONL file per series and tier, each line {ingest_ts, tier, series, market}."""
    MARKETS_DIR.mkdir(parents=True, exist_ok=True)
    ingest_ts = datetime.now(timezone.utc).isoformat()
    for series in SERIES:
        for tier in TIERS:
            markets = fetch_markets(session, series, tier)
            out = MARKETS_DIR / f"{series}_{tier}.jsonl"
            with out.open("w", encoding="utf-8") as f:
                for market in markets:
                    f.write(json.dumps({"ingest_ts": ingest_ts, "tier": tier,
                                        "series": series, "market": market}) + "\n")
            log.info("%-12s %-10s %6d markets -> %s", series, tier, len(markets), out.name)


def market_volume(market: dict) -> float:
    """Total contracts traded; the field name differs between tiers."""
    return float(market.get("volume_fp") or market.get("volume") or 0)


def load_markets() -> list[dict]:
    records = []
    for path in sorted(MARKETS_DIR.glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            records.extend(json.loads(line) for line in f)
    return records


def fetch_candles(session: RateLimitedSession, record: dict) -> tuple[str, int]:
    """Fetch hourly candles for one market from (close - LOOKBACK) to close and write them raw."""
    market, tier, series = record["market"], record["tier"], record["series"]
    ticker = market["ticker"]
    start, close = candle_window(market)
    params = {"start_ts": int(start.timestamp()), "end_ts": int(close.timestamp()),
              "period_interval": CANDLE_MINUTES}
    if tier == "historical":
        url = f"{KALSHI}/historical/markets/{ticker}/candlesticks"
    else:
        url = f"{KALSHI}/series/{series}/markets/{ticker}/candlesticks"
    body = session.get_json(url, params)
    body.update({"ticker": ticker, "ingest_ts": datetime.now(timezone.utc).isoformat(),
                 "tier": tier, "series": series, "request": params})
    write_candles(series, ticker, body)
    return ticker, len(body.get("candlesticks", []))


def candle_window(market: dict) -> tuple[datetime, datetime]:
    close = parse_ts(market["close_time"])
    return max(parse_ts(market["open_time"]), close - LOOKBACK), close


def write_candles(series: str, ticker: str, body: dict) -> None:
    out = CANDLES_DIR / series / f"{ticker}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(body), encoding="utf-8")
    tmp.replace(out)  # atomic: a crash never leaves a half-written file that resume would skip


def fetch_candles_batch(session: RateLimitedSession, records: list[dict]) -> int:
    """Live tier only: one GET /markets/candlesticks call for up to BATCH_SIZE markets of one event.

    Kalshi caps a batch response at about 10,000 candles, so BATCH_SIZE x LOOKBACK hours stays under it.
    """
    windows = [candle_window(r["market"]) for r in records]
    start = min(w[0] for w in windows)
    end = max(w[1] for w in windows)
    params = {"market_tickers": ",".join(r["market"]["ticker"] for r in records),
              "start_ts": int(start.timestamp()), "end_ts": int(end.timestamp()),
              "period_interval": CANDLE_MINUTES}
    body = session.get_json(f"{KALSHI}/markets/candlesticks", params)
    ingest_ts = datetime.now(timezone.utc).isoformat()
    by_ticker = {m["market_ticker"]: m.get("candlesticks", []) for m in body.get("markets", [])}
    for record in records:
        ticker = record["market"]["ticker"]
        write_candles(record["series"], ticker, {
            "ticker": ticker, "candlesticks": by_ticker.get(ticker, []), "ingest_ts": ingest_ts,
            "tier": "live", "series": record["series"], "request": "batch"})
    return len(records)


BATCH_SIZE = 25


def backfill_candles(session: RateLimitedSession, workers: int, tier: str,
                     tickers: set[str] | None = None) -> int:
    """Fetch candles for every traded market in one tier not already on disk, game markets first.

    Live tier uses the batch endpoint grouped by event; historical tier has no batch
    endpoint, so it goes one market per call.
    """
    records = [r for r in load_markets() if r["tier"] == tier]
    traded = [r for r in records if market_volume(r["market"]) > 0]
    if tickers is not None:
        traded = [r for r in traded if r["market"]["ticker"] in tickers]
    log.info("%s tier: %d markets, %d skipped with zero volume or outside the ticker list",
             tier, len(records), len(records) - len(traded))
    todo = [r for r in traded
            if not (CANDLES_DIR / r["series"] / f"{r['market']['ticker']}.json").exists()]
    todo.sort(key=lambda r: (SERIES.index(r["series"]), r["market"]["event_ticker"]))
    log.info("%d already on disk, %d to fetch", len(traded) - len(todo), len(todo))
    if tier == "live":
        jobs = []
        for event in dict.fromkeys(r["market"]["event_ticker"] for r in todo):
            group = [r for r in todo if r["market"]["event_ticker"] == event]
            jobs.extend(group[i:i + BATCH_SIZE] for i in range(0, len(group), BATCH_SIZE))
        task, label = fetch_candles_batch, (lambda job: job[0]["market"]["event_ticker"])
    else:
        jobs, task, label = todo, fetch_candles, (lambda job: job["market"]["ticker"])
    log.info("%d requests to make", len(jobs))
    done = failed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(task, session, job): label(job) for job in jobs}
        for future in as_completed(futures):
            try:
                future.result()
                done += 1
            except Exception as error:  # log and keep going; a rerun retries failures
                failed += 1
                log.warning("failed %s: %s", futures[future], error)
            if (done + failed) % 200 == 0:
                log.info("progress %d/%d requests (%d failed)", done + failed, len(jobs), failed)
    log.info("candles done: %d fetched, %d failed (rerun to retry)", done, failed)
    return failed


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["markets", "candles"])
    parser.add_argument("--tier", choices=TIERS, default="live", help="candles only")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--rate", type=float, default=5.0, help="max requests per second")
    parser.add_argument("--tickers", type=Path, default=None,
                        help="candles only: a text file of tickers to fetch, one per line")
    args = parser.parse_args()
    client = RateLimitedSession(max_per_second=args.rate)
    if args.step == "markets":
        backfill_markets(client)
    else:
        wanted = None
        if args.tickers is not None:
            wanted = {line.strip() for line in Path(args.tickers).read_text(encoding="utf-8").splitlines()
                      if line.strip()}
        # a non-zero exit tells a scheduled run the history is incomplete, so it keeps the last Silver
        raise SystemExit(1 if backfill_candles(client, args.workers, args.tier, wanted) else 0)
