"""Shared HTTP GET with a global rate limit and exponential backoff.

Named http_client (not http) so it never shadows Python's stdlib `http` package.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import logging
import threading
import time
from typing import Any

import requests

log = logging.getLogger(__name__)


class RateLimitedSession:
    """A requests.Session that spaces calls to at most `max_per_second` across threads."""

    def __init__(self, max_per_second: float = 8.0, timeout: float = 30.0) -> None:
        self.session = requests.Session()
        self.min_gap = 1.0 / max_per_second
        self.timeout = timeout
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def _wait_for_slot(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_slot - now
            self._next_slot = max(now, self._next_slot) + self.min_gap
        if wait > 0:
            time.sleep(wait)

    def get_json(self, url: str, params: dict[str, Any] | None = None, max_attempts: int = 6) -> dict:
        """GET a JSON body, retrying 429s, 5xx and network errors with exponential backoff.

        Raises the final error if every attempt fails; 4xx other than 429 raise immediately.
        """
        for attempt in range(max_attempts):
            self._wait_for_slot()
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as error:
                log.warning("network error on %s (attempt %d): %s", url, attempt + 1, error)
                time.sleep(2 ** attempt)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                log.warning("HTTP %d on %s (attempt %d)", response.status_code, url, attempt + 1)
                time.sleep(2 ** attempt)
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError(f"gave up on {url} after {max_attempts} attempts")

    def get_bytes(self, url: str, max_attempts: int = 4) -> bytes | None:
        """GET raw bytes (file downloads). Returns None on 404 so callers can log and skip."""
        for attempt in range(max_attempts):
            try:
                response = self.session.get(url, timeout=self.timeout * 4)
            except requests.RequestException as error:
                log.warning("network error on %s (attempt %d): %s", url, attempt + 1, error)
                time.sleep(2 ** attempt)
                continue
            if response.status_code == 404:
                return None
            if response.status_code == 429 or response.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            response.raise_for_status()
            return response.content
        raise RuntimeError(f"gave up on {url} after {max_attempts} attempts")
