"""Gameology buylist CSV (Storepass, scraped 19 Dec 2026).

Columns: Set, Set code, Card, Variant, Collector #, Finish, Rarity, Cash (AUD), Store credit (AUD),
         On hot list, Gameology sell price (AUD), Gameology stock, Set release date
"""

from __future__ import annotations

import sqlite3

from pricer.importers.common import ImportWriter, Price, RawListing, multiverse_id, read_export, unique_keys
from pricer.util import parse_int, parse_money

SITE_ID = "gameology"
GAME = "mtg"


def parse_rows(rows: list[dict]) -> list[RawListing]:
    keys = unique_keys([
        f"{r['Set code']}|{r['Card']}|{r.get('Variant', '')}|{r.get('Collector #', '')}|{r['Finish']}" for r in rows
    ])
    out = []
    for key, r in zip(keys, rows):
        prices = [
            # Storepass shows one price with no quantity cap: qty None = no stated limit
            Price("buy_cash", parse_money(r.get("Cash (AUD)")), None),
            Price("buy_credit", parse_money(r.get("Store credit (AUD)")), None),
        ]
        sell = parse_money(r.get("Gameology sell price (AUD)"))
        if sell is not None:
            prices.append(Price("sell", sell, parse_int(r.get("Gameology stock"))))
        out.append(RawListing(
            site_key=key,
            raw_title=r["Card"],
            raw_set=r.get("Set"),
            raw_set_code=r.get("Set code"),
            raw_variant=r.get("Variant") or None,
            raw_collector_number=r.get("Collector #") or None,
            raw_finish=r.get("Finish"),
            raw_rarity=r.get("Rarity"),
            multiverse_id=multiverse_id(r),
            raw={"hot_list": r.get("On hot list") or None, "set_release_date": r.get("Set release date")},
            prices=[p for p in prices if p.price is not None],
        ))
    return out


def run(con: sqlite3.Connection, path: str) -> dict:
    items = parse_rows(read_export(path))  # parsed first, so a bad file changes nothing
    writer = ImportWriter(con, SITE_ID, GAME, source=str(path))
    for item in items:
        writer.write(item)
    return writer.finish()
