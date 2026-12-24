"""Read a store's public product list, politely.

Shopify serves every collection as JSON at /collections/<handle>/products.json, 250 products a page and at most
100 pages, so a collection can show 25,000 products, sold-out ones included. For bigger stores Client.in_stock asks the
shop's public Storefront API instead, which lists only what is in stock and can be read past 25,000. It leaves out
tags, so it suits stores whose titles and SKUs say everything. One store is asked for one page at a time, about one a
second.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Iterator

from pricer import __version__
from pricer.stores import Store
from pricer.util import norm_name

PAGE_SIZE = 250
MAX_PAGES = 100            # the shop system refuses page 101
MIN_INTERVAL = 1.0         # seconds between two requests to one store
RETRY_WAITS = (5, 20, 60)  # seconds; a longer Retry-After from the store wins
MAX_RETRY_AFTER = 180
MAX_INTERVAL = 8.0         # a store that says "too many requests" is asked half as often each time, down to this
MAX_STORE_SECONDS = 1800   # one slow store must not hold up the others' prices
API = "/api/2026-10/graphql.json"   # an expired version is answered by the oldest one still served
# Without the country a store may answer for its default market, where some cards in stock here count as unavailable.
QUERY = """query @inContext(country:AU){products(first:%d,sortKey:ID,query:%s%s){pageInfo{hasNextPage endCursor}
nodes{id title handle vendor productType createdAt variants(first:30){nodes{title sku availableForSale price{amount}}}}}}"""
USER_AGENT = f"Pricer/{__version__} (personal card price tool)"


class StoreError(Exception):
    """The store could not be read. The message is meant for the person."""


class CollectionGone(StoreError):
    """This one collection does not exist; the store itself answers."""


class QueryRefused(StoreError):
    """The store does not answer this kind of question."""


class Stopped(Exception):
    """The run was cancelled."""


class Client:
    def __init__(self, store: Store, stop: threading.Event | None = None, interval: float = MIN_INTERVAL,
                 max_seconds: float = MAX_STORE_SECONDS):
        self.store = store
        self.stop = stop or threading.Event()
        self.interval = interval
        self.max_seconds = max_seconds
        self._last = 0.0
        self._started = time.monotonic()
        self.requests = 0

    def _wait(self, seconds: float) -> None:
        if self.stop.wait(max(0.0, seconds)):
            raise Stopped()

    def get(self, path: str) -> dict:
        return self._ask(path, self._fetch)

    def text(self, path: str) -> str:
        """A page that is not JSON."""
        return self._ask(path, lambda url: self._read(url).decode("utf-8", "replace"))

    def query(self, graphql: str) -> dict:
        def fetch(url):
            answer = self._fetch(url, json.dumps({"query": graphql}).encode())
            errors = "; ".join(str(e.get("message")) for e in answer.get("errors") or [])
            if re.search(r"throttled|internal error|timeout", errors, re.I):
                raise ValueError(errors[:100])                   # worth another try
            if errors or not answer.get("data"):
                raise QueryRefused(f"the store refused the question ({errors[:100] or 'empty answer'})")
            return answer["data"]
        return self._ask(API, fetch)

    def _ask(self, path: str, fetch: Callable):
        url = f"{self.store.url}{path}"
        for attempt in range(len(RETRY_WAITS) + 1):
            if time.monotonic() - self._started > self.max_seconds:
                raise StoreError(f"stopped after {self.max_seconds / 60:.0f} minutes")
            self._wait(self.interval - (time.monotonic() - self._last))
            self._last = time.monotonic()
            self.requests += 1
            try:
                return fetch(url)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise CollectionGone(f"{path.split('?')[0]} is no longer there") from e
                if e.code not in (408, 425, 429, 430, 500, 502, 503, 504, 520, 522, 524):
                    raise StoreError(f"the store refused the request (HTTP {e.code})") from e
                if e.code in (429, 430):
                    self.interval = max(self.interval, min(self.interval * 2, MAX_INTERVAL))
                problem, after = f"HTTP {e.code}", _retry_after(e.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as e:
                problem, after = str(getattr(e, "reason", e)) or type(e).__name__, 0
            if attempt == len(RETRY_WAITS):
                raise StoreError(f"no usable answer after {attempt + 1} tries ({problem})")
            self._wait(max(RETRY_WAITS[attempt], after))
        raise AssertionError("unreachable")

    def _read(self, url: str, body: bytes | None = None) -> bytes:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html", "Accept-Encoding": "gzip"}
        if body:
            headers["Content-Type"] = "application/json"
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=60) as resp:
            answer = resp.read()
            return gzip.decompress(answer) if resp.headers.get("Content-Encoding") == "gzip" else answer

    def _fetch(self, url: str, body: bytes | None = None) -> dict:
        data = json.loads(self._read(url, body))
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

    def in_stock(self, product_type: str, max_pages: int | None = None) -> Iterator[tuple[int, list[dict]]]:
        """(page number, products) of one product type, in stock only, in the form products.json gives them.

        One question can be paged through 25,000 products. After that a new one starts at the last product's creation
        time, so the two overlap by at least one product.
        """
        since, cursor, page, asked = "", "", 0, 0
        while max_pages is None or page < max_pages:
            wanted = f'available_for_sale:true AND product_type:"{product_type}"' + (f' AND created_at:>="{since}"' if since else "")
            found = self.query(QUERY % (PAGE_SIZE, json.dumps(wanted), f",after:{json.dumps(cursor)}" if cursor else ""))["products"]
            page, asked = page + 1, asked + 1
            if found["nodes"]:
                yield page, [_as_product(n) for n in found["nodes"]]
            if not found["pageInfo"]["hasNextPage"]:
                return
            cursor = found["pageInfo"]["endCursor"]
            if asked == MAX_PAGES:
                last = found["nodes"][-1]["createdAt"]
                if last == since:
                    raise StoreError(f"more than {MAX_PAGES * PAGE_SIZE:,} products were added at one moment")
                since, cursor, asked = last, "", 0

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


def _as_product(n: dict) -> dict:
    return {"id": int(n["id"].rsplit("/", 1)[1]), "title": n["title"], "handle": n["handle"], "vendor": n["vendor"],
            "product_type": n["productType"], "tags": [],
            "variants": [{"title": v["title"], "sku": v["sku"], "available": v["availableForSale"],
                          "price": v["price"]["amount"]} for v in n["variants"]["nodes"]]}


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
