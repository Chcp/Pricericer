"""Good Games FaB sell prices (Google Sheet "FaB sell prices", 19 Dec 2026), downloaded as CSV.

Columns: Card, Printing, Set code, Finish, Qty, Good Games listing, Good Games set,
         NM (A$), LP (A$), MP (A$), HP (A$), Damaged (A$), Good Games stock[, Value ...]
"Set code" is the FaB card id (e.g. ROS254); "Printing" is Regular / Marvel / Extended Art / 1st Edition.
The Card/Printing/Set code/Finish/Qty columns are also your own selling list, so they are written
to my_inventory as well.
"""

from __future__ import annotations

import sqlite3

from pricer.importers.common import ImportWriter, Price, RawListing, read_csv, unique_keys
from pricer.util import parse_int, parse_money

SITE_ID = "goodgames"
GAME = "fab"
CONDITIONS = [("NM (A$)", "NM"), ("LP (A$)", "LP"), ("MP (A$)", "MP"), ("HP (A$)", "HP"), ("Damaged (A$)", "DMG")]


def _rows(path: str) -> list[dict]:
    return [r for r in read_csv(path) if (r.get("Card") or "").strip() and r.get("Card") != "Total"]


def parse_rows(rows: list[dict]) -> list[RawListing]:
    listed = [r for r in rows if r.get("Good Games listing") and not r["Good Games listing"].startswith("Not listed")]
    keys = unique_keys([f"{r['Set code']}|{r['Good Games listing']}" for r in listed])
    out = []
    for key, r in zip(keys, listed):
        stock = parse_int(r.get("Good Games stock"))
        prices = [Price("sell", parse_money(r.get(col)), stock, condition=cond) for col, cond in CONDITIONS]
        out.append(RawListing(
            site_key=key,
            raw_title=r["Good Games listing"],
            raw_set=r.get("Good Games set"),
            raw_set_code=r.get("Set code"),
            raw_variant=r.get("Printing"),
            raw_collector_number=r.get("Set code"),
            raw_finish=r.get("Finish"),
            raw={"card": r.get("Card")},
            prices=[p for p in prices if p.price is not None],
        ))
    return out


def write_inventory(con: sqlite3.Connection, rows: list[dict], source: str) -> int:
    n = 0
    for r in rows:
        con.execute(
            """INSERT INTO my_inventory (game, raw_title, raw_printing, raw_set_code, raw_finish, condition, qty, source)
               VALUES ('fab', ?, ?, ?, ?, 'NM', ?, ?)
               ON CONFLICT(source, raw_title, raw_printing, raw_set_code, raw_finish, condition)
               DO UPDATE SET qty = excluded.qty""",
            (r["Card"], r.get("Printing"), r.get("Set code"), r.get("Finish"), parse_int(r.get("Qty")) or 1, source),
        )
        n += 1
    return n


def run(con: sqlite3.Connection, path: str) -> dict:
    rows = _rows(path)
    items = parse_rows(rows)  # parsed first, so a bad file changes nothing
    writer = ImportWriter(con, SITE_ID, GAME, source=str(path))
    for item in items:
        writer.write(item)
    inv = write_inventory(con, rows, source="fab-selling-list")
    result = writer.finish()
    result["inventory_rows"] = inv
    return result
