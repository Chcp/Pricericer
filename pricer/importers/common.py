"""Shared listing/observation writer used by every importer."""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from pricer import db
from pricer.util import now_iso

# Best first. ANY = the store sells the card without stating a condition.
CONDITION_ORDER = ("NM", "LP", "MP", "HP", "DMG", "ANY")


@dataclass
class Price:
    side: str               # sell | buy_cash | buy_credit
    price: float | None
    qty: int | None
    condition: str = "NM"
    language: str = "en"


@dataclass
class RawListing:
    site_key: str
    raw_title: str
    raw_set: str | None = None
    raw_set_code: str | None = None
    raw_variant: str | None = None
    raw_collector_number: str | None = None
    raw_finish: str | None = None
    raw_rarity: str | None = None
    site_product_id: str | None = None
    url: str | None = None
    multiverse_id: str | None = None
    raw: dict = field(default_factory=dict)
    prices: list[Price] = field(default_factory=list)


def read_csv(path: str | Path) -> list[dict]:
    # utf-8-sig copes with the BOM Excel and Google Sheets add on Windows
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def export_parts(path: str | Path) -> list[Path]:
    """The file plus any later parts beside it: x.csv -> x.csv, x_part2.csv, x_part3.csv ..."""
    path = Path(path)
    parts = []
    for f in path.parent.glob(f"{path.stem}_part*{path.suffix}"):
        n = f.stem[len(path.stem) + len("_part"):]
        if n.isdigit():
            parts.append((int(n), f))
    return [path, *(f for _, f in sorted(parts))]


def read_export(path: str | Path) -> list[dict]:
    """Rows of an export and its parts. A row repeated from an earlier part is dropped."""
    rows, earlier = [], set()
    for f in export_parts(path):
        part = read_csv(f)
        rows += [r for r in part if _row_id(r) not in earlier]
        earlier.update(map(_row_id, part))
    return rows


def _row_id(r: dict) -> tuple:
    return tuple(str(v) for v in r.values())


def column(rows: list[dict], names: tuple[str, ...], what: str) -> str | None:
    """The first of names the export has. Raises rather than importing blanks if it has none."""
    if not rows:
        return None
    found = next((n for n in names if n in rows[0]), None)
    if not found:
        raise ValueError(f"no {what} column: expected one of {', '.join(names)}; the file has {', '.join(rows[0])}")
    return found


MULTIVERSE_COLUMNS = ("Multiverse ID", "Multiverse Id", "MultiverseID", "multiverse_id", "multiverseid")


def multiverse_id(row: dict) -> str | None:
    """The store's Multiverse ID, if its export has one."""
    v = next((row[c] for c in MULTIVERSE_COLUMNS if row.get(c)), None)
    digits = str(v).strip() if v else ""
    return digits if digits.isdigit() and digits != "0" else None


def unique_keys(keys: list[str]) -> list[str]:
    """Make repeated keys unique in file order: a, a -> a, a#2."""
    seen: dict[str, int] = {}
    out = []
    for k in keys:
        n = seen.get(k, 0) + 1
        seen[k] = n
        out.append(k if n == 1 else f"{k}#{n}")
    return out


class ImportWriter:
    """Upserts listings and writes change-only observations inside one scrape_run."""

    def __init__(self, con: sqlite3.Connection, site_id: str, game: str, source: str, currency: str = "AUD",
                 kind: str = "import"):
        self.con = con
        self.site_id = site_id
        self.game = game
        self.currency = currency
        self.ts = now_iso()
        self.run_id = db.start_run(con, kind, site_id, source)
        self.counts = {"rows_seen": 0, "rows_new": 0, "rows_changed": 0, "rows_unchanged": 0}

    def write(self, item: RawListing) -> int:
        con = self.con
        self.counts["rows_seen"] += 1
        row = con.execute(
            "SELECT listing_id FROM listing WHERE site_id = ? AND game = ? AND site_key = ?",
            (self.site_id, self.game, item.site_key),
        ).fetchone()
        raw_json = json.dumps(item.raw, ensure_ascii=False) if item.raw else None
        if row:
            listing_id = row[0]
            con.execute(
                """UPDATE listing SET raw_title = ?, raw_set = ?, raw_set_code = ?, raw_variant = ?,
                     raw_collector_number = ?, raw_finish = ?, raw_rarity = ?, site_product_id = ?, url = ?,
                     raw_json = ?, raw_multiverse_id = ?, last_seen = ? WHERE listing_id = ?""",
                (item.raw_title, item.raw_set, item.raw_set_code, item.raw_variant, item.raw_collector_number,
                 item.raw_finish, item.raw_rarity, item.site_product_id, item.url, raw_json, item.multiverse_id,
                 self.ts, listing_id),
            )
        else:
            listing_id = con.execute(
                """INSERT INTO listing (site_id, game, site_key, site_product_id, url, raw_title, raw_set,
                     raw_set_code, raw_variant, raw_collector_number, raw_finish, raw_rarity, raw_json,
                     raw_multiverse_id, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (self.site_id, self.game, item.site_key, item.site_product_id, item.url, item.raw_title,
                 item.raw_set, item.raw_set_code, item.raw_variant, item.raw_collector_number, item.raw_finish,
                 item.raw_rarity, raw_json, item.multiverse_id, self.ts, self.ts),
            ).lastrowid
        changed = new = False
        for p in item.prices:
            result = self._observe(listing_id, p)
            changed |= result == "changed"
            new |= result == "new"
        if new and not changed:
            self.counts["rows_new"] += 1
        elif changed:
            self.counts["rows_changed"] += 1
        else:
            self.counts["rows_unchanged"] += 1
        return listing_id

    def _observe(self, listing_id: int, p: Price) -> str:
        last = self.con.execute(
            """SELECT obs_id, price, qty FROM observation
               WHERE listing_id = ? AND side = ? AND condition = ? AND language = ?
               ORDER BY obs_id DESC LIMIT 1""",
            (listing_id, p.side, p.condition, p.language),
        ).fetchone()
        if last and _same(last["price"], p.price) and last["qty"] == p.qty:
            self.con.execute("UPDATE observation SET last_seen = ? WHERE obs_id = ?", (self.ts, last["obs_id"]))
            return "same"
        self.con.execute(
            """INSERT INTO observation (listing_id, side, condition, language, price, currency, qty,
                 first_seen, last_seen, run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (listing_id, p.side, p.condition, p.language, p.price, self.currency, p.qty, self.ts, self.ts, self.run_id),
        )
        return "changed" if last else "new"

    def mark_sold(self, offers: list) -> None:
        """Record sale offers as out of stock (qty 0) at their last price."""
        self.con.executemany(
            """INSERT INTO observation (listing_id, side, condition, language, price, currency, qty, first_seen,
                   last_seen, run_id) VALUES (?, 'sell', ?, ?, ?, ?, 0, ?, ?, ?)""",
            [(o["listing_id"], o["condition"], o["language"], o["price"], o["currency"], self.ts, self.ts, self.run_id)
             for o in offers],
        )

    def finish(self, status: str = "ok") -> dict:
        db.finish_run(self.con, self.run_id, status=status, **self.counts)
        self.con.commit()
        return dict(self.counts, run_id=self.run_id)


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) < 0.005
