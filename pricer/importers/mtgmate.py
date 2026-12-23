"""MTG Mate buylist CSV (as scraped 19 Dec 2026).

Columns: Set, Set code, Card, Finish, Rarity, Cash (AUD), Store credit (AUD),
         MTG Mate qty (how many they will buy; older exports: # they'll buy at this price), Set release date
A large export may be split: mtgmate_buylist_part2.csv and so on load with mtgmate_buylist.csv.
MTG Mate puts the variant, and often the collector number, inside the card name:
"Glen Elendra Archmage (Borderless 115)", "Alpha Kavu (PLS-77)".
"""

from __future__ import annotations

import sqlite3

from pricer.importers.common import ImportWriter, Price, RawListing, column, multiverse_id, read_export, unique_keys
from pricer.util import parse_int, parse_money

SITE_ID = "mtgmate"
GAME = "mtg"
QTY_COLUMNS = ("MTG Mate qty", "# they'll buy at this price")


def parse_rows(rows: list[dict]) -> list[RawListing]:
    keys = unique_keys([f"{r['Set code']}|{r['Card']}|{r['Finish']}" for r in rows])
    qty_col = column(rows, QTY_COLUMNS, "buy quantity")
    out = []
    for key, r in zip(keys, rows):
        qty = parse_int(r.get(qty_col))
        out.append(RawListing(
            site_key=key,
            raw_title=r["Card"],
            raw_set=r.get("Set"),
            raw_set_code=r.get("Set code"),
            raw_finish=r.get("Finish"),
            raw_rarity=r.get("Rarity"),
            multiverse_id=multiverse_id(r),
            raw={"set_release_date": r.get("Set release date")},
            prices=[
                Price("buy_cash", parse_money(r.get("Cash (AUD)")), qty),
                Price("buy_credit", parse_money(r.get("Store credit (AUD)")), qty),
            ],
        ))
    return out


def run(con: sqlite3.Connection, path: str) -> dict:
    items = parse_rows(read_export(path))  # parsed first, so a bad file changes nothing
    writer = ImportWriter(con, SITE_ID, GAME, source=str(path))
    for item in items:
        writer.write(item)
    return writer.finish()
