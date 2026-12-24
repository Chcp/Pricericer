"""US market prices for Flesh and Blood: TCGplayer's market price, from TCGCSV's daily copy (tcgcsv.com).

TCGCSV invites programs to read it and asks them to name themselves, pause between requests and read a day's prices
once (https://tcgcsv.com/docs). These are USD reference prices to compare with, not a shop's offers: the site is marked
is_market_anchor, so it never counts as the cheapest place to buy.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from pricer import db
from pricer.importers.common import ImportWriter, Price, RawListing
from pricer.scrape.parse import foreign
from pricer.scrape.shopify import Client, CollectionGone, StoreError
from pricer.scrape.update import Result, retire

FAB = 62                   # TCGplayer's number for Flesh and Blood
INTERVAL = 0.3             # seconds between requests; they ask for 0.1 or more, and faster readers are shut out for 10 minutes
MAX_SECONDS = 1200
META = "tcgcsv_read"       # the build of the last full read


@dataclass(frozen=True)
class Source:
    site_id: str = "tcgplayer"
    name: str = "TCGplayer"
    url: str = "https://tcgcsv.com"


SOURCE = Source()


@dataclass
class ReferenceResult(Result):
    store: Source = SOURCE
    game: str = "fab"
    unpriced: int = 0      # too few sales for a market price
    fresh: bool = False    # today's prices were already here
    problems: list[str] = field(default_factory=list)

    def line(self) -> str:
        head = f"{'TCGplayer (US market)':<24} FAB "
        if self.fresh:
            return f"{head} already up to date"
        if not self.listings:
            return f"{head} NOT READ: {'; '.join(self.problems) or 'no prices found'}"
        counts = f"{self.new:,} new, {self.changed:,} changed, {self.retired:,} gone"
        text = f"{head} {self.listings:>7,} market prices in USD  ({counts})"
        return text + (f"  PARTIAL: {'; '.join(self.problems)}" if self.problems else "")


def read_group(client: Client, group: dict) -> tuple[list[RawListing], int]:
    """(cards of one set with a market price, number of cards without one)."""
    path = f"/tcgplayer/{FAB}/{group['groupId']}"
    products = {p["productId"]: p for p in client.get(f"{path}/products").get("results") or []}
    out, unpriced = [], 0
    for row in client.get(f"{path}/prices").get("results") or []:
        product = products.get(row["productId"])
        number = product and next((e["value"] for e in product.get("extendedData") or [] if e["name"] == "Number"), None)
        if not number or foreign(product["name"]):               # sealed products have no card number
            continue
        if not row.get("marketPrice"):
            unpriced += 1
            continue
        kind = row.get("subTypeName") or "Normal"                # "1st Edition Rainbow Foil"
        out.append(RawListing(
            site_key=f"tcgcsv:{row['productId']}|{kind}", raw_title=product["name"], raw_set=group.get("name"),
            raw_set_code=group.get("abbreviation") or None, raw_collector_number=number, raw_finish=kind,
            site_product_id=str(row["productId"]), url=product.get("url"),
            prices=[Price("sell", float(row["marketPrice"]), None)]))
    return out, unpriced


def update_reference(con: sqlite3.Connection, stop: threading.Event | None = None, client_factory: Callable = Client,
                     log: Callable[[str], None] = print) -> ReferenceResult:
    """Read every Flesh and Blood set, unless this day's prices are here already."""
    res = ReferenceResult()
    client = client_factory(SOURCE, stop, interval=INTERVAL, max_seconds=MAX_SECONDS)
    writer, ids, build = None, set(), ""
    try:
        build = client.text("/last-updated.txt").strip()
        if build and build == db.get_meta(con, META):
            res.fresh = True
            log(res.line())
            return res
        groups = client.get(f"/tcgplayer/{FAB}/groups").get("results") or []
        writer = ImportWriter(con, SOURCE.site_id, "fab", SOURCE.url, currency="USD", kind="reference")
        failed = 0
        for group in groups:
            try:
                listings, unpriced = read_group(client, group)
            except CollectionGone:                               # a set without products has no files
                continue
            except StoreError as e:
                res.complete = False
                res.problems.append(f"{group.get('name')}: {e}")
                failed += 1
                if failed == 2:                                  # not one bad file: they want us to stop
                    break
                continue
            failed = 0
            res.unpriced += unpriced
            for item in listings:
                writer.write(item)
                ids.add(item.site_product_id)
            con.commit()                                         # short transactions: the app can search meanwhile
    except StoreError as e:
        res.complete = False
        res.problems.append(str(e))
    except BaseException:
        con.rollback()
        raise
    if writer:
        res.products = len(ids)
        res.retired = retire(con, writer, ids, res)
        c = writer.finish("ok" if res.complete else "partial")
        res.listings, res.new, res.changed = c["rows_seen"], c["rows_new"], c["rows_changed"]
        if res.complete and res.listings:
            db.set_meta(con, META, build)
            con.commit()
    log(res.line())
    return res
