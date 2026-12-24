"""Command line entry point: `pricer <command>` (or `python -m pricer <command>`)."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

from pricer import db


def _con(args):
    return db.connect(args.db)


def cmd_init(args) -> int:
    con = _con(args)
    print(f"Database ready: {args.db or db.default_db_path()}")
    con.close()
    return 0


def cmd_catalogue(args) -> int:
    con = _con(args)
    if args.game in ("mtg", "all"):
        from pricer.catalog import scryfall

        print("Loading MTG catalogue from Scryfall ...", flush=True)
        r = scryfall.update(con, args.cards_file if args.game == "mtg" else None,
                            args.sets_file if args.game == "mtg" else None)
        print(f"  {r['printings']:,} printings, {r['sets']:,} sets")
    if args.game in ("fab", "all"):
        from pricer.catalog import fabcube

        print("Loading FaB catalogue from fab-cube ...", flush=True)
        r = fabcube.update(con, args.cards_file if args.game == "fab" else None,
                           args.sets_file if args.game == "fab" else None)
        print(f"  {r['printings']:,} printings of {r['cards']:,} cards, {r['sets']:,} sets"
              + (f" ({r['draft']:,} printings from the draft list of new sets)" if r["draft"] else ""))
    return 0


def cmd_import(args) -> int:
    from pricer.importers import get_importer
    from pricer.importers.common import export_parts

    con = _con(args)
    r = get_importer(args.source).run(con, args.file)
    if args.source != "goodgames-fab":
        for part in export_parts(args.file)[1:]:
            print(f"  includes {part.name}")
    print(f"Imported {r['rows_seen']:,} rows from {args.file}: {r['rows_new']:,} new, "
          f"{r['rows_changed']:,} changed, {r['rows_unchanged']:,} unchanged (run {r['run_id']})")
    return 0


def cmd_match(args) -> int:
    from pricer.match.engine import match_listings

    con = _con(args)
    r = match_listings(con, site_id=args.site, game=args.game, rematch=not args.new_only)
    total = r["matched"] + r["review"] + r["unmatched"]
    print(f"Matched {r['matched']:,} of {total:,} listings; {r['review']:,} to review; {r['unmatched']:,} unmatched; "
          f"{r['inventory']} inventory rows matched")
    return 0


def cmd_report(args) -> int:
    from pricer import report

    con = _con(args)
    md, queue, n = report.write(con, Path(args.out))
    print(f"Report: {md}\nReview queue ({n:,} rows): {queue}")
    return 0


def cmd_review_import(args) -> int:
    from pricer.match.engine import apply_review

    con = _con(args)
    n = 0
    with open(args.file, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            decision = (row.get("decision_sku_id") or "").strip()
            if not decision:
                continue
            if decision.lower() in ("ok", "yes", "y", "accept"):
                decision = row.get("suggested_sku_id") or ""
                if not decision:
                    continue
            apply_review(con, int(row["listing_id"]), None if decision.lower() == "none" else decision, "review csv")
            n += 1
    con.commit()
    print(f"Saved {n} review decisions. They are kept on every future match run.")
    return 0


def cmd_alias(args) -> int:
    con = _con(args)
    con.execute(
        "INSERT INTO set_alias (site_id, game, site_set_code, set_code) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(site_id, game, site_set_code) DO UPDATE SET set_code = excluded.set_code",
        (args.site, args.game, args.site_code.upper(), args.set_code.lower() if args.game == "mtg" else args.set_code),
    )
    con.commit()
    print(f"{args.site}: {args.site_code} -> {args.set_code}. Run `pricer match` to apply.")
    return 0


def cmd_search(args) -> int:
    from pricer.search import aud_rates, format_results, search

    con = _con(args)
    print(format_results(search(con, " ".join(args.query), game=args.game), aud_rates(con)))
    return 0


def cmd_list(args) -> int:
    from pricer import cardlist

    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    cards = cardlist.parse(text)
    con = _con(args)
    lines = cardlist.price_list(con, cards, any_printing=args.any_printing)
    con.close()
    print(cardlist.summary_text(cards.format, lines))
    if args.out:
        cardlist.write_csv(lines, args.out)
        print(f"\nSaved {args.out}")
    if args.post:
        from pricer.salepost import sale_post

        post = sale_post(lines)
        Path(args.post).write_text(post.text + "\n", encoding="utf-8")
        print("\n".join(["", f"Saved the sale post to {args.post}", *post.notes]))
    return 0


def cmd_scan(args) -> int:
    """Name the cards on photos and write them as a list."""
    from pricer import cardlist

    try:
        from pricer.scan import folder
    except ImportError as e:
        print(f"This command needs numpy and Pillow ({e.name} is missing). To install them: pip install -e .[scan]",
              file=sys.stderr)
        return 1
    files = folder.photos(args.photos)
    if not files:
        print("No photos found.", file=sys.stderr)
        return 1
    con = _con(args)
    cards = list(folder.scan(con, files, args.foil, args.condition, lambda text: print(text, flush=True)))
    con.close()
    known = [c for c in cards if c["sku"]]
    marks = {"sure": " ", "check": "?", "unknown": "-"}
    print()
    for c in cards:
        price = f"A${c['low'] / 100:,.2f}" if c["low"] and c["sku"] else ""
        what = f"{c['name']}, {c['set'].upper()} {c['number']}, {c['finish']}" if c["sku"] else c["note"]
        note = f"  {c['note']}" if c["state"] == "check" else ""
        print(f"{marks[c['state']]} {c['place']:<28} {what:<62} {price:>10}{note}")
    check, unknown = (sum(c["state"] == s for c in cards) for s in ("check", "unknown"))
    print(f"\n{len(known)} cards, A${sum(c['low'] for c in known) / 100:,.2f} at the lowest store prices. "
          f"{check} to check (?), {unknown} not recognised (-).")
    if args.out:
        Path(args.out).write_text(cardlist.table_text(known), encoding="utf-8-sig")
        print(f"Saved {args.out}. It opens in Card list, or with: pricer list {args.out}")
    return 0


def cmd_stores(args) -> int:
    from pricer.scrape.slow import SLOW_STORES
    from pricer.stores import STORES

    for s in STORES:
        games = "+".join(g for g, c in (("MTG", s.mtg), ("FaB", s.fab)) if c)
        print(f"{s.site_id:<14} {s.name:<26} {games:<8} {s.host}{'   ' + s.notes if s.notes else ''}")
    for s in SLOW_STORES:
        print(f"{s.site_id:<14} {s.name:<26} {'MTG':<8} {s.host}   Read a set at a time, {s.interval:.0f} s apart.")
    print(f"{'tcgplayer':<14} {'TCGplayer':<26} {'FaB':<8} US market prices in USD, for comparison. Not a store.")
    print(f"{len(STORES) + len(SLOW_STORES)} stores")
    return 0


CATALOGUE_MAX_AGE_DAYS = 6
SLOW_MINUTES = 15                   # for the stores that want long pauses, when a person is waiting for the update
SLOW_MINUTES_UNATTENDED = 13 * 60   # the weekly run has all day: MTG Mate alone needs about 12 hours


def _stale_catalogues(con, games) -> list[str]:
    """Catalogues to download before matching: never loaded, or old enough that a new set may be missing."""
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for g in games:
        loaded = db.get_meta(con, f"catalogue_{g}_loaded_at")
        if not loaded or now - dt.datetime.fromisoformat(loaded) > dt.timedelta(days=CATALOGUE_MAX_AGE_DAYS):
            out.append(g)
    return out


def cmd_update_stores(args) -> int:
    """Collect sale prices from the stores, then match what is new."""
    from pricer.match.engine import match_listings
    from pricer.scrape.slow import SLOW_STORES, update_slow_stores
    from pricer.scrape.tcgcsv import SOURCE
    from pricer.scrape.update import GAMES, update_stores

    con = _con(args)
    games = [args.game] if args.game else list(GAMES)
    refreshed = []
    if not args.no_catalogue:
        for g in _stale_catalogues(con, games):
            try:
                cmd_catalogue(argparse.Namespace(db=args.db, game=g, cards_file=None, sets_file=None))
                refreshed.append(g)
            except OSError as e:
                if not con.execute("SELECT 1 FROM printing WHERE game = ? LIMIT 1", (g,)).fetchone():
                    raise
                print(f"  could not download it ({e}); using the one already here")
    if "fab" in refreshed:                  # seconds; a card new to the list may have been matched to its namesake
        match_listings(con, game="fab")
    slow = [s for s in SLOW_STORES if (not args.store or s.site_id in args.store) and "mtg" in games]
    if args.max_pages < 100 and not args.store:                     # a quick test
        slow = []
    reference = "fab" in games and (SOURCE.site_id in args.store if args.store else args.max_pages >= 100)
    fast = [s for s in args.store or [] if s not in {SOURCE.site_id, *(x.site_id for x in SLOW_STORES)}]
    results, r = [], {"matched": 0, "review": 0, "unmatched": 0}
    if fast or not args.store:
        print("Reading the stores, about one page a second each. This takes a while.", flush=True)
        results += update_stores(con, fast, games, max_pages=args.max_pages)
    market = _update_market(con) if reference else None
    if fast or reference or not args.store:
        r = match_listings(con, rematch=False, retry_open=True)      # so these can be searched already
    if slow and args.slow_minutes > 0:
        hours = f"{args.slow_minutes / 60:.0f} hours" if args.slow_minutes > 90 else f"{args.slow_minutes:.0f} minutes"
        print(f"Reading {' and '.join(s.name for s in slow)}, which ask for long pauses: up to {hours}, oldest prices first.",
              flush=True)
        results += update_slow_stores(con, args.slow_minutes, slow)
        more = match_listings(con, rematch=False)
        r = {k: r[k] + more[k] for k in ("matched", "review", "unmatched")}
    ok = [x for x in results if x.listings]
    offers = sum(x.listings for x in results)
    stock = f"{offers:,} cards in stock at {len({x.store.site_id for x in ok})} stores. " if results else ""
    print(f"\n{stock}{r['matched']:,} newly matched to a printing, {r['review']:,} to review, {r['unmatched']:,} unmatched.")
    failed = sorted({x.store.name for x in results if not x.listings and x.problems})
    if failed:
        print(f"Not read this time (their last known prices are kept): {', '.join(failed)}")
    if market and market.problems and not market.listings:
        print("The US market prices were not read this time (the last known ones are kept).")
        return 0 if ok else 1
    return 0 if ok or not failed else 1


def _update_market(con):
    """US market prices for Flesh and Blood and the exchange rate that turns them into AUD."""
    from pricer import fx
    from pricer.scrape.tcgcsv import update_reference

    print("Reading US market prices for Flesh and Blood.", flush=True)
    result = update_reference(con)
    try:
        rate, date = fx.update_rate(con)
        print(f"  US$1 = A${rate:.4f} ({date})")
    except (OSError, ValueError) as e:
        old = fx.latest_rate(con)
        print(f"  could not get the exchange rate ({e}); " + (f"using the one of {old[1]}" if old else "prices show in USD only"))
    return result


def cmd_phase1(args) -> int:
    """Everything in one go: catalogues, the three imports, matching and the report."""
    ns = argparse.Namespace(**vars(args))
    for game in ("mtg", "fab"):
        if (game == "mtg" and args.skip_mtg) or (game == "fab" and args.skip_fab):
            continue
        ns.game, ns.cards_file, ns.sets_file = game, None, None
        if game == "mtg" and args.scryfall_file:
            ns.cards_file = args.scryfall_file
        if game == "fab" and args.fab_dir:
            ns.cards_file, ns.sets_file = str(Path(args.fab_dir) / "card.json"), str(Path(args.fab_dir) / "set.json")
        cmd_catalogue(ns)
    for source, path in (("mtgmate", args.mtgmate), ("gameology", args.gameology), ("goodgames-fab", args.gg_fab)):
        if path:
            ns.source, ns.file = source, path
            cmd_import(ns)
    ns.site = ns.game = None
    ns.new_only = False
    cmd_match(ns)
    return cmd_report(ns)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pricer", description=__doc__)
    p.add_argument("--db", help="database file (default: data\\pricer.db in the app folder, or $PRICER_HOME)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create the database").set_defaults(func=cmd_init)

    c = sub.add_parser("catalogue", aliases=["catalog"], help="download and load card catalogues")
    c.add_argument("game", choices=["mtg", "fab", "all"])
    c.add_argument("--cards-file", help="use a local file instead of downloading")
    c.add_argument("--sets-file", help="use a local sets file instead of downloading")
    c.set_defaults(func=cmd_catalogue)

    i = sub.add_parser("import", help="import a site export")
    i.add_argument("source", choices=["mtgmate", "gameology", "goodgames-fab"])
    i.add_argument("file")
    i.set_defaults(func=cmd_import)

    m = sub.add_parser("match", help="match listings to catalogue SKUs")
    m.add_argument("--site")
    m.add_argument("--game", choices=["mtg", "fab"])
    m.add_argument("--new-only", action="store_true", help="only listings never matched before")
    m.set_defaults(func=cmd_match)

    r = sub.add_parser("report", help="write the match report and review queue")
    r.add_argument("--out", default="reports")
    r.set_defaults(func=cmd_report)

    rv = sub.add_parser("review-import", help="save decisions from an edited review queue CSV")
    rv.add_argument("file")
    rv.set_defaults(func=cmd_review_import)

    a = sub.add_parser("alias", help="map a site's set code to a catalogue set code")
    a.add_argument("site", help="site id, or * for every site")
    a.add_argument("site_code")
    a.add_argument("set_code")
    a.add_argument("--game", default="mtg", choices=["mtg", "fab"])
    a.set_defaults(func=cmd_alias)

    s = sub.add_parser("search", help="look up a card across sites")
    s.add_argument("query", nargs="+")
    s.add_argument("--game", choices=["mtg", "fab"])
    s.set_defaults(func=cmd_search)

    li = sub.add_parser("list", help="price a card list: a Moxfield, Fabrary or Pricer list in a text or CSV file")
    li.add_argument("file", help="the list, or - to read it from standard input")
    li.add_argument("--out", help="also write every card with its prices to this CSV file")
    li.add_argument("--post", help="also write the list as a sale post for Facebook or a forum to this text file")
    li.add_argument("--any-printing", action="store_true", help="ignore set and number: the cheapest printing of each card")
    li.set_defaults(func=cmd_list)

    sc = sub.add_parser("scan", help="name the cards on photos of binder pages, tables or single cards")
    sc.add_argument("photos", nargs="+", help="photos, or folders with photos")
    sc.add_argument("--out", help="write the cards as a Pricer list to this CSV file")
    sc.add_argument("--foil", action="store_true", help="the cards are foils")
    sc.add_argument("--condition", default="NM", choices=["NM", "LP", "MP", "HP", "DMG"])
    sc.set_defaults(func=cmd_scan)

    st = sub.add_parser("stores", help="list the stores whose sale prices can be collected")
    st.set_defaults(func=cmd_stores)

    u = sub.add_parser("update-stores", help="collect sale prices from the stores and match them")
    u.add_argument("--store", action="append", help="only this store id (repeat for several); see `pricer stores`")
    u.add_argument("--game", choices=["mtg", "fab"])
    u.add_argument("--max-pages", type=int, default=100, help="stop each collection after this many pages of 250 (a quick test)")
    u.add_argument("--no-catalogue", action="store_true", help="do not refresh card catalogues older than 6 days")
    u.add_argument("--slow-minutes", type=float, default=SLOW_MINUTES,
                   help="time for MTG Mate and MagicCards.com.au, which are read a set at a time (default %(default)s; 0 = skip)")
    u.set_defaults(func=cmd_update_stores)

    ph = sub.add_parser("phase1", help="load catalogues, import CSVs, match and report in one go")
    ph.add_argument("--mtgmate")
    ph.add_argument("--gameology")
    ph.add_argument("--gg-fab")
    ph.add_argument("--scryfall-file", help="local Scryfall default-cards JSON instead of downloading")
    ph.add_argument("--fab-dir", help="folder with fab-cube card.json and set.json instead of downloading")
    ph.add_argument("--skip-mtg", action="store_true")
    ph.add_argument("--skip-fab", action="store_true")
    ph.add_argument("--out", default="reports")
    ph.set_defaults(func=cmd_phase1)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
