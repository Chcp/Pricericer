"""Shared listing/observation writer used by every importer."""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from pricer import db
from pricer.util import now_iso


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
    raw: dict = field(default_factory=dict)
    prices: list[Price] = field(default_factory=list)


def read_csv(path: str | Path) -> list[dict]:
    # utf-8-sig copes with the BOM Excel and Google Sheets add on Windows
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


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

    def __init__(self, con: sqlite3.Connection, site_id: str, game: str, source: str, currency: str = "AUD"):
        self.con = con
        self.site_id = site_id
        self.game = game
        self.currency = currency
        self.ts = now_iso()
        self.run_id = db.start_run(con, "import", site_id, source)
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
                     raw_json = ?, last_seen = ? WHERE listing_id = ?""",
                (item.raw_title, item.raw_set, item.raw_set_code, item.raw_variant, item.raw_collector_number,
                 item.raw_finish, item.raw_rarity, item.site_product_id, item.url, raw_json, self.ts, listing_id),
            )
        else:
            listing_id = con.execute(
                """INSERT INTO listing (site_id, game, site_key, site_product_id, url, raw_title, raw_set,
                     raw_set_code, raw_variant, raw_collector_number, raw_finish, raw_rarity, raw_json,
                     first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (self.site_id, self.game, item.site_key, item.site_product_id, item.url, item.raw_title,
                 item.raw_set, item.raw_set_code, item.raw_variant, item.raw_collector_number, item.raw_finish,
                 item.raw_rarity, raw_json, self.ts, self.ts),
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

    def finish(self, status: str = "ok") -> dict:
        db.finish_run(self.con, self.run_id, status=status, **self.counts)
        self.con.commit()
        return dict(self.counts, run_id=self.run_id)


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) < 0.005
