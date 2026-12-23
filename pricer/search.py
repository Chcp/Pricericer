"""Minimal card search: one row per SKU with each site's latest NM buy/sell (preview of the Pricer view)."""

from __future__ import annotations

import sqlite3

from pricer.util import norm_name


def search(con: sqlite3.Connection, query: str, game: str | None = None, limit: int = 30) -> list[dict]:
    q = norm_name(query)
    terms = q.split()
    if not terms:
        return []
    where = "(" + " AND ".join("p.name_norm LIKE ?" for _ in terms) + ")"
    params: list = [f"%{t}%" for t in terms]
    if q.isdigit():  # a Multiverse ID finds its printing directly
        where = f"({where} OR ' ' || p.multiverse_ids || ' ' LIKE ?)"
        params.append(f"% {q} %")
    if game:
        where += " AND p.game = ?"
        params.append(game)
    rows = con.execute(
        f"""WITH latest AS (
                SELECT o.* FROM observation o JOIN (
                    SELECT listing_id, side, MAX(obs_id) AS obs_id FROM observation
                    WHERE condition = 'NM' GROUP BY listing_id, side) x ON x.obs_id = o.obs_id)
            SELECT k.sku_id, p.game, p.name, p.set_code, p.collector_number, p.variant_tags, k.finish, p.multiverse_ids,
                   l.site_id, x.side, x.price, x.qty, x.currency
            FROM printing p JOIN sku k ON k.printing_id = p.printing_id
            JOIN listing_match m ON m.sku_id = k.sku_id AND m.status = 'matched'
            JOIN listing l ON l.listing_id = m.listing_id
            JOIN latest x ON x.listing_id = l.listing_id
            WHERE {where}
            ORDER BY p.name, p.set_code, p.collector_number, k.finish""",
        params,
    ).fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        d = out.setdefault(r["sku_id"], {
            "sku_id": r["sku_id"], "game": r["game"], "name": r["name"], "set": r["set_code"].upper(),
            "number": r["collector_number"], "tags": r["variant_tags"], "finish": r["finish"],
            "multiverse": r["multiverse_ids"] or "", "sites": {},
        })
        sides, offer = d["sites"].setdefault(r["site_id"], {}), (r["price"], r["qty"], r["currency"])
        if r["side"] not in sides or (is_live_bid(offer) and not is_live_bid(sides[r["side"]])):
            sides[r["side"]] = offer  # two listings on one printing: show the one the store is really buying
    return list(out.values())[:limit]


def is_live_bid(offer: tuple) -> bool:
    """A price the store will act on. qty 0 = not buying; None = no stated limit."""
    price, qty, _currency = offer
    return price is not None and qty != 0


def best_bid_sites(d: dict) -> list[str]:
    """Sites with the highest cash bid that is still open. Bids for zero copies never count."""
    bids = {site: s["buy_cash"][0] for site, s in d["sites"].items() if "buy_cash" in s and is_live_bid(s["buy_cash"])}
    return [site for site, price in bids.items() if price == max(bids.values())]


def format_results(results: list[dict]) -> str:
    if not results:
        return "No matches."
    lines = []
    for d in results:
        tags = f" [{d['tags']}]" if d["tags"] else ""
        mv = f"  Multiverse {d['multiverse']}" if d["multiverse"] else ""
        lines.append(f"{d['name']} - {d['set']} #{d['number']} {d['finish']}{tags}{mv}")
        for site, sides in sorted(d["sites"].items()):
            parts = []
            for side in ("sell", "buy_cash", "buy_credit"):
                if side in sides:
                    price, qty, cur = sides[side]
                    q = "" if qty is None else (f" (stock {qty})" if side == "sell" else f" (buys {qty})" if qty else " (not buying)")
                    shown = "-" if price is None else f"{cur} {price:.2f}"
                    parts.append(f"{side.replace('_', ' ')} {shown}{q}")
            lines.append(f"    {site:<12} " + " | ".join(parts))
    return "\n".join(lines)
