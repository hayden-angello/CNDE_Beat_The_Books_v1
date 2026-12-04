"""Bluesky's raw firehose, kept as it arrives: every repository event on the network, in its original CBOR.

Jetstream (stream/bluesky.py) is a slimmed JSON view of the same network: it drops the signed commit and
the Merkle-tree blocks. The relay's firehose (com.atproto.sync.subscribeRepos) carries all of it, several
times the bytes. This service lands it untouched, for volume: nothing downstream parses it. Snowflake and
stream.profile read only its manifests, which count the events and bytes received.

Its own Cloud Run service (mvm-firehose), separate from mvm-capture, so it can neither slow nor crash the
streams the analysis uses. Run: python -m stream.firehose [--sink gs://BUCKET/landing]
Parts land as  bluesky_firehose/dt=YYYY-MM-DD/hr=HH/<name>.frames.gz : each message is a 4-byte big-endian
length, then the message (two CBOR values: a header and a body). On restart it resumes from the sequence
number of the last message it landed (the relay replays about a day).
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import signal

from stream.sink import PartWriter, open_sink

SOURCE = "bluesky_firehose"
RELAY = "wss://bsky.network/xrpc/com.atproto.sync.subscribeRepos"
CURSOR_KEY = "_state/firehose_cursor"
MAX_FRAME = 16 * 2 ** 20  # a commit can carry many blocks; the default 1 MB limit would drop the connection
SHUTDOWN_WAIT_SECONDS = 3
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
        self.pending: list[tuple[dict, bytes | None]] = []

    async def read(self) -> None:
        """Read the relay until a stop, reconnecting (with a growing wait) and resuming from the saved cursor."""
        if self.connect is None:
            import websockets

            def connect(url):
                return websockets.connect(url, max_size=MAX_FRAME, ping_interval=20, open_timeout=30)

            self.connect = connect
        wait = 1
        while not self.stop.is_set():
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
                        if self.stop.is_set():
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

    async def flush(self, everything: bool = False) -> None:
        """Close the part when due (or now), upload every closed part, then save the cursor of the last one."""
        if everything or self.writer.due():
            part = self.writer.close_part()
            if part:
                self.pending.append((part, self.last_frame))
        still = []
        for part, last in self.pending:
            try:
                manifest = await asyncio.to_thread(self.writer.upload, part)
            except Exception as error:
                log.warning("upload of %s failed, will retry: %s", part["key"], error)
                still.append((part, last))
                continue
            log.info("landed %s: %d events, %.1f MB raw, %.1f MB gz", manifest["key"], manifest["events"],
                     manifest["raw_bytes"] / 1e6, manifest["gz_bytes"] / 1e6)
            seq = sequence_of(last) if last else None
            if seq is not None:
                await asyncio.to_thread(self.sink.put_text, CURSOR_KEY, str(seq))
        self.pending = still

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
