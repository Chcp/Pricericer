"""Load the Flesh and Blood catalogue from the fab-cube dataset.

https://github.com/the-fab-cube/flesh-and-blood-cards (json/english/card.json and set.json)
Each fab-cube printing has a permanent unique_id and already includes edition and foiling,
so one FaB printing = one SKU.

New sets reach the finished list (branch develop) weeks after the stores sell them. Until then they are read from
the draft of the coming release: DRAFT names its branch, which has everything develop has under the same unique_ids.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pricer import db
from pricer.catalog.scryfall import UPSERT_PRINTING
from pricer.util import data_dir, download, norm_name, now_iso

BASE = "https://raw.githubusercontent.com/the-fab-cube/flesh-and-blood-cards/{branch}/json/english/"
DRAFT = "outbreak"          # when it is merged and deleted, the next release's branch goes here; None = no draft

FOILING = {"S": "standard", "R": "rainbow", "C": "cold", "G": "gold_cold"}
EDITION = {"A": "alpha", "F": "first", "U": "unlimited", "N": "none"}
ART = {"EA": "extendedart", "FA": "fullart", "AA": "alt_art", "AB": "alt_border", "AT": "alt_text", "HS": "half_size"}
RARITY = {"C": "common", "R": "rare", "S": "super_rare", "M": "majestic", "L": "legendary", "F": "fabled",
          "T": "token", "V": "marvel", "P": "promo", "B": "basic"}
PITCH = {"1": "red", "2": "yellow", "3": "blue"}


def download_files(dest_dir: Path | None = None) -> tuple[Path, Path]:
    dest_dir = dest_dir or data_dir() / "catalogue" / "fab"
    base = BASE.format(branch="develop")
    cards = download(base + "card.json", dest_dir / "card.json")
    sets = download(base + "set.json", dest_dir / "set.json")
    return cards, sets


def download_draft(dest_dir: Path | None = None) -> tuple[Path, Path] | None:
    """The draft's files, or None if it cannot be had, e.g. because the release is finished and its branch gone."""
    if not DRAFT:
        return None
    dest_dir = dest_dir or data_dir() / "catalogue" / "fab"
    base = BASE.format(branch=DRAFT)
    try:
        files = (download(base + "card.json", dest_dir / "draft-card.json"),
                 download(base + "set.json", dest_dir / "draft-set.json"))
        for f in files:
            if not isinstance(_read(f), list):
                return None
        return files
    except (OSError, ValueError):
        return None


def _read(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def printing_tags(printing: dict) -> set[str]:
    tags = {ART[a] for a in printing.get("art_variations") or [] if a in ART}
    if printing.get("rarity") == "V":
        tags.add("marvel")
    return tags


def _set_row(s: dict) -> tuple:
    dates = [p.get("initial_release_date") for p in s.get("printings", []) if p.get("initial_release_date")]
    return ("fab", s["id"], s["name"], norm_name(s["name"]), None, None, (min(dates)[:10] if dates else None))


def _printing_rows(cards: list[dict]) -> dict[str, tuple]:
    rows = {}
    for card in cards:
        name = card["name"]
        pitch = str(card.get("pitch") or "")
        for p in card.get("printings", []):
            pid = "fab:" + p["unique_id"]
            rows[pid] = (
                pid, "fab", p.get("set_id"), p.get("id"), name, norm_name(name), norm_name(name), None, "en",
                RARITY.get(p.get("rarity"), p.get("rarity")), None,
                " ".join(sorted(printing_tags(p))), FOILING.get(p.get("foiling"), "standard"),
                EDITION.get(p.get("edition"), p.get("edition")), pitch,
                card.get("unique_id"), p.get("tcgplayer_product_id"), None, None, p.get("image_url"), None,
            )
    return rows


def load(con: sqlite3.Connection, cards_path: Path, sets_path: Path, draft: tuple[Path, Path] | None = None) -> dict:
    """Load the finished list, and from the draft only the sets and printings the finished list does not have."""
    run_id = db.start_run(con, "catalogue", "fab-cube", str(cards_path))
    sets = {s["id"]: _set_row(s) for s in _read(sets_path)}
    cards = _read(cards_path)
    rows = _printing_rows(cards)
    finished = {(row[3], row[11], row[12], row[13]) for row in rows.values()}       # number, tags, foiling, edition
    drafts: set[str] = set()
    if draft:
        try:
            draft_rows = _printing_rows(_read(draft[0]))
            draft_sets = {s["id"]: _set_row(s) for s in _read(draft[1])}
        except (KeyError, TypeError, AttributeError):       # a draft can be half written
            draft = None
        else:
            drafts = draft_rows.keys() - rows.keys()
            rows = {**draft_rows, **rows}
            sets = {**draft_sets, **sets}
    con.executemany(
        """INSERT INTO card_set (game, set_code, name, name_norm, set_type, parent_code, released_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(game, set_code) DO UPDATE SET name = excluded.name, name_norm = excluded.name_norm,
             released_at = excluded.released_at""",
        list(sets.values()),
    )
    con.executemany(UPSERT_PRINTING, list(rows.values()))
    con.executemany("INSERT OR IGNORE INTO sku (sku_id, printing_id, game, finish) VALUES (?, ?, 'fab', ?)",
                    [(pid, pid, row[12]) for pid, row in rows.items()])

    # Draft printings that were withdrawn, or came out under another id. Without a draft to compare with, only those
    # the finished list now has in the same number, art and foiling are known to be replaced.
    earlier = set(json.loads(db.get_meta(con, "catalogue_fab_drafts") or "[]"))
    kept = set()
    for pid in earlier - rows.keys():
        old = con.execute("SELECT collector_number, variant_tags, finishes, edition FROM printing "
                          "WHERE printing_id = ?", (pid,)).fetchone()
        if old and not ((draft or tuple(old) in finished) and _remove(con, pid)):
            kept.add(pid)
    db.set_meta(con, "catalogue_fab_drafts", json.dumps(sorted(drafts | kept)))
    db.set_meta(con, "catalogue_fab_loaded_at", now_iso())
    db.finish_run(con, run_id, rows_seen=len(rows))
    con.commit()
    return {"printings": len(rows), "cards": len({r[15] for r in rows.values()}), "sets": len(sets), "draft": len(drafts)}


def _remove(con: sqlite3.Connection, pid: str) -> bool:
    """Remove a printing, so its listings are matched again. One that a person chose or owns stays."""
    if con.execute("SELECT 1 FROM listing_match WHERE sku_id = ? AND reviewed = 1", (pid,)).fetchone() or \
            con.execute("SELECT 1 FROM my_inventory WHERE sku_id = ?", (pid,)).fetchone():
        return False
    for table, column in (("listing_match", "sku_id"), ("sku", "sku_id"), ("printing", "printing_id")):
        con.execute(f"DELETE FROM {table} WHERE {column} = ?", (pid,))
    return True


def update(con: sqlite3.Connection, cards_file: Path | None = None, sets_file: Path | None = None) -> dict:
    draft = None
    if cards_file is None or sets_file is None:
        cards_file, sets_file = download_files()
        draft = download_draft()
    return load(con, Path(cards_file), Path(sets_file), draft)
