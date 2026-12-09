"""Run the live capture: Bluesky, Kalshi quotes and Kalshi's trade tape into parts, parts into the sink, a
health page on $PORT.

Run: python -m stream.service --sink gs://BUCKET/landing          (Cloud Run; see cloud/deploy.sh capture)
     python -m stream.service --sink capture --series KXNFLGAME   (a laptop, into ./capture)

Settings can also come from the environment: STREAM_SINK, KALSHI_SERIES (space separated),
BLUESKY_COLLECTIONS ("all" or a comma-separated list), PART_SECONDS, KALSHI_INTERVAL,
KALSHI_TRADES_INTERVAL, PORT.

On SIGTERM (a redeploy, a scale-down) the open parts are closed and uploaded before exit, and the
stream position is saved, so stopping the service loses nothing that had been received. Cloud Run
kills the container 10 seconds after SIGTERM, so the readers get SHUTDOWN_WAIT_SECONDS to finish and
are then cancelled: the final upload must not wait on a slow WebSocket close or a Kalshi backoff.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import asyncio
import json
import logging
import os
import signal
import time

from stream import bluesky, kalshi, kalshi_trades
from stream.sink import PartWriter, open_sink

log = logging.getLogger("stream")
SHUTDOWN_WAIT_SECONDS = 3.0  # of Cloud Run's 10 s after SIGTERM; the final upload needs the rest
# stream -> where the position to resume from is saved, once a part of that stream has landed
POSITION_KEYS = {"bluesky": bluesky.CURSOR_KEY, "kalshi_trades": kalshi_trades.POSITION_KEY}

# Kalshi's per-game NFL series. The model prices the first three (game winners, rushing and receiving yards);
# the rest are spreads, totals, team totals, touchdown scorers, passing yards, receptions, passing touchdowns,
# and half and quarter lines. Season-long markets (awards, playoffs, the draft) are not polled.
DEFAULT_SERIES = ["KXNFLGAME", "KXNFLRSHYDS", "KXNFLRECYDS", "KXNFLSPREAD", "KXNFLTOTAL", "KXNFLTEAMTOTAL",
                  "KXNFLTD", "KXNFLFIRSTTD", "KXNFLPASSYDS", "KXNFLREC", "KXNFLPASSTDS", "KXNFL1HSPREAD",
                  "KXNFL1HTOTAL", "KXNFL2HSPREAD", "KXNFL2HTOTAL", "KXNFL1HTEAMTOTAL", "KXNFL1QSPREAD",
                  "KXNFL2QSPREAD", "KXNFL3QSPREAD", "KXNFL4QSPREAD", "KXNFL1QTOTAL", "KXNFL2QTOTAL", "KXNFL3QTOTAL",
                  "KXNFL4QTOTAL", "KXNFL1H", "KXNFL2H", "KXNFL1Q", "KXNFL2Q", "KXNFL3Q", "KXNFL4Q",
                  "KXNFLTEAMFIRSTTD", "KXNFLTOTALPRECISE"]


class Capture:
    def __init__(self, sink_uri: str, series: list[str], collections: list[str], part_seconds: float,
                 interval: float, bluesky_on: bool = True, trades_on: bool = True,
                 trades_interval: float = kalshi_trades.POLL_SECONDS, connect=None, fetch=kalshi.get, hosts=None):
        self.sink = open_sink(sink_uri)
        self.series, self.collections, self.interval = series, collections, interval
        self.bluesky_on, self.connect, self.fetch, self.hosts = bluesky_on, connect, fetch, hosts
        self.trades_on, self.trades_interval = trades_on, trades_interval
        self.stop = asyncio.Event()
        self.started = time.time()
        self.writers = {name: PartWriter(name, self.sink, part_seconds) for name in self.sources()}
        self.pending: list[tuple[PartWriter, dict]] = []  # closed parts not uploaded yet, oldest first
        self.landed_through: dict[str, int] = {}  # stream -> the newest event of its last landed part
        self.saved_through: dict[str, int] = {}  # stream -> the position this instance last saved
        self.last_minute = {name: 0 for name in self.writers}

    def sources(self) -> list[str]:
        names = ["bluesky", "bluesky_nfl"] if self.bluesky_on else []
        names += ["kalshi_quotes", "kalshi_market_details"] if self.series else []
        return names + (["kalshi_trades"] if self.trades_on else [])

    # ---------- uploading ----------
    async def flush(self, everything: bool = False) -> None:
        """Close parts that are due (or all of them) and upload every closed part, each stream's parts in the
        order they were written, then save the positions to resume from. A failed upload is kept and retried on
        the next pass; nothing is dropped."""
        for writer in self.writers.values():
            if everything or writer.due():
                part = writer.close_part()
                if part:
                    self.pending.append((writer, part))
        for writer in self.writers.values():
            await self.upload_waiting_parts(writer)
        await self.save_positions()

    async def last_flush(self) -> None:
        """The flush at shutdown: close every part and try every closed part once, even behind one that fails.
        There is no next flush to keep the order for, and quotes and market details cannot be read again, so a
        part behind a failed one is landed. The position still stops before the failed part."""
        for writer in self.writers.values():
            part = writer.close_part()
            if part:
                self.pending.append((writer, part))
        for writer in self.writers.values():
            await self.upload_waiting_parts(writer, past_failures=True)
        await self.save_positions()

    async def upload_waiting_parts(self, writer: PartWriter, past_failures: bool = False) -> None:
        """Upload one stream's closed parts, oldest first. A part leaves the line only when it has landed; one
        that fails ends this stream's attempt and stays first in line for the next flush, so the stream's parts
        land in order and its position never moves past a part that has not landed. With `past_failures` (the
        last flush only) the parts behind a failed one are tried too, and the position is left where it was."""
        failed = False
        for part in [part for owner, part in self.pending if owner is writer]:
            try:
                manifest = await asyncio.to_thread(writer.upload, part)
            except Exception as error:
                log.warning("upload of %s failed, will retry: %s", part["key"], error)
                if not past_failures:
                    return
                failed = True
                continue
            self.pending.remove((writer, part))
            log.info("landed %s: %d events, %.1f MB raw, %.1f MB gz", manifest["key"], manifest["events"],
                     manifest["raw_bytes"] / 1e6, manifest["gz_bytes"] / 1e6)
            if manifest["last_event_us"] and not failed:
                self.landed_through[writer.source] = manifest["last_event_us"]

    async def save_positions(self) -> None:
        """Save each resumable stream's position: the newest event of its last landed part. A save that fails
        is logged and tried again on the next flush with the newest position by then; it never raises."""
        for source, position_key in POSITION_KEYS.items():
            landed = self.landed_through.get(source)
            if landed is None or landed == self.saved_through.get(source):
                continue
            try:
                await asyncio.to_thread(self.sink.put_text, position_key, str(landed))
            except Exception as error:  # a restart before the next save repeats the part, and loses nothing
                log.warning("saving %s failed, will retry: %s", position_key, error)
            else:
                self.saved_through[source] = landed

    async def flusher(self) -> None:
        while not self.stop.is_set():
            await self.flush()
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    # ---------- reporting ----------
    def status(self) -> dict:
        sources = {}
        for name, writer in self.writers.items():
            sources[name] = {"events_landed": writer.totals["events"], "events_in_open_part": writer.events,
                             "raw_bytes_landed": writer.totals["raw_bytes"], "gz_bytes_landed": writer.totals["gz_bytes"],
                             "parts_landed": writer.totals["parts"]}
        return {"service": "market-vs-model capture", "sink": str(self.sink),
                "uptime_seconds": round(time.time() - self.started), "parts_waiting_to_upload": len(self.pending),
                "sources": sources}

    async def report(self) -> None:
        """One log line a minute per stream: events per second over the last minute."""
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
            for name, writer in self.writers.items():
                seen = writer.totals["events"] + writer.events
                log.info("%-22s %8.1f events/s last minute, %12d since start", name,
                         (seen - self.last_minute[name]) / 60, seen)
                self.last_minute[name] = seen

    async def health(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Answer any HTTP request with the service's status as JSON (Cloud Run needs a listening port)."""
        try:
            await asyncio.wait_for(reader.readline(), timeout=5)
            body = json.dumps(self.status()).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    # ---------- running ----------
    async def run(self, port: int | None = None) -> None:
        jobs = [self.flusher(), self.report()]
        if self.bluesky_on:
            jobs.append(bluesky.consume(self.writers["bluesky"], self.writers["bluesky_nfl"], self.sink,
                                        self.collections, self.stop, connect=self.connect, hosts=self.hosts))
        if self.series:
            jobs.append(kalshi.poll(self.writers["kalshi_quotes"], self.writers["kalshi_market_details"],
                                    self.series, self.interval, self.stop, fetch=self.fetch))
            jobs.append(kalshi.follow_settlements(self.writers["kalshi_market_details"], self.series, self.stop,
                                                  fetch=self.fetch))
        if self.trades_on:
            jobs.append(kalshi_trades.follow(self.writers["kalshi_trades"], self.sink, self.stop,
                                             self.trades_interval, fetch=self.fetch))
        tasks = [asyncio.ensure_future(job) for job in jobs]
        stopped = asyncio.ensure_future(self.stop.wait())
        server = await asyncio.start_server(self.health, "0.0.0.0", port) if port else None
        log.info("capturing %s into %s", ", ".join(self.writers), self.sink)
        try:
            # Until a stop is asked for (SIGTERM), or a task ends on its own, which means it failed.
            await asyncio.wait([stopped, *tasks], return_when=asyncio.FIRST_COMPLETED)
            self.stop.set()
            await self.wind_down(tasks)
        finally:
            stopped.cancel()
            if server:
                server.close()
            await self.last_flush()
            log.info("stopped; final state %s", json.dumps(self.status()["sources"]))
        failures = [task.exception() for task in tasks if task.done() and not task.cancelled() and task.exception()]
        if failures:  # end with the task's error, as before, so Cloud Run restarts the service
            raise failures[0]

    async def wind_down(self, tasks: list[asyncio.Future]) -> None:
        """Give the tasks SHUTDOWN_WAIT_SECONDS to finish after a stop, then cancel the ones still running."""
        _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_WAIT_SECONDS)
        if pending:
            log.warning("%d task(s) still running %.0f s after the stop; cancelling them", len(pending),
                        SHUTDOWN_WAIT_SECONDS)
            for task in pending:
                task.cancel()
            await asyncio.wait(pending, timeout=1)


def collections_from(text: str) -> list[str]:
    """'all' (or nothing) means every collection; otherwise a comma-separated list."""
    return [] if text.strip().lower() in ("", "all") else [c.strip() for c in text.split(",") if c.strip()]


def main() -> None:
    env = os.environ
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sink", default=env.get("STREAM_SINK", "capture"), help="gs://bucket/prefix or a folder")
    parser.add_argument("--series", nargs="*", default=env.get("KALSHI_SERIES", " ".join(DEFAULT_SERIES)).split())
    parser.add_argument("--collections", default=env.get("BLUESKY_COLLECTIONS", "all"),
                        help='"all" for every Bluesky collection, or a comma-separated list')
    parser.add_argument("--no-bluesky", action="store_true")
    parser.add_argument("--no-trades", action="store_true", help="skip Kalshi's trade tape")
    parser.add_argument("--part-seconds", type=float, default=float(env.get("PART_SECONDS", 300)))
    parser.add_argument("--interval", type=float, default=float(env.get("KALSHI_INTERVAL", 15)))
    parser.add_argument("--trades-interval", type=float,
                        default=float(env.get("KALSHI_TRADES_INTERVAL", kalshi_trades.POLL_SECONDS)))
    parser.add_argument("--port", type=int, default=int(env["PORT"]) if env.get("PORT") else None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    async def serve() -> None:
        capture = Capture(args.sink, args.series, collections_from(args.collections), args.part_seconds,
                          args.interval, bluesky_on=not args.no_bluesky, trades_on=not args.no_trades,
                          trades_interval=args.trades_interval)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, capture.stop.set)
        await capture.run(args.port)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
