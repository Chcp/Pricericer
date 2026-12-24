"""Figures the screens read from the database."""

from __future__ import annotations

import datetime as dt
import sqlite3

from pricer.util import norm_name


def db_counts(con: sqlite3.Connection) -> dict:
    def one(sql: str) -> int:
        return con.execute(sql).fetchone()[0]

    return {
        "printings": one("SELECT COUNT(*) FROM printing"),
        "listings": one("SELECT COUNT(*) FROM listing"),
        "matched": one("SELECT COUNT(*) FROM listing_match WHERE status = 'matched'"),
        "review": one("SELECT COUNT(*) FROM listing_match WHERE status IN ('review', 'unmatched') AND reviewed = 0"),
    }


def last_store_update(con: sqlite3.Connection) -> str:
    last, n = con.execute("SELECT MAX(finished_at), COUNT(DISTINCT site_id) FROM scrape_run WHERE kind = 'scrape' "
                          "AND rows_seen > 0 AND finished_at > datetime('now', '-60 days')").fetchone()
    if not last:
        return "Not collected yet"
    when = dt.datetime.fromisoformat(last).astimezone()
    return f"Last collected {when:%a %d %b %H:%M} from {n} stores"


def sku_lookup(con: sqlite3.Connection, query: str, game: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
    """Catalogue SKUs whose name contains every word of query (for picking a review decision)."""
    terms = norm_name(query).split()
    if not terms:
        return []
    where = " AND ".join("p.name_norm LIKE ?" for _ in terms)
    params: list = [f"%{t}%" for t in terms]
    if game:
        where += " AND p.game = ?"
        params.append(game)
    params.append(limit)
    return con.execute(
        f"""SELECT k.sku_id, p.game, p.name, p.set_code, p.collector_number, p.variant_tags, k.finish
            FROM printing p JOIN sku k ON k.printing_id = p.printing_id
            WHERE {where} ORDER BY p.name, p.set_code, p.collector_number, k.finish LIMIT ?""",
        params,
    ).fetchall()
