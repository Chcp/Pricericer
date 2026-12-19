"""MTG Mate buylist CSV (as scraped 19 Dec 2026).

Columns: Set, Set code, Card, Finish, Rarity, Cash (AUD), Store credit (AUD),
         # they'll buy at this price, Set release date
MTG Mate puts the variant, and often the collector number, inside the card name:
"Glen Elendra Archmage (Borderless 115)", "Alpha Kavu (PLS-77)".
"""

from __future__ import annotations

import sqlite3

from pricer.importers.common import ImportWriter, Price, RawListing, read_csv, unique_keys
from pricer.util import parse_int, parse_money

SITE_ID = "mtgmate"
GAME = "mtg"


def parse_rows(rows: list[dict]) -> list[RawListing]:
    keys = unique_keys([f"{r['Set code']}|{r['Card']}|{r['Finish']}" for r in rows])
    out = []
    for key, r in zip(keys, rows):
        qty = parse_int(r.get("# they'll buy at this price"))
        out.append(RawListing(
            site_key=key,
            raw_title=r["Card"],
            raw_set=r.get("Set"),
            raw_set_code=r.get("Set code"),
            raw_finish=r.get("Finish"),
            raw_rarity=r.get("Rarity"),
            raw={"set_release_date": r.get("Set release date")},
            prices=[
                Price("buy_cash", parse_money(r.get("Cash (AUD)")), qty),
                Price("buy_credit", parse_money(r.get("Store credit (AUD)")), qty),
            ],
        ))
    return out


def run(con: sqlite3.Connection, path: str) -> dict:
    writer = ImportWriter(con, SITE_ID, GAME, source=str(path))
    for item in parse_rows(read_csv(path)):
        writer.write(item)
    return writer.finish()
