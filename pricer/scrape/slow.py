"""Stores that ask automatic readers for long pauses between pages, read a set at a time.

MTG Mate asks for a minute between requests and MagicCards.com.au for ten seconds, so a full read takes hours. Each
run reads the sets it has never read, then the ones read longest ago, until its time is up. What was read is kept,
so the next run carries on where this one stopped.
"""

from __future__ import annotations

import datetime as dt
import json
import queue
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, Iterable
from urllib.parse import quote, unquote

from pricer import db
from pricer.importers.common import ImportWriter, Price, RawListing
from pricer.scrape.shopify import Client, CollectionGone, Stopped, StoreError
from pricer.util import norm_name, parse_money

FRESH_DAYS = 3             # a set read this recently is not read again
GONE_DAYS = 60             # how long a set the store does not have is left alone
NEW_SET_DAYS = 400         # sets this young are asked for even if no earlier export mentions them
PREFIX = "web:"            # listing keys: web:<set>|<the store's own id>


@dataclass(frozen=True)
class SlowStore:
    site_id: str
    name: str
    host: str
    interval: float        # seconds between requests, from the store's robots.txt
    sets: Callable         # (client, con) -> [set key], newest first
    read: Callable         # (client, set key) -> [RawListing] in stock

    @property
    def url(self) -> str:
        return f"https://{self.host}"


# ---- MTG Mate: one JSON file per set, with stock counts ---------------------------------------------------------


def mate_sets(_client: Client, con: sqlite3.Connection) -> list[str]:
    """Sets the buylist export names, plus recent ones. Without an export, every paper set in the catalogue."""
    known = {r[0].lower() for r in con.execute(
        "SELECT DISTINCT raw_set_code FROM listing WHERE site_id = 'mtgmate' AND raw_set_code IS NOT NULL")}
    since = (dt.date.today() - dt.timedelta(days=NEW_SET_DAYS)).isoformat() if known else ""
    released = {r[0]: r[1] or "" for r in con.execute(
        "SELECT set_code, released_at FROM card_set s WHERE game = 'mtg' "
        "AND EXISTS (SELECT 1 FROM printing p WHERE p.game = 'mtg' AND p.set_code = s.set_code)")}
    today = dt.date.today().isoformat()
    codes = known | {c for c, day in released.items() if since <= day <= today}
    return sorted((c for c in codes if re.fullmatch(r"[a-z0-9_]+", c)), key=lambda c: (released.get(c, ""), c), reverse=True)


def mate_read(client: Client, code: str) -> list[RawListing]:
    cards = client.get(f"/magic_sets/{code}/data").get("uuid_data")
    if not isinstance(cards, dict):
        raise StoreError("the set page has changed")
    return [x for x in (_mate_card(client.store, code, c) for c in cards.values()) if x]


def _mate_card(store: SlowStore, code: str, c: dict) -> RawListing | None:
    stock, cents = c.get("quantity") or 0, c.get("price") or 0
    if stock <= 0 or cents <= 0:
        return None
    path = c.get("link_path") or ""                              # /cards/Akki_Ronin/NEO/319:foil
    number = unquote(path.rsplit("/", 1)[-1]).split(":")[0] if path.count("/") >= 4 else None
    return RawListing(
        site_key=f"{PREFIX}{code}|{c['uuid']}", raw_title=c["name"], raw_set=c.get("set_name"),
        raw_set_code=(c.get("set_code") or code).upper(), raw_collector_number=number or None,
        raw_finish=c.get("finish"), raw_rarity=c.get("rarity"), site_product_id=c["uuid"],
        url=store.url + quote(path, safe="/:,'%") if path else None,
        prices=[Price("sell", cents / 100, stock)])              # one grade only: minor wear at most


# ---- MagicCards.com.au: a table of cards, 30 a page --------------------------------------------------------------

_MCA_QUERY = ("/single-cards?title=&field_condition_tid=All&commerce_stock_value%5Bmin%5D=1"
              "&commerce_stock_value%5Bmax%5D=99999&field_foil_value={foil}&field_set_tid%5B%5D={set}&page={page}")
_MCA_CONDITIONS = {"NM/M": "NM", "NM": "NM", "M": "NM", "SP": "LP", "MP": "MP", "HP": "HP"}
_MCA_MAX_PAGES = 200


class _CardTable(HTMLParser):
    """Rows of the card table, the set list, and whether there is a next page."""

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.sets: list[tuple[str, str]] = []
        self.more = False
        self._row: dict | None = None
        self._cell: str | None = None
        self._option: str | None = None
        self._in_sets = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "tr":
            self._row = {}
        elif tag == "td" and self._row is not None:
            m = re.search(r"views-field-(title-1|field-set|field-rarity|field-condition|commerce-price|commerce-stock)\b", cls)
            self._cell = m.group(1) if m else None
        elif tag == "a" and self._cell == "title-1" and a.get("href"):
            self._row["href"] = a["href"].split("?")[0]
        elif tag == "input" and a.get("name") == "product_id" and self._row is not None:
            self._row["id"] = a.get("value")
        elif tag == "li" and "pager-next" in cls:
            self.more = True
        elif tag == "select":
            self._in_sets = a.get("name") == "field_set_tid[]"
        elif tag == "option" and self._in_sets:
            self._option = a.get("value") or ""
            self.sets.append((self._option, ""))

    def handle_endtag(self, tag):
        if tag == "td":
            self._cell = None
        elif tag == "tr":
            if self._row and self._row.get("title-1"):
                self.rows.append(self._row)
            self._row = None
        elif tag == "select":
            self._in_sets = False
        elif tag == "option":
            self._option = None

    def handle_data(self, data):
        if self._cell and self._row is not None:
            self._row[self._cell] = " ".join(f"{self._row.get(self._cell, '')} {data}".split())
        elif self._option is not None:
            value, name = self.sets[-1]
            self.sets[-1] = (value, (name + data).strip())


def _table(page: str) -> _CardTable:
    t = _CardTable()
    t.feed(page)
    return t


def mca_sets(client: Client, _con: sqlite3.Connection) -> list[str]:
    sets = _table(client.text("/single-cards")).sets
    if not sets:
        raise StoreError("the card list has changed")
    keep = [value for value, name in sets if value.isdigit() and name and not re.search(r"accessories|test items", name, re.I)]
    return sorted(keep, key=int, reverse=True)                   # the store numbers its sets in the order it added them


def mca_read(client: Client, set_id: str) -> list[RawListing]:
    out: dict[str, RawListing] = {}
    for foil in (0, 1):                                          # a foil's title does not always say so
        for page in range(_MCA_MAX_PAGES):
            table = _table(client.text(_MCA_QUERY.format(foil=foil, set=set_id, page=page)))
            for row in table.rows:
                item = _mca_card(client.store, set_id, row, bool(foil))
                if item:
                    out[item.site_key] = item
            if not table.more:
                break
    return list(out.values())


def _mca_card(store: SlowStore, set_id: str, row: dict, foil: bool) -> RawListing | None:
    price, stock = parse_money(row.get("commerce-price")), row.get("commerce-stock") or ""
    if not price or price <= 0 or not stock.isdigit() or int(stock) <= 0:
        return None
    title, variant = row["title-1"], []
    while m := re.match(r"\(([^()]*)\)\s*(.+)$", title):         # "(Borderless Foil) Amonkhet Raceway"
        variant.append(re.sub(r"\s*\bfoil\b(?!\s*etched)", "", m.group(1), flags=re.I).strip())   # the finish says it
        title = m.group(2)
    words = row["title-1"][: len(row["title-1"]) - len(title)].lower()
    finish = "etched" if "etched" in words else "foil" if foil or re.search(r"\bfoil\b", words) else "nonfoil"
    own = row.get("id") or row.get("href") or norm_name(row["title-1"])
    return RawListing(
        site_key=f"{PREFIX}{set_id}|{own}", raw_title=title, raw_set=row.get("field-set"),
        raw_variant=", ".join(v for v in variant if v) or None, raw_finish=finish, raw_rarity=row.get("field-rarity"),
        site_product_id=row.get("id"), url=store.url + row["href"] if (row.get("href") or "").startswith("/") else None,
        prices=[Price("sell", price, int(stock), condition=_MCA_CONDITIONS.get(row.get("field-condition") or "", "ANY"))])


SLOW_STORES = (
    SlowStore("mtgmate", "MTG Mate", "www.mtgmate.com.au", 60, mate_sets, mate_read),
    SlowStore("magiccards", "MagicCards.com.au", "magiccards.com.au", 10, mca_sets, mca_read),
)


# ---- reading them -----------------------------------------------------------------------------------------------


@dataclass
class SlowResult:
    store: SlowStore
    listings: int = 0
    new: int = 0
    changed: int = 0
    retired: int = 0
    read: int = 0
    waiting: int = 0
    problems: list[str] = field(default_factory=list)

    def line(self) -> str:
        text = (f"{self.store.name:<24} MTG  {self.listings:>7,} in stock  ({self.new:,} new, {self.changed:,} changed, "
                f"{self.retired:,} gone)  {self.read:,} sets read")
        if self.waiting:
            text += f", {self.waiting:,} left for the next update"
        return text + (f"  {'; '.join(self.problems)}" if self.problems else "")


def _due(keys: Iterable[str], when: dict[str, str], now: dt.datetime) -> list[str]:
    """Sets to read now: never read first (in the order given), then the ones read longest ago."""
    fresh = (now - dt.timedelta(days=FRESH_DAYS)).isoformat()
    keys = [k for k in dict.fromkeys(keys) if when.get(k, "") < fresh]
    return sorted(keys, key=lambda k: when.get(k, ""))


def update_slow_stores(con: sqlite3.Connection, minutes: float, stores: Iterable[SlowStore] = SLOW_STORES,
                       stop: threading.Event | None = None, client_factory: Callable = Client,
                       log: Callable[[str], None] = print) -> list[SlowResult]:
    """Read the slow stores side by side for at most so many minutes."""
    stores = list(stores)
    stop = stop or threading.Event()
    deadline = time.monotonic() + minutes * 60
    done: queue.Queue = queue.Queue(maxsize=20)
    now = dt.datetime.now(dt.timezone.utc)
    when = {s.site_id: json.loads(db.get_meta(con, _meta(s)) or "{}") for s in stores}
    todo: dict[str, list[str]] = {}
    results = {s.site_id: SlowResult(s) for s in stores}
    clients = {s.site_id: client_factory(s, stop, interval=s.interval, max_seconds=minutes * 60) for s in stores}
    for s in list(stores):
        try:
            todo[s.site_id] = _due(s.sets(clients[s.site_id], con), when[s.site_id], now)
        except StoreError as e:
            results[s.site_id].problems.append(f"NOT READ: {e}")
            stores.remove(s)

    def emit(*item) -> None:
        while True:
            try:
                return done.put(item, timeout=1)
            except queue.Full:
                if stop.is_set():
                    raise Stopped() from None

    def work(store: SlowStore) -> None:
        try:
            for key in todo[store.site_id]:
                if time.monotonic() + store.interval > deadline:
                    break
                try:
                    emit(store, key, store.read(clients[store.site_id], key), None)
                except CollectionGone:
                    emit(store, key, None, None)
                except StoreError as e:
                    if time.monotonic() < deadline:              # out of time is not a problem worth reporting
                        emit(store, None, None, str(e))
                    break
        except Stopped:
            pass
        except Exception as e:                                   # one store must never end the other's run
            if not stop.is_set():
                emit(store, None, None, f"{type(e).__name__}: {e}")
        finally:
            done.put((store, None, None, None))

    for s in stores:
        threading.Thread(target=work, args=(s,), daemon=True).start()
    writers: dict[str, ImportWriter] = {}
    running = len(stores)
    try:
        while running:
            store, key, listings, problem = done.get()
            res = results[store.site_id]
            if problem:
                res.problems.append(problem)
            elif key is None:
                running -= 1
            else:
                if listings is None:                             # no such set: ask again in two months
                    when[store.site_id][key] = (now + dt.timedelta(days=GONE_DAYS - FRESH_DAYS)).isoformat()
                else:
                    writer = writers.get(store.site_id) or writers.setdefault(
                        store.site_id, ImportWriter(con, store.site_id, "mtg", store.url, kind="scrape"))
                    for item in listings:
                        writer.write(item)
                    res.retired += _retire_set(con, writer, key, {x.site_key for x in listings}, res)
                    when[store.site_id][key] = dt.datetime.now(dt.timezone.utc).isoformat()
                    res.read += 1
                db.set_meta(con, _meta(store), json.dumps(when[store.site_id]))
                con.commit()                                     # short transactions: the app can search meanwhile
    except BaseException:
        stop.set()
        con.rollback()
        raise
    for site_id, res in results.items():
        after = _due(todo.get(site_id, []), when[site_id], now)
        res.waiting = len(after)
        if site_id in writers:
            c = writers[site_id].finish("partial" if after or res.problems else "ok")
            res.listings, res.new, res.changed = c["rows_seen"], c["rows_new"], c["rows_changed"]
        log(res.line())
    return list(results.values())


def _meta(store: SlowStore) -> str:
    return f"sets_read_{store.site_id}"


def _retire_set(con: sqlite3.Connection, writer: ImportWriter, key: str, seen: set[str], res: SlowResult) -> int:
    """Cards of a set that was just read but no longer has them in stock."""
    start = f"{PREFIX}{key}|"
    rows = con.execute(
        """SELECT o.listing_id, o.condition, o.language, o.price, o.currency, l.site_key
           FROM listing l JOIN observation o ON o.listing_id = l.listing_id AND o.side = 'sell'
           WHERE l.site_id = ? AND l.game = 'mtg' AND l.site_key >= ? AND l.site_key < ? AND o.last_seen < ?
             AND (o.qty IS NULL OR o.qty != 0)
             AND NOT EXISTS (SELECT 1 FROM observation n WHERE n.listing_id = o.listing_id AND n.side = 'sell'
                             AND n.condition = o.condition AND n.language = o.language AND n.obs_id > o.obs_id)""",
        (writer.site_id, start, start + "\uffff", writer.ts)).fetchall()
    if len(rows) > 20 and not seen:                              # a whole set at once: more likely an empty answer
        res.problems.append(f"set {key} came back empty, so its {len(rows):,} cards were not marked as sold")
        return 0
    con.executemany(
        """INSERT INTO observation (listing_id, side, condition, language, price, currency, qty, first_seen, last_seen,
               run_id) VALUES (?, 'sell', ?, ?, ?, ?, 0, ?, ?, ?)""",
        [(r["listing_id"], r["condition"], r["language"], r["price"], r["currency"], writer.ts, writer.ts, writer.run_id)
         for r in rows])
    return len(rows)
