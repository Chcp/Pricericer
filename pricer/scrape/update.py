"""Collect sale prices from the stores in pricer/stores.py into the database.

Stores are read side by side on worker threads; only the calling thread writes to the database.
"""

from __future__ import annotations

import datetime as dt
import queue
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Callable, Iterable

from pricer.importers.common import ImportWriter
from pricer.scrape.parse import parse
from pricer.scrape.shopify import MAX_PAGES, PAGE_SIZE, Client, CollectionGone, QueryRefused, Stopped, StoreError
from pricer.stores import STORES, Store

WORKERS = 6
STALE_DAYS = 21          # after a partial read, an offer not seen for this long is treated as sold
GAMES = ("mtg", "fab")


@dataclass
class Result:
    """What one store and game gave in this run."""
    store: Store
    game: str
    products: int = 0                 # distinct products read
    listed: int | None = None         # products the store says it has, when more than could be read
    listings: int = 0                 # in-stock card + finish rows
    new: int = 0
    changed: int = 0
    retired: int = 0
    complete: bool = True
    problems: list[str] = field(default_factory=list)

    def line(self) -> str:
        head = f"{self.store.name:<24} {self.game.upper():<4}"
        if not self.products and self.problems:
            return f"{head} NOT READ: {'; '.join(self.problems)}"
        text = f"{head} {self.listings:>7,} in stock  ({self.new:,} new, {self.changed:,} changed, {self.retired:,} gone)"
        if self.listed and self.listed > self.products:
            text += f"  PARTIAL: {self.products:,} of {self.listed:,} products can be read"
        if self.problems:
            text += f"  {'; '.join(self.problems)}"
        return text


def _read_store(client: Client, games: Iterable[str], max_pages: int, set_names: set[str], emit: Callable) -> None:
    store = client.store
    down = ""                      # once the store stops answering, nothing more is asked of it in this run
    for game in games:
        handles = list(store.mtg if game == "mtg" else store.fab)
        if not handles:
            continue
        seen: set[int] = set()
        complete, problems, listed = True, [], None

        def take(products):
            fresh = [p for p in products if p.get("id") not in seen]
            seen.update(p["id"] for p in fresh)
            emit("page", store, game, ([p["id"] for p in fresh], [x for p in fresh for x in parse(store, game, p)]))
        waiting = list(handles)
        expanded = False
        if down:
            complete = False
            problems.append(down)
        types = store.mtg_types if game == "mtg" else store.fab_types
        if types and not down:
            try:
                for kind in types:
                    for _page, products in client.in_stock(kind, max_pages if max_pages < MAX_PAGES else None):
                        take(products)
                waiting = []
                complete = max_pages >= MAX_PAGES
            except QueryRefused as e:
                problems.append(f"{e}, so its collections were read instead")
            except StoreError as e:
                complete, down = False, str(e)
                problems.append(str(e))
        while waiting and not down:
            handle = waiting.pop(0)
            try:
                page = 0
                for page, products in client.pages(handle, max_pages):
                    take(products)
                if page >= min(max_pages, MAX_PAGES):                       # there may be more behind the limit
                    size = client.collection_size(handle)
                    if size is None or size > page * PAGE_SIZE:
                        complete = False
                        listed = max(listed or 0, size or 0) or None
                        if store.by_set and game == "mtg" and not expanded and max_pages >= MAX_PAGES:
                            expanded = True
                            waiting += [h for h in client.set_collections(set_names) if h not in handles]
            except CollectionGone as e:
                complete = False
                problems.append(f"{handle}: {e}")
            except StoreError as e:
                complete = False
                down = str(e)
                problems.append(f"{handle}: {e}")
        if listed and len(seen) >= listed and not problems:
            complete = True                                                  # the other collections filled the gap
        emit("end", store, game, (len(seen), listed, complete, problems))


def update_stores(con: sqlite3.Connection, store_ids: Iterable[str] | None = None, games: Iterable[str] = GAMES,
                  max_pages: int = MAX_PAGES, workers: int = WORKERS, stop: threading.Event | None = None,
                  client_factory: Callable = Client, log: Callable[[str], None] = print) -> list[Result]:
    """Read the stores, write their prices, mark what has sold. Returns one Result per store and game."""
    wanted = set(store_ids or [])
    unknown = wanted - {s.site_id for s in STORES}
    if unknown:
        raise ValueError(f"unknown store {', '.join(sorted(unknown))}. `pricer stores` lists them")
    stores = [s for s in STORES if not wanted or s.site_id in wanted]
    games = [g for g in GAMES if g in set(games)]
    stop = stop or threading.Event()
    set_names = {r[0] for r in con.execute("SELECT name_norm FROM card_set WHERE game = 'mtg'")}
    todo: queue.Queue = queue.Queue()
    for s in stores:
        todo.put(s)
    done: queue.Queue = queue.Queue(maxsize=50)       # bounded: reading waits if writing falls behind

    def emit(kind, store, game, payload):
        while True:
            try:
                done.put((kind, store, game, payload), timeout=1)
                return
            except queue.Full:
                if stop.is_set():
                    raise Stopped() from None

    def work():
        try:
            while not stop.is_set():
                store = todo.get_nowait()
                try:
                    _read_store(client_factory(store, stop), games, max_pages, set_names, emit)
                except Stopped:
                    raise
                except Exception as e:  # one store must never end the others' run
                    emit("failed", store, None, f"{type(e).__name__}: {e}")
        except (queue.Empty, Stopped):
            pass
        finally:
            done.put(("worker-done", None, None, None))

    n_workers = max(1, min(workers, len(stores)))
    for _ in range(n_workers):
        threading.Thread(target=work, daemon=True).start()

    writers: dict[tuple, tuple[ImportWriter, Result, set[str]]] = {}
    results: list[Result] = []
    running = n_workers
    try:
        while running:
            kind, store, game, payload = done.get()
            if kind == "worker-done":
                running -= 1
                continue
            if kind == "failed":
                # what was read stays; nothing is marked as sold
                open_ = [k for k in writers if k[0] == store.site_id]
                for key in open_:
                    writer, res, _ids = writers.pop(key)
                    res.complete = False
                    res.problems.append(payload)
                    writer.finish("error")
                    results.append(res)
                if not open_:
                    results.append(Result(store, games[0], complete=False, problems=[payload]))
                log(results[-1].line())
                continue
            key = (store.site_id, game)
            if key not in writers:
                writers[key] = (ImportWriter(con, store.site_id, game, store.url, kind="scrape"), Result(store, game), set())
            writer, res, ids = writers[key]
            if kind == "page":
                page_ids, listings = payload
                ids.update(str(i) for i in page_ids)
                for item in listings:
                    writer.write(item)
                con.commit()                          # short transactions: the app can search meanwhile
            else:
                res.products, res.listed, res.complete, res.problems = payload
                res.retired = _retire(con, writer, ids, res)
                c = writer.finish("ok" if res.complete else "partial")
                res.listings, res.new, res.changed = c["rows_seen"], c["rows_new"], c["rows_changed"]
                results.append(res)
                del writers[key]
                log(res.line())
    except BaseException:
        stop.set()
        con.rollback()
        raise
    for writer, _res, _ids in writers.values():       # stopped half way: keep what was read
        writer.finish("stopped")
    return results


def _retire(con: sqlite3.Connection, writer: ImportWriter, product_ids: set[str], res: Result) -> int:
    """Mark offers the store no longer has as out of stock (qty 0), so the search stops showing them.

    A full read retires everything it did not see. A partial read retires only products it did read (a finish or
    condition that has sold) and offers not seen for STALE_DAYS.
    """
    if not product_ids:
        return 0
    rows = con.execute(
        """SELECT o.listing_id, o.condition, o.language, o.price, o.currency, o.last_seen, l.site_product_id, l.site_key
           FROM listing l JOIN observation o ON o.listing_id = l.listing_id AND o.side = 'sell'
           WHERE l.site_id = ? AND l.game = ? AND o.last_seen < ? AND (o.qty IS NULL OR o.qty != 0)
             AND NOT EXISTS (SELECT 1 FROM observation n WHERE n.listing_id = o.listing_id AND n.side = 'sell'
                             AND n.condition = o.condition AND n.language = o.language AND n.obs_id > o.obs_id)""",
        (writer.site_id, writer.game, writer.ts),
    ).fetchall()
    live = writer.counts["rows_seen"]
    if res.complete and len(rows) > 200 and len(rows) > 4 * live:
        res.complete = False           # most of the shop vanished at once: more likely the store changed its pages
        res.problems.append(f"only {live:,} cards found where there were {len(rows):,}, so none were marked as sold")
    cutoff = (dt.datetime.fromisoformat(writer.ts) - dt.timedelta(days=STALE_DAYS)).isoformat()
    gone = [r for r in rows if res.complete or r["last_seen"] < cutoff
            or (r["site_key"].startswith("shopify:") and r["site_product_id"] in product_ids)]
    con.executemany(
        """INSERT INTO observation (listing_id, side, condition, language, price, currency, qty, first_seen, last_seen,
               run_id) VALUES (?, 'sell', ?, ?, ?, ?, 0, ?, ?, ?)""",
        [(r["listing_id"], r["condition"], r["language"], r["price"], r["currency"], writer.ts, writer.ts, writer.run_id)
         for r in gone],
    )
    return len(gone)
