"""Scans photos from files or folders into a Pricer list: `pricer scan PHOTO ... --out list.csv`.

The page in the browser asks when it is unsure. Here nobody is there to answer, so a card with a doubt keeps its likeliest
printing and says in the Note column which others it could be.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from pricer.scan import engine, pack
from pricer.scan.server import PRINTS, sku_of
from pricer.util import data_dir

PHOTOS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
PLAIN = ("nonfoil", "standard")
STAR = 3                                                       # how surely the foil star must be read to call a card foil
OTHERS = 3                                                     # printings to name in a note


def photos(paths: list[str]) -> list[Path]:
    """The photos among some files and folders, in the order of their names (page 2 before page 10)."""
    def order(p: Path):
        return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)]

    out = []
    for path in map(Path, paths):
        out += sorted((p for p in path.iterdir() if p.suffix.lower() in PHOTOS), key=order) if path.is_dir() else [path]
    return out


def finish_of(finishes: list[str], foil: bool) -> str:
    """The finish of a printing that comes closest to plain or foil."""
    return next((f for f in finishes if (f not in PLAIN) == foil), finishes[0])


def scan(con: sqlite3.Connection, files: list[Path], foil: bool = False, condition: str = "NM",
         tell: Callable[[str], None] = print) -> Iterator[dict]:
    """Every card on the photos as a line for cardlist.table_text, with its state, its lowest price in cents and a note."""
    data, unseen = pack.build(con, pack.load_fresh(data_dir() / PRINTS))
    if unseen:
        tell(f"{len(unseen):,} cards are newer than Pricer's fingerprints. Open the scan page once to learn them.")
    scanner = engine.scanner(data)
    for path in files:
        start = time.perf_counter()
        try:
            photo = engine.open_photo(path)
        except OSError:
            tell(f"{path.name}: this is not a photo that can be opened")
            continue
        cards = scanner.scan(photo)
        took, sure = time.perf_counter() - start, sum(c.state == "sure" for c in cards)
        named = sum(c.state != "unknown" for c in cards)
        tell(f"{path.name}: {len(cards)} {'place' if len(cards) == 1 else 'places'}, {named} named, {sure} sure, {took:.1f} s")
        for c in cards:
            options = [scanner.cat.describe(o.p) for o in c.options]
            if not options:
                continue
            top = options[0]
            finish = finish_of(top["finishes"], foil or c.foil >= STAR)
            line = {**{k: top[k] for k in ("game", "name", "set", "number", "edition", "variant")}, "qty": 1, "finish": finish,
                    "condition": condition, "place": f"{path.stem}, row {c.row}, pocket {c.column}", "state": c.state,
                    "low": top["low"][finish], "note": _note(c.state, options)}
            yield {**line, "sku": None if c.state == "unknown" else sku_of(con, line)}


def _note(state: str, options: list[dict]) -> str:
    if state == "sure":
        return ""
    if state == "unknown":
        return "Not recognised. Perhaps " + " or ".join(dict.fromkeys(o["name"] for o in options[:OTHERS]))
    names = dict.fromkeys(f"{o['number'] if o['game'] == 'fab' else o['set'].upper() + ' ' + o['number']}"
                          + (f" {o['edition']}" if o["edition"] not in ("", "none") else "") for o in options)
    return "Check the printing: " + " or ".join(list(names)[:OTHERS]) + (" or another" if len(names) > OTHERS else "")
