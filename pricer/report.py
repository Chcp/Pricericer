"""Match-quality report: how well site listings map to catalogue SKUs, and how much sites overlap."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from pricer.db import get_meta
from pricer.util import today

TARGET = 0.95

LATEST = """
    SELECT o.listing_id, o.side, o.price, o.qty FROM observation o
    JOIN (SELECT listing_id, side, MAX(obs_id) AS obs_id FROM observation
          WHERE condition = 'NM' AND language = 'en' GROUP BY listing_id, side) x ON x.obs_id = o.obs_id
"""


def _pct(n: float, d: float) -> str:
    return f"{100 * n / d:.1f}%" if d else "n/a"


def site_summary(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        f"""WITH latest AS ({LATEST}),
            val AS (SELECT listing_id, MAX(CASE WHEN side = 'buy_cash' THEN price END) AS cash,
                           MAX(CASE WHEN side = 'sell' THEN price END) AS sell FROM latest GROUP BY listing_id)
        SELECT l.site_id, s.name AS site_name, l.game, COUNT(*) AS listings,
               SUM(m.status = 'matched') AS matched, SUM(m.status = 'review') AS review,
               SUM(m.status = 'unmatched' OR m.status IS NULL) AS unmatched,
               SUM(COALESCE(v.cash, v.sell, 0)) AS value_all,
               SUM(CASE WHEN m.status = 'matched' THEN COALESCE(v.cash, v.sell, 0) ELSE 0 END) AS value_matched
        FROM listing l JOIN site s ON s.site_id = l.site_id
        LEFT JOIN listing_match m ON m.listing_id = l.listing_id
        LEFT JOIN val v ON v.listing_id = l.listing_id
        GROUP BY l.site_id, l.game ORDER BY l.game, listings DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def methods(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute(
        """SELECT l.site_id, l.game,
                  CASE WHEN m.method LIKE '%:first-of-%'
                       THEN substr(m.method, 1, instr(m.method, ':') - 1) || ' (same-frame alt art)'
                       ELSE COALESCE(m.method, '(none)') END AS method,
                  m.status, COUNT(*) AS n
           FROM listing l LEFT JOIN listing_match m ON m.listing_id = l.listing_id
           GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, n DESC"""
    ).fetchall()


def overlap(con: sqlite3.Connection) -> list[dict]:
    """How many SKUs each two imported sites share. The scraped stores are left out: that would be 700 pairs."""
    out = []
    sites = con.execute("""SELECT DISTINCT site_id, game FROM listing
                           WHERE site_key NOT LIKE 'shopify:%' AND site_key NOT LIKE 'web:%'""").fetchall()
    by_game: dict[str, list[str]] = {}
    for r in sites:
        by_game.setdefault(r["game"], []).append(r["site_id"])
    for game, ids in by_game.items():
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                r = con.execute(
                    """WITH sa AS (SELECT DISTINCT m.sku_id FROM listing l JOIN listing_match m USING (listing_id)
                                  WHERE l.site_id = ? AND m.status = 'matched'),
                            sb AS (SELECT DISTINCT m.sku_id FROM listing l JOIN listing_match m USING (listing_id)
                                  WHERE l.site_id = ? AND m.status = 'matched')
                       SELECT (SELECT COUNT(*) FROM sa) AS a, (SELECT COUNT(*) FROM sb) AS b,
                              (SELECT COUNT(*) FROM sa JOIN sb USING (sku_id)) AS both_""",
                    (a, b),
                ).fetchone()
                out.append({"game": game, "a": a, "b": b, "a_skus": r["a"], "b_skus": r["b"], "both": r["both_"]})
    return out


def collisions(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """SKUs that one site lists more than once: a sign two different printings were mapped together."""
    return con.execute(
        """SELECT l.site_id, COUNT(*) AS skus, SUM(n) AS listings FROM (
               SELECT l.site_id, m.sku_id, COUNT(*) AS n FROM listing l JOIN listing_match m USING (listing_id)
               WHERE m.status = 'matched' GROUP BY l.site_id, m.sku_id HAVING COUNT(*) > 1) l
           GROUP BY l.site_id"""
    ).fetchall()


def unknown_sets(con: sqlite3.Connection, limit: int = 25) -> list[sqlite3.Row]:
    return con.execute(
        """SELECT l.site_id, l.raw_set_code, l.raw_set, COUNT(*) AS n
           FROM listing l JOIN listing_match m USING (listing_id)
           WHERE m.reason LIKE 'unknown set%' GROUP BY 1, 2, 3 ORDER BY n DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def reasons(con: sqlite3.Connection, limit: int = 15) -> list[sqlite3.Row]:
    return con.execute(
        """SELECT l.site_id, m.status,
                  CASE WHEN m.reason LIKE 'unknown set%' THEN 'unknown set code'
                       WHEN m.reason LIKE 'no card named%' THEN 'card name not found in set'
                       WHEN m.reason LIKE 'closest name%' THEN 'fuzzy name match'
                       WHEN m.reason LIKE '%printings fit equally%' THEN 'several printings fit equally'
                       WHEN m.reason LIKE '%but printing lacks%' THEN 'variant named by site not on printing'
                       WHEN m.reason LIKE '%printing has extra%' THEN 'printing has extra variant'
                       WHEN m.reason LIKE 'catalogue has no%' THEN 'finish not in catalogue'
                       WHEN m.reason LIKE 'collector number%' THEN 'collector number disagrees'
                       WHEN m.reason LIKE 'name differs%' THEN 'name differs from catalogue'
                       ELSE COALESCE(NULLIF(m.reason, ''), '(none)') END AS reason,
                  COUNT(*) AS n
           FROM listing l JOIN listing_match m USING (listing_id)
           WHERE m.status != 'matched' GROUP BY 1, 2, 3 ORDER BY n DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def buy_comparison(con: sqlite3.Connection, a: str = "mtgmate", b: str = "gameology", limit: int = 15) -> list:
    """Cards both sites bid on (cash, NM), biggest gap first, for a quick sanity check of the matches."""
    return con.execute(
        f"""WITH latest AS ({LATEST}),
            bids AS (SELECT l.site_id, m.sku_id, MAX(x.price) AS cash, MAX(x.qty) AS qty
                     FROM listing l JOIN listing_match m USING (listing_id) JOIN latest x USING (listing_id)
                     WHERE m.status = 'matched' AND x.side = 'buy_cash' AND COALESCE(x.qty, 1) > 0
                     GROUP BY l.site_id, m.sku_id)
        SELECT p.name, p.set_code, p.collector_number, k.finish, ba.cash AS a_cash, ba.qty AS a_qty, bb.cash AS b_cash
        FROM bids ba JOIN bids bb ON bb.sku_id = ba.sku_id AND bb.site_id = ? AND ba.site_id = ?
        JOIN sku k ON k.sku_id = ba.sku_id JOIN printing p ON p.printing_id = k.printing_id
        WHERE ba.cash >= 5 AND bb.cash >= 5
        ORDER BY MAX(ba.cash, bb.cash) DESC LIMIT ?""",
        (b, a, limit),
    ).fetchall()


def gap_stats(con: sqlite3.Connection, a: str = "mtgmate", b: str = "gameology") -> dict | None:
    rows = con.execute(
        f"""WITH latest AS ({LATEST}),
            bids AS (SELECT l.site_id, m.sku_id, MAX(x.price) AS cash
                     FROM listing l JOIN listing_match m USING (listing_id) JOIN latest x USING (listing_id)
                     WHERE m.status = 'matched' AND x.side = 'buy_cash' AND COALESCE(x.qty, 1) > 0
                     GROUP BY l.site_id, m.sku_id)
        SELECT ba.cash AS a, bb.cash AS b FROM bids ba JOIN bids bb ON bb.sku_id = ba.sku_id
        WHERE ba.site_id = ? AND bb.site_id = ? AND ba.cash >= 1 AND bb.cash >= 1""",
        (a, b),
    ).fetchall()
    if not rows:
        return None
    gaps = sorted(abs(r["a"] - r["b"]) / min(r["a"], r["b"]) for r in rows)
    n = len(gaps)
    return {"n": n, "median": gaps[n // 2], "over20": sum(g > 0.2 for g in gaps) / n,
            "over100": sum(g > 1.0 for g in gaps) / n}


def inventory(con: sqlite3.Connection) -> dict:
    r = con.execute("SELECT COUNT(*) AS n, SUM(sku_id IS NOT NULL) AS matched FROM my_inventory").fetchone()
    return dict(r)


def review_rows(con: sqlite3.Connection, statuses=("review", "unmatched")) -> list[sqlite3.Row]:
    q = ",".join("?" * len(statuses))
    return con.execute(
        f"""SELECT l.listing_id, l.site_id, l.game, l.raw_set_code, l.raw_set, l.raw_title, l.raw_variant,
                   l.raw_collector_number, l.raw_finish, m.status, m.confidence, m.method, m.reason, m.sku_id,
                   p.name AS suggested_name, p.set_code AS suggested_set, p.collector_number AS suggested_number,
                   p.variant_tags AS suggested_tags, p.edition AS suggested_edition
            FROM listing l JOIN listing_match m USING (listing_id)
            LEFT JOIN sku k ON k.sku_id = m.sku_id LEFT JOIN printing p ON p.printing_id = k.printing_id
            WHERE m.status IN ({q}) AND m.reviewed = 0
            ORDER BY l.site_id, m.status, m.confidence DESC, l.raw_set_code, l.raw_title""",
        statuses,
    ).fetchall()


def export_review_csv(con: sqlite3.Connection, path: Path) -> int:
    rows = review_rows(con)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["listing_id", "site", "game", "set_code", "set", "title", "variant", "collector_number", "finish",
                    "status", "confidence", "reason", "suggested_sku_id", "suggested_name", "suggested_set",
                    "suggested_number", "suggested_tags", "decision_sku_id"])
        for r in rows:
            w.writerow([r["listing_id"], r["site_id"], r["game"], r["raw_set_code"], r["raw_set"], r["raw_title"],
                        r["raw_variant"], r["raw_collector_number"], r["raw_finish"], r["status"],
                        f"{r['confidence']:.2f}", r["reason"], r["sku_id"], r["suggested_name"],
                        r["suggested_set"], r["suggested_number"], r["suggested_tags"], ""])
    return len(rows)


def build(con: sqlite3.Connection) -> str:
    L: list[str] = []
    add = L.append
    add(f"# Pricer match report, {today()}\n")
    mtg_n = con.execute("SELECT COUNT(*) FROM printing WHERE game = 'mtg'").fetchone()[0]
    fab_n = con.execute("SELECT COUNT(*) FROM printing WHERE game = 'fab'").fetchone()[0]
    add("## Catalogues\n")
    add("| Game | Source | Printings | Loaded |")
    add("| --- | --- | ---: | --- |")
    add(f"| MTG | Scryfall default cards | {mtg_n:,} | {get_meta(con, 'catalogue_mtg_loaded_at') or 'not loaded'} |")
    add(f"| FaB | fab-cube | {fab_n:,} | {get_meta(con, 'catalogue_fab_loaded_at') or 'not loaded'} |")
    add("")

    summary = site_summary(con)
    add(f"## Match rate by site (target: {TARGET:.0%} of rows matched at confidence 0.8 or more)\n")
    add("| Site | Game | Listings | Matched | Review | Unmatched | Matched % | Matched % of $ value | Target |")
    add("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for s in summary:
        ok = (s["matched"] or 0) / s["listings"] >= TARGET if s["listings"] else False
        add(f"| {s['site_name']} | {s['game'].upper()} | {s['listings']:,} | {s['matched'] or 0:,} | {s['review'] or 0:,} | "
            f"{s['unmatched'] or 0:,} | {_pct(s['matched'] or 0, s['listings'])} | "
            f"{_pct(s['value_matched'] or 0, s['value_all'] or 0)} | {'met' if ok else 'not met'} |")
    add("\n$ value weights each listing by its cash bid (buylists) or NM sell price, so bulk commons count less.\n")

    add("## How listings were matched\n")
    add("| Site | Game | Method | Status | Listings |")
    add("| --- | --- | --- | --- | ---: |")
    for r in methods(con):
        add(f"| {r['site_id']} | {r['game']} | {r['method']} | {r['status'] or 'unmatched'} | {r['n']:,} |")
    add("")

    ov = overlap(con)
    if ov:
        add("## Overlap between sites (matched SKUs)\n")
        add("| Game | Site A | Site B | SKUs at A | SKUs at B | On both |")
        add("| --- | --- | --- | ---: | ---: | ---: |")
        for o in ov:
            add(f"| {o['game']} | {o['a']} | {o['b']} | {o['a_skus']:,} | {o['b_skus']:,} | {o['both']:,} |")
        add("")
    col = collisions(con)
    if col:
        add("**Same SKU listed more than once by one site** (possible wrong matches, or condition/language rows):\n")
        for c in col:
            add(f"- {c['site_id']}: {c['skus']:,} SKUs carry {c['listings']:,} listings")
        add("")

    gs = gap_stats(con)
    if gs:
        add("## MTG Mate vs Gameology cash bids on the same SKU\n")
        add(f"{gs['n']:,} SKUs where both bid $1 or more. Median gap {gs['median']:.0%}; "
            f"{gs['over20']:.0%} differ by more than 20%; {gs['over100']:.1%} differ by more than 100% "
            f"(the extreme tail is where remaining wrong matches would show up).\n")
        rows = buy_comparison(con)
        if rows:
            add("Highest-value cards both stores bid on:\n")
            add("| Card | Set | No. | Finish | MTG Mate cash (A$) | MTG Mate buy qty | Gameology cash (A$) |")
            add("| --- | --- | --- | --- | ---: | ---: | ---: |")
            for r in rows:
                add(f"| {r['name']} | {r['set_code'].upper()} | {r['collector_number']} | {r['finish']} | "
                    f"{r['a_cash']:.2f} | {r['a_qty'] if r['a_qty'] is not None else ''} | {r['b_cash']:.2f} |")
            add("")

    inv = inventory(con)
    if inv["n"]:
        add("## Your selling list\n")
        add(f"{inv['matched'] or 0} of {inv['n']} rows matched to a catalogue SKU.\n")

    us = unknown_sets(con)
    if us:
        add("## Set codes the catalogue does not know (add to set_alias)\n")
        add("| Site | Set code | Set name | Listings |")
        add("| --- | --- | --- | ---: |")
        for r in us:
            add(f"| {r['site_id']} | {r['raw_set_code']} | {r['raw_set']} | {r['n']:,} |")
        add("")
    rs = reasons(con)
    if rs:
        add("## Why rows are not matched\n")
        add("| Site | Status | Reason | Listings |")
        add("| --- | --- | --- | ---: |")
        for r in rs:
            add(f"| {r['site_id']} | {r['status']} | {r['reason']} | {r['n']:,} |")
        add("")
    sample = review_rows(con)[:25]
    if sample:
        add("## Sample of the review queue\n")
        add("| Site | Set | Title | Variant | Finish | Conf. | Suggested | Reason |")
        add("| --- | --- | --- | --- | --- | ---: | --- | --- |")
        for r in sample:
            sug = f"{r['suggested_name']} {(r['suggested_set'] or '').upper()} #{r['suggested_number']}" if r["sku_id"] else ""
            add(f"| {r['site_id']} | {r['raw_set_code']} | {r['raw_title']} | {r['raw_variant'] or ''} | "
                f"{r['raw_finish'] or ''} | {r['confidence']:.2f} | {sug} | {r['reason'] or ''} |")
        add("")
    return "\n".join(L)


def write(con: sqlite3.Connection, out_dir: Path) -> tuple[Path, Path, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / f"match_report_{today()}.md"
    md.write_text(build(con), encoding="utf-8")
    queue = out_dir / f"review_queue_{today()}.csv"
    n = export_review_csv(con, queue)
    return md, queue, n
