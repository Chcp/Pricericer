"""Run the matchers over stored listings and record listing_match rows."""

from __future__ import annotations

import sqlite3

from pricer.match.catalogue import Catalogue
from pricer.match.fab import STRONG, FabMatcher, clean_name, parse_text
from pricer.match.mtg import MtgMatcher
from pricer.match.result import MatchResult
from pricer.util import norm_name, now_iso

MATCHER_VERSION = "4"


def load_aliases(con: sqlite3.Connection, site_id: str, game: str) -> dict[str, str]:
    rows = con.execute(
        "SELECT site_id, site_set_code, set_code FROM set_alias WHERE game = ? AND site_id IN ('*', ?) "
        "ORDER BY site_id = '*' DESC",  # site-specific rows override global ones
        (game, site_id),
    ).fetchall()
    return {r["site_set_code"]: r["set_code"] for r in rows}


def _matcher(con, cats, site_id, game):
    if game not in cats:
        cats[game] = Catalogue(con, game)
    cat = cats[game]
    if game == "mtg":
        return MtgMatcher(cat, load_aliases(con, site_id, game))
    return FabMatcher(cat)


def ensure_sku(con: sqlite3.Connection, result: MatchResult, game: str) -> None:
    if not result.sku_id:
        return
    con.execute(
        "INSERT OR IGNORE INTO sku (sku_id, printing_id, game, finish, in_catalogue) VALUES (?, ?, ?, ?, 0)",
        (result.sku_id, result.printing_id, game, result.finish),
    )


def match_listings(con: sqlite3.Connection, site_id: str | None = None, game: str | None = None,
                   rematch: bool = True, retry_open: bool = False) -> dict:
    """Match every listing (optionally one site/game). Rows a person reviewed are never touched.

    rematch=False leaves listings that have a result alone; retry_open=True then still retries those without a
    certain match, e.g. after new sets were added to the catalogue."""
    where, params = ["(m.reviewed IS NULL OR m.reviewed = 0)"], []
    if site_id:
        where.append("l.site_id = ?")
        params.append(site_id)
    if game:
        where.append("l.game = ?")
        params.append(game)
    if not rematch:
        where.append("(m.listing_id IS NULL OR m.status != 'matched')" if retry_open else "m.listing_id IS NULL")
    rows = con.execute(
        f"""SELECT l.* FROM listing l LEFT JOIN listing_match m ON m.listing_id = l.listing_id
            WHERE {' AND '.join(where)} ORDER BY l.site_id, l.listing_id""",
        params,
    ).fetchall()
    cats: dict[str, Catalogue] = {}
    matchers: dict[tuple, object] = {}
    counts = {"matched": 0, "review": 0, "unmatched": 0}
    ts = now_iso()
    for r in rows:
        key = (r["site_id"], r["game"])
        if key not in matchers:
            matchers[key] = _matcher(con, cats, *key)
        m = matchers[key]
        if len(m.cat) == 0:
            res = MatchResult(None, None, None, 0.0, f"{r['game']} catalogue not loaded")
        else:
            kwargs = dict(raw_title=r["raw_title"], raw_set_code=r["raw_set_code"], raw_set=r["raw_set"],
                          raw_finish=r["raw_finish"], raw_variant=r["raw_variant"],
                          raw_collector_number=r["raw_collector_number"])
            if r["game"] == "mtg":  # Flesh and Blood has no Multiverse IDs
                kwargs["raw_multiverse_id"] = r["raw_multiverse_id"]
            elif r["site_id"] == "tcgplayer":
                kwargs["tcgplayer_id"] = r["site_product_id"]
            res = m.match(**kwargs)
        ensure_sku(con, res, r["game"])
        con.execute(
            """INSERT INTO listing_match (listing_id, sku_id, status, method, confidence, reason, candidates,
                   reviewed, matched_at, matcher_version) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
               ON CONFLICT(listing_id) DO UPDATE SET sku_id = excluded.sku_id, status = excluded.status,
                   method = excluded.method, confidence = excluded.confidence, reason = excluded.reason,
                   candidates = excluded.candidates, matched_at = excluded.matched_at,
                   matcher_version = excluded.matcher_version""",
            (r["listing_id"], res.sku_id, res.status, res.method, res.confidence, res.reason, res.candidates,
             ts, MATCHER_VERSION),
        )
        counts[res.status] += 1
    doubled = _one_market_price_each(con)
    counts["matched"] -= doubled
    counts["review"] += doubled
    counts["inventory"] = match_inventory(con, cats)
    con.commit()
    return counts


def _one_market_price_each(con: sqlite3.Connection) -> int:
    """Two TCGplayer products cannot be one printing: keep the best match and send the others to review.

    Without this a cheap version hides a dear one, or the other way round. A person's choice comes first, then the
    title that names the same art as the printing, then the one with just its name, then the product id.
    """
    rows = con.execute(
        """SELECT m.listing_id, m.sku_id, m.method, m.confidence, m.reviewed, l.raw_title, p.variant_tags, p.name_norm
           FROM listing l JOIN listing_match m ON m.listing_id = l.listing_id AND +m.status = 'matched'
           JOIN sku k ON k.sku_id = m.sku_id JOIN printing p ON p.printing_id = k.printing_id
           WHERE l.site_id = 'tcgplayer'""").fetchall()
    by_sku: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        by_sku.setdefault(r["sku_id"], []).append(r)
    losers = []
    for same in by_sku.values():
        def rank(r):
            other_art = (parse_text(r["raw_title"])["tags"] ^ set(r["variant_tags"].split())) & STRONG
            return (not r["reviewed"], len(other_art), norm_name(clean_name(r["raw_title"])) != r["name_norm"],
                    r["method"] != "tcgplayer_id", -r["confidence"], len(r["raw_title"]), r["listing_id"])
        first, *rest = sorted(same, key=rank)
        losers += [(f"{first['raw_title']} fits this printing better", r["listing_id"]) for r in rest if not r["reviewed"]]
    con.executemany("UPDATE listing_match SET status = 'review', confidence = 0.5, reason = ? WHERE listing_id = ?", losers)
    return len(losers)


def match_inventory(con: sqlite3.Connection, cats: dict | None = None) -> int:
    cats = cats if cats is not None else {}
    n = 0
    for r in con.execute("SELECT * FROM my_inventory").fetchall():
        m = _matcher(con, cats, "my_inventory", r["game"])
        if len(m.cat) == 0:
            continue
        if r["game"] == "fab":
            res = m.match(raw_title=r["raw_title"], raw_finish=r["raw_finish"], raw_variant=r["raw_printing"],
                          raw_collector_number=r["raw_set_code"], card_name=r["raw_title"])
        else:
            res = m.match(raw_title=r["raw_title"], raw_set_code=r["raw_set_code"], raw_set=None,
                          raw_finish=r["raw_finish"], raw_variant=r["raw_printing"])
        ensure_sku(con, res, r["game"])
        con.execute("UPDATE my_inventory SET sku_id = ? WHERE inv_id = ?", (res.sku_id, r["inv_id"]))
        n += res.sku_id is not None
    return n


def apply_review(con: sqlite3.Connection, listing_id: int, sku_id: str | None, note: str = "") -> None:
    """Record a person's decision. sku_id None = 'this listing has no catalogue match'."""
    if sku_id:
        exists = con.execute("SELECT 1 FROM sku WHERE sku_id = ?", (sku_id,)).fetchone()
        if not exists:
            raise ValueError(f"unknown sku_id {sku_id}")
    con.execute(
        """INSERT INTO listing_match (listing_id, sku_id, status, method, confidence, reason, reviewed, matched_at,
               matcher_version) VALUES (?, ?, ?, 'manual', 1.0, ?, 1, ?, ?)
           ON CONFLICT(listing_id) DO UPDATE SET sku_id = excluded.sku_id, status = excluded.status,
               method = 'manual', confidence = 1.0, reason = excluded.reason, reviewed = 1,
               matched_at = excluded.matched_at""",
        (listing_id, sku_id, "matched" if sku_id else "unmatched", note, now_iso(), MATCHER_VERSION),
    )
