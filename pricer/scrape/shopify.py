"""Read a store's public product list, politely.

Shopify serves every collection as JSON at /collections/<handle>/products.json, 250 products a page and at most
100 pages, so a collection can show 25,000 products. One store is asked for one page at a time, about one a second.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Iterator

from pricer.stores import Store
from pricer.util import norm_name

PAGE_SIZE = 250
MAX_PAGES = 100            # the shop system refuses page 101
MIN_INTERVAL = 1.0         # seconds between two requests to one store
RETRY_WAITS = (5, 20, 60)  # seconds; a longer Retry-After from the store wins
MAX_RETRY_AFTER = 180
MAX_INTERVAL = 8.0         # a store that says "too many requests" is asked half as often each time, down to this
MAX_STORE_SECONDS = 1800   # one slow store must not hold up the others' prices
USER_AGENT = "Pricer (personal card price tool)"


class StoreError(Exception):
    """The store could not be read. The message is meant for the person."""


class CollectionGone(StoreError):
    """This one collection does not exist; the store itself answers."""


class Stopped(Exception):
    """The run was cancelled."""


class Client:
    def __init__(self, store: Store, stop: threading.Event | None = None, interval: float = MIN_INTERVAL):
        self.store = store
        self.stop = stop or threading.Event()
        self.interval = interval
        self._last = 0.0
        self._started = time.monotonic()
        self.requests = 0

    def _wait(self, seconds: float) -> None:
        if self.stop.wait(max(0.0, seconds)):
            raise Stopped()

    def get(self, path: str) -> dict:
        url = f"{self.store.url}{path}"
        for attempt in range(len(RETRY_WAITS) + 1):
            if time.monotonic() - self._started > MAX_STORE_SECONDS:
                raise StoreError(f"stopped after {MAX_STORE_SECONDS // 60} minutes")
            self._wait(self.interval - (time.monotonic() - self._last))
            self._last = time.monotonic()
            self.requests += 1
            try:
                return self._fetch(url)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise CollectionGone(f"{path.split('?')[0]} is no longer there") from e
                if e.code not in (408, 425, 429, 430, 500, 502, 503, 504, 520, 522, 524):
                    raise StoreError(f"the store refused the request (HTTP {e.code})") from e
                if e.code in (429, 430):
                    self.interval = min(self.interval * 2, MAX_INTERVAL)
                problem, after = f"HTTP {e.code}", _retry_after(e.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as e:
                problem, after = str(getattr(e, "reason", e)) or type(e).__name__, 0
            if attempt == len(RETRY_WAITS):
                raise StoreError(f"no usable answer after {attempt + 1} tries ({problem})")
            self._wait(max(RETRY_WAITS[attempt], after))
        raise AssertionError("unreachable")

    def _fetch(self, url: str) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                                   "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("unexpected answer")
        return data

    def pages(self, handle: str, max_pages: int = MAX_PAGES) -> Iterator[tuple[int, list[dict]]]:
        """(page number, products) until the collection ends or the page limit is reached."""
        for page in range(1, min(max_pages, MAX_PAGES) + 1):
            products = self.get(f"/collections/{handle}/products.json?limit={PAGE_SIZE}&page={page}").get("products") or []
            if not products:
                return
            yield page, products

    def collection_size(self, handle: str) -> int | None:
        try:
            n = (self.get(f"/collections/{handle}.json").get("collection") or {}).get("products_count")
        except CollectionGone:         # the built-in "all" collection has no page of its own
            return None
        return n if isinstance(n, int) else None

    def set_collections(self, set_names: set[str]) -> list[str]:
        """Handles of the store's one-per-set collections, recognised by the set's name in the title."""
        out = []
        for page in range(1, 21):
            batch = self.get(f"/collections.json?limit={PAGE_SIZE}&page={page}").get("collections") or []
            if not batch:
                break
            out += [c["handle"] for c in batch if c.get("products_count") and _is_set(c.get("title") or "", set_names)]
        return out


def _is_set(title: str, set_names: set[str]) -> bool:
    t = re.sub(r"^(?:mtg|magic(?:: the gathering)?)?\s*singles\s*-\s*|\s+singles$", "", title.strip(), flags=re.I)
    n = norm_name(t)
    if n.startswith("commander ") and n not in set_names:
        n = n[len("commander "):] + " commander"
    return n in set_names


def _retry_after(value: str | None) -> float:
    try:
        return min(float(value or 0), MAX_RETRY_AFTER)
    except ValueError:
        return 0.0
