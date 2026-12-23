"""Load the Flesh and Blood catalogue from the fab-cube dataset.

https://github.com/the-fab-cube/flesh-and-blood-cards (json/english/card.json and set.json)
Each fab-cube printing has a permanent unique_id and already includes edition and foiling,
so one FaB printing = one SKU.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pricer import db
from pricer.catalog.scryfall import UPSERT_PRINTING
from pricer.util import data_dir, download, norm_name, now_iso

BASE = "https://raw.githubusercontent.com/the-fab-cube/flesh-and-blood-cards/develop/json/english/"

FOILING = {"S": "standard", "R": "rainbow", "C": "cold", "G": "gold_cold"}
EDITION = {"A": "alpha", "F": "first", "U": "unlimited", "N": "none"}
ART = {"EA": "extendedart", "FA": "fullart", "AA": "alt_art", "AB": "alt_border", "AT": "alt_text", "HS": "half_size"}
RARITY = {"C": "common", "R": "rare", "S": "super_rare", "M": "majestic", "L": "legendary", "F": "fabled",
          "T": "token", "V": "marvel", "P": "promo", "B": "basic"}
PITCH = {"1": "red", "2": "yellow", "3": "blue"}


def download_files(dest_dir: Path | None = None) -> tuple[Path, Path]:
    dest_dir = dest_dir or data_dir() / "catalogue" / "fab"
    cards = download(BASE + "card.json", dest_dir / "card.json")
    sets = download(BASE + "set.json", dest_dir / "set.json")
    return cards, sets


def printing_tags(printing: dict) -> set[str]:
    tags = {ART[a] for a in printing.get("art_variations") or [] if a in ART}
    if printing.get("rarity") == "V":
        tags.add("marvel")
    return tags


def load(con: sqlite3.Connection, cards_path: Path, sets_path: Path) -> dict:
    run_id = db.start_run(con, "catalogue", "fab-cube", str(cards_path))
    sets = json.loads(Path(sets_path).read_text(encoding="utf-8"))
    set_rows = []
    for s in sets:
        dates = [p.get("initial_release_date") for p in s.get("printings", []) if p.get("initial_release_date")]
        set_rows.append(("fab", s["id"], s["name"], norm_name(s["name"]), None, None, (min(dates)[:10] if dates else None)))
    con.executemany(
        """INSERT INTO card_set (game, set_code, name, name_norm, set_type, parent_code, released_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(game, set_code) DO UPDATE SET name = excluded.name, name_norm = excluded.name_norm,
             released_at = excluded.released_at""",
        set_rows,
    )
    cards = json.loads(Path(cards_path).read_text(encoding="utf-8"))
    rows, skus = [], []
    for card in cards:
        name = card["name"]
        pitch = str(card.get("pitch") or "")
        for p in card.get("printings", []):
            pid = "fab:" + p["unique_id"]
            finish = FOILING.get(p.get("foiling"), "standard")
            rows.append((
                pid, "fab", p.get("set_id"), p.get("id"), name, norm_name(name), norm_name(name), None, "en",
                RARITY.get(p.get("rarity"), p.get("rarity")), None,
                " ".join(sorted(printing_tags(p))), finish, EDITION.get(p.get("edition"), p.get("edition")), pitch,
                card.get("unique_id"), p.get("tcgplayer_product_id"), None, None, p.get("image_url"), None,
            ))
            skus.append((pid, pid, "fab", finish))
    con.executemany(UPSERT_PRINTING, rows)
    con.executemany("INSERT OR IGNORE INTO sku (sku_id, printing_id, game, finish) VALUES (?, ?, ?, ?)", skus)
    db.set_meta(con, "catalogue_fab_loaded_at", now_iso())
    db.finish_run(con, run_id, rows_seen=len(rows))
    con.commit()
    return {"printings": len(rows), "cards": len(cards), "sets": len(set_rows)}


def update(con: sqlite3.Connection, cards_file: Path | None = None, sets_file: Path | None = None) -> dict:
    if cards_file is None or sets_file is None:
        cards_file, sets_file = download_files()
    return load(con, Path(cards_file), Path(sets_file))
