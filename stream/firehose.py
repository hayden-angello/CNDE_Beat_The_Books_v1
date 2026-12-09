"""Bluesky's raw firehose, kept as it arrives: every repository event on the network, in its original CBOR.

Jetstream (stream/bluesky.py) is a slimmed JSON view of the same network: it drops the signed commit and
the Merkle-tree blocks. The relay's firehose (com.atproto.sync.subscribeRepos) carries all of it, several
times the bytes. This service lands it untouched, for volume: nothing downstream parses it. Snowflake and
stream.profile read only its manifests, which count the events and bytes received.

Its own Cloud Run service (mvm-firehose), separate from mvm-capture, so it can neither slow nor crash the
streams the analysis uses. Run: python -m stream.firehose [--sink gs://BUCKET/landing]
Parts land as  bluesky_firehose/dt=YYYY-MM-DD/hr=HH/<name>.frames.gz : each message is a 4-byte big-endian
length, then the message (two CBOR values: a header and a body). On restart it resumes from the sequence
number of the last message it landed (the relay replays about a day). Parts land in order and the cursor is
saved only after its part has landed, so it never passes a part that has not. While MAX_PARTS_WAITING parts are
waiting to upload, the relay is not read; it is read again from the saved cursor once parts land, so the frames
of the parts still waiting are received twice.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import signal
import time

from stream.sink import PartWriter, open_sink

SOURCE = "bluesky_firehose"
RELAY = "wss://bsky.network/xrpc/com.atproto.sync.subscribeRepos"
CURSOR_KEY = "_state/firehose_cursor"
MAX_FRAME = 16 * 2 ** 20  # a commit can carry many blocks; the default 1 MB limit would drop the connection
SHUTDOWN_WAIT_SECONDS = 3
# A part closes at 64 MiB raw, about 43 MB gzipped (0.64 measured), so 8 waiting parts hold about 0.35 GB of
# the instance's 1 GiB, where /tmp lives. Polymarket's 12 would be about 0.5 GB before the open part.
MAX_PARTS_WAITING = 8
PARTS_WAITING_SAID_EVERY_SECONDS = 60
HELD_CHECK_SECONDS = 2
log = logging.getLogger("firehose")


def sequence_of(frame: bytes) -> int | None:
    """The relay's sequence number of one message (in the body, after the header), or None."""
    import cbor2

    try:
        stream = io.BytesIO(frame)
        decoder = cbor2.CBORDecoder(stream)
        decoder.decode()  # header: {"op": 1, "t": "#commit"}
        body = decoder.decode()
        seq = body.get("seq") if isinstance(body, dict) else None
        return int(seq) if seq is not None else None
    except Exception:
        return None


class Firehose:
    def __init__(self, sink_uri: str, part_seconds: float = 300, relay: str = RELAY, connect=None):
        self.sink = open_sink(sink_uri)
        self.writer = PartWriter(SOURCE, self.sink, part_seconds, framing="length")
        self.relay, self.stop = relay, asyncio.Event()
        self.connect = connect
        self.last_frame: bytes | None = None
        self.pending: list[tuple[dict, bytes | None]] = []  # closed parts and their last message, oldest first
        self.landed_through: int | None = None  # sequence number of the last message of the newest landed part
        self.saved_through: int | None = None  # the cursor this instance last saved
        self.held_said_at = float("-inf")  # when the count of waiting parts was last logged

    async def read(self) -> None:
        """Read the relay until a stop, reconnecting (with a growing wait) and resuming from the saved cursor.
        While too many parts are waiting to upload, the connection is closed and not opened again until parts
        land."""
        if self.connect is None:
            import websockets

            def connect(url):
                return websockets.connect(url, max_size=MAX_FRAME, ping_interval=20, open_timeout=30)

            self.connect = connect
        wait = 1
        while not self.stop.is_set():
            await self.wait_while_held()
            if self.stop.is_set():
                break
            cursor = await asyncio.to_thread(self.sink.get_text, CURSOR_KEY)
            url = self.relay + (f"?cursor={cursor.strip()}" if cursor and cursor.strip() else "")
            try:
                async with self.connect(url) as socket:
                    log.info("reading %s", url)
                    wait = 1
                    async for frame in socket:
                        if isinstance(frame, str):  # the relay sends binary only; skip anything else
                            continue
                        self.writer.write(frame)
                        self.last_frame = frame
                        if self.stop.is_set() or self.is_held():
                            break
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning("relay connection ended (%s); reconnecting in %d s", error, wait)
            if not self.stop.is_set():
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass
                wait = min(wait * 2, 60)

    def is_held(self) -> bool:
        """True while MAX_PARTS_WAITING closed parts are waiting to upload. The relay is then not read, so parts
        cannot pile up in /tmp (memory on Cloud Run) while the bucket cannot be reached; the relay replays from
        the cursor once parts land. Logged once every PARTS_WAITING_SAID_EVERY_SECONDS."""
        if len(self.pending) < MAX_PARTS_WAITING:
            return False
        if time.monotonic() - self.held_said_at >= PARTS_WAITING_SAID_EVERY_SECONDS:
            self.held_said_at = time.monotonic()
            log.warning("%d parts are waiting to upload; the relay is not read until parts land", len(self.pending))
        return True

    async def wait_while_held(self) -> None:
        """Return once fewer than MAX_PARTS_WAITING parts are waiting to upload, or on a stop."""
        while self.is_held() and not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=HELD_CHECK_SECONDS)
            except asyncio.TimeoutError:
                pass

    async def flush(self, everything: bool = False) -> None:
        """Close the part when due (or now), upload the closed parts in the order they were written, then save
        the cursor of the last one that landed."""
        if everything or self.writer.due():
            part = self.writer.close_part()
            if part:
                self.pending.append((part, self.last_frame))
        await self.upload_waiting_parts()
        await self.save_cursor()

    async def upload_waiting_parts(self) -> None:
        """Upload the closed parts, oldest first. A part leaves the line only when it has landed; one that fails
        ends this pass and stays first in line for the next flush, so the cursor never moves past a part that has
        not landed."""
        while self.pending:
            part, last = self.pending[0]
            try:
                manifest = await asyncio.to_thread(self.writer.upload, part)
            except Exception as error:
                log.warning("upload of %s failed, will retry: %s", part["key"], error)
                return
            self.pending.pop(0)
            log.info("landed %s: %d events, %.1f MB raw, %.1f MB gz", manifest["key"], manifest["events"],
                     manifest["raw_bytes"] / 1e6, manifest["gz_bytes"] / 1e6)
            seq = sequence_of(last) if last else None
            if seq is not None:
                self.landed_through = seq

    async def save_cursor(self) -> None:
        """Save the sequence number of the last message landed. A save that fails is logged and tried again on
        the next flush with the newest cursor by then; it never raises."""
        if self.landed_through is None or self.landed_through == self.saved_through:
            return
        landed = self.landed_through
        try:
            await asyncio.to_thread(self.sink.put_text, CURSOR_KEY, str(landed))
        except Exception as error:  # a restart before the next save reads the part again, and loses nothing
            log.warning("saving %s failed, will retry: %s", CURSOR_KEY, error)
        else:
            self.saved_through = landed

    async def flusher(self) -> None:
        while not self.stop.is_set():
            await self.flush()
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    async def health(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await asyncio.wait_for(reader.readline(), timeout=5)
            body = json.dumps({"source": SOURCE, "landed": self.writer.totals,
                               "in_open_part": self.writer.events}).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    async def run(self, port: int | None = None) -> None:
        tasks = [asyncio.ensure_future(self.read()), asyncio.ensure_future(self.flusher())]
        stopped = asyncio.ensure_future(self.stop.wait())
        server = await asyncio.start_server(self.health, "0.0.0.0", port) if port else None
        log.info("landing the raw firehose into %s", self.sink)
        try:
            await asyncio.wait([stopped, *tasks], return_when=asyncio.FIRST_COMPLETED)
            self.stop.set()
            # Cloud Run kills the container 10 s after SIGTERM: give the reader a moment, then upload.
            _, still = await asyncio.wait(tasks, timeout=SHUTDOWN_WAIT_SECONDS)
            for task in still:
                task.cancel()
            await asyncio.wait(still, timeout=1) if still else None
        finally:
            stopped.cancel()
            if server:
                server.close()
            await self.flush(everything=True)
            log.info("stopped; landed %s", json.dumps(self.writer.totals))
        failures = [t.exception() for t in tasks if t.done() and not t.cancelled() and t.exception()]
        if failures:
            raise failures[0]


def main() -> None:
    env = os.environ
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sink", default=env.get("STREAM_SINK", "capture"), help="gs://bucket/prefix or a folder")
    parser.add_argument("--relay", default=env.get("FIREHOSE_RELAY", RELAY))
    parser.add_argument("--part-seconds", type=float, default=float(env.get("PART_SECONDS", 300)))
    parser.add_argument("--port", type=int, default=int(env["PORT"]) if env.get("PORT") else None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    async def serve() -> None:
        firehose = Firehose(args.sink, args.part_seconds, args.relay)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, firehose.stop.set)
        await firehose.run(args.port)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
