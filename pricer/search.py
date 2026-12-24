"""Card search: one entry per printing and finish with each site's current sale price and buylist bids."""

from __future__ import annotations

import sqlite3

from pricer.importers.common import CONDITION_ORDER
from pricer.util import norm_name

CONDITION_LABEL = {"ANY": "ungraded"}


def empty_offers() -> dict:
    """The per-site parts of a result, before apply_offers fills them."""
    return {"sites": {}, "conditions": {}, "site_names": {}, "urls": {}, "seen": {}, "anchors": set()}


def search(con: sqlite3.Connection, query: str, game: str | None = None, limit: int = 30) -> list[dict]:
    """One dict per printing and finish with d["sites"][site_id][side] = (price, qty, currency).

    Sale prices are for copies in stock: near mint where the store has one, otherwise its best condition, which
    d["conditions"][site_id] names (NM, LP, MP, HP, DMG, or ANY when the store does not grade).
    d["anchors"] has the sites that are overseas market references, not stores to buy from.
    """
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
    # CROSS JOIN and +status steer SQLite: names first, then each SKU's own listings. Left to itself it walks every
    # matched listing through the status index, which takes minutes with half a million of them.
    skus = con.execute(
        f"""SELECT k.sku_id, p.game, p.name, p.set_code, p.collector_number, p.variant_tags, k.finish, p.multiverse_ids
            FROM printing p CROSS JOIN sku k ON k.printing_id = p.printing_id
            WHERE {where} AND EXISTS (SELECT 1 FROM listing_match m WHERE m.sku_id = k.sku_id AND +m.status = 'matched')
            ORDER BY p.name, p.set_code, p.collector_number, k.finish""",
        params,
    )
    out = []
    for r in skus:
        d = {
            "sku_id": r["sku_id"], "game": r["game"], "name": r["name"], "set": r["set_code"].upper(),
            "number": r["collector_number"], "tags": r["variant_tags"], "finish": r["finish"],
            "multiverse": r["multiverse_ids"] or "", **empty_offers(),
        }
        _add_offers(con, d)
        if d["sites"]:
            out.append(d)
            if len(out) == limit:
                break
    return out


def _add_offers(con: sqlite3.Connection, d: dict) -> None:
    apply_offers(d, offer_rows(con, [d["sku_id"]]).get(d["sku_id"], []))


def offer_rows(con: sqlite3.Connection, sku_ids: list[str]) -> dict[str, list[sqlite3.Row]]:
    """Every store's latest price rows for each SKU that has any."""
    out: dict[str, list[sqlite3.Row]] = {}
    for i in range(0, len(sku_ids), 500):  # SQLite limits the number of parameters
        part = sku_ids[i:i + 500]
        for r in con.execute(
            f"""SELECT m.sku_id, l.site_id, s.name AS site_name, s.is_market_anchor, l.site_key, l.url,
                       o.side, o.condition, o.price, o.qty, o.currency, o.last_seen
                FROM listing_match m JOIN listing l ON l.listing_id = m.listing_id JOIN site s ON s.site_id = l.site_id
                JOIN observation o ON o.listing_id = l.listing_id
                WHERE m.sku_id IN ({",".join("?" * len(part))}) AND +m.status = 'matched'
                  AND (o.side = 'sell' OR o.condition = 'NM')
                  AND o.obs_id = (SELECT MAX(n.obs_id) FROM observation n WHERE n.listing_id = o.listing_id
                                  AND n.side = o.side AND n.condition = o.condition AND n.language = o.language)""",
            part,
        ):
            out.setdefault(r["sku_id"], []).append(r)
    return out


def apply_offers(d: dict, rows: list[sqlite3.Row]) -> None:
    """Reduce a SKU's price rows to one offer per site and side."""
    best_ask: dict[str, tuple] = {}
    for r in rows:
        site, offer = r["site_id"], (r["price"], r["qty"], r["currency"])
        if r["side"] == "sell":
            if not is_live_bid(offer):
                continue                                   # sold out: not a price anyone can buy at
            # near mint first, then prices read from the store's own site over an older export, then the cheapest
            rank = (CONDITION_ORDER.index(r["condition"]) if r["condition"] in CONDITION_ORDER else len(CONDITION_ORDER),
                    not r["site_key"].startswith(("shopify:", "web:")), r["price"])
            if site in best_ask and best_ask[site] <= rank:
                continue
            best_ask[site] = rank
            d["conditions"][site] = r["condition"]
            d["urls"][site] = r["url"]
        sides = d["sites"].setdefault(site, {})
        d["site_names"][site] = r["site_name"]
        if r["is_market_anchor"]:
            d["anchors"].add(site)
        d["seen"][site] = max(d["seen"].get(site, ""), r["last_seen"])
        if r["side"] == "sell" or r["side"] not in sides or _better_bid(offer, sides[r["side"]]):
            sides[r["side"]] = offer


def _better_bid(new: tuple, old: tuple) -> bool:
    """Two listings on one printing: show the one the store is really buying, and of two live ones the higher."""
    return is_live_bid(new) and (not is_live_bid(old) or new[0] > old[0])


def lowest_ask_sites(d: dict) -> list[str]:
    """Sites with the lowest near mint sale price in AUD, when at least two sites can be compared."""
    asks = {site: s["sell"][0] for site, s in d["sites"].items()
            if "sell" in s and s["sell"][2] == "AUD" and site not in d["anchors"] and d["conditions"].get(site) == "NM"}
    return [site for site, price in asks.items() if price == min(asks.values())] if len(asks) > 1 else []


def ordered_sites(d: dict) -> list[str]:
    """Sites with a card for sale, cheapest first, then sites that only buy, highest cash bid first, then references."""
    def key(site):
        s = d["sites"][site]
        if site in d["anchors"]:
            return (2, 0, site)
        if "sell" in s:
            return (0, s["sell"][0], site)
        bid = s.get("buy_cash")
        return (1, -bid[0] if bid and is_live_bid(bid) else 0, site)
    return sorted(d["sites"], key=key)


def site_label(d: dict, site: str) -> str:
    return d["site_names"][site] + (" (US market)" if site in d["anchors"] else "")


def in_aud(offer: tuple, rates: dict[str, float]) -> str:
    """'A$54.31 (US$35.67)' for a price in USD; 'US$35.67' while there is no exchange rate."""
    price, _qty, currency = offer
    sign = {"USD": "US$", "NZD": "NZ$"}.get(currency, f"{currency} ")
    native = f"{sign}{price:,.2f}"
    return f"A${price * rates[currency]:,.2f} ({native})" if currency in rates else native


def aud_rates(con: sqlite3.Connection) -> dict[str, float]:
    """The newest rate of every currency that has one."""
    return {r[0]: r[1] for r in con.execute("SELECT currency, aud_rate FROM fx_rate ORDER BY date")}


def condition_label(d: dict, site: str) -> str:
    """'' for near mint, else what to print after the sale price."""
    c = d["conditions"].get(site, "NM")
    return "" if c == "NM" else CONDITION_LABEL.get(c, c)


def is_live_bid(offer: tuple) -> bool:
    """A price the store will act on. qty 0 = not buying; None = no stated limit."""
    price, qty, _currency = offer
    return price is not None and qty != 0


def best_bid_sites(d: dict) -> list[str]:
    """Sites with the highest cash bid that is still open. Bids for zero copies never count."""
    bids = {site: s["buy_cash"][0] for site, s in d["sites"].items() if "buy_cash" in s and is_live_bid(s["buy_cash"])}
    return [site for site, price in bids.items() if price == max(bids.values())]


def format_results(results: list[dict], rates: dict[str, float] | None = None) -> str:
    if not results:
        return "No matches."
    lines = []
    for d in results:
        tags = f" [{d['tags']}]" if d["tags"] else ""
        mv = f"  Multiverse {d['multiverse']}" if d["multiverse"] else ""
        lines.append(f"{d['name']} - {d['set']} #{d['number']} {d['finish']}{tags}{mv}")
        low = lowest_ask_sites(d)
        for site in ordered_sites(d):
            sides, parts = d["sites"][site], []
            for side in ("sell", "buy_cash", "buy_credit"):
                if side in sides:
                    price, qty, cur = sides[side]
                    if qty is None:
                        q = ""
                    elif side == "sell":
                        q = f" (stock {qty})"
                    else:
                        q = f" (buys {qty})" if qty else " (not buying)"
                    shown = "-" if price is None else f"{cur} {price:.2f}"
                    if cur != "AUD" and price is not None:
                        shown = in_aud(sides[side], rates or {})
                    if side == "sell":
                        q = (f" {condition_label(d, site)}" if condition_label(d, site) else "") + q
                        q += " (lowest)" if site in low else ""
                    parts.append(f"{side.replace('_', ' ')} {shown}{q}")
            lines.append(f"    {site_label(d, site):<24} " + " | ".join(parts))
    return "\n".join(lines)
