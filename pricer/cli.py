"""Command line entry point: `pricer <command>` (or `python -m pricer <command>`)."""

from __future__ import annotations

import argparse
import csv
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
        print(f"  {r['printings']:,} printings of {r['cards']:,} cards, {r['sets']:,} sets")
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
    from pricer.search import format_results, search

    con = _con(args)
    print(format_results(search(con, " ".join(args.query), game=args.game)))
    return 0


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
