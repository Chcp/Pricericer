"""Load the MTG catalogue from Scryfall bulk data ("Default Cards": every English printing).

Docs: https://scryfall.com/docs/api/bulk-data
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from pricer import db
from pricer.util import data_dir, download, fetch_json, front_face, norm_name, now_iso

BULK_INDEX = "https://api.scryfall.com/bulk-data"
SETS_URL = "https://api.scryfall.com/sets"
SKIP_LAYOUTS = {"art_series"}
SKIP_SET_TYPES = {"minigame"}


# Scryfall promo types whose name differs from our tag (see FOIL_TAGS / FRAME_TAGS in pricer/match/variants.py)
PROMO_TYPE_TAGS = {
    "silverscroll": "silverfoil",     # SOA "Silver Scroll Foil"
    "textured": "texturedfoil",       # 2X2 / ACR "Textured Foil"
    "gilded": "gildedfoil",           # SNC / SLD "Gilded Foil"
    "japanshowcase": "japanese",      # DSK / DFT "Japan Showcase" (English-language printings)
    "concept": "concept",             # "Concept Praetor"
}


def printing_tags(card: dict) -> set[str]:
    """Canonical variant tags for a Scryfall card object (see pricer/match/variants.py)."""
    tags: set[str] = set()
    frame_effects = set(card.get("frame_effects") or [])
    promo_types = set(card.get("promo_types") or [])
    if card.get("border_color") == "borderless":
        tags.add("borderless")
    if "extendedart" in frame_effects:
        tags.add("extendedart")
    if "showcase" in frame_effects:
        tags.add("showcase")
    if card.get("frame") in ("1993", "1997") and (card.get("released_at") or "") >= "2016-01-01":
        tags.add("retro")
    if card.get("full_art"):
        tags.add("fullart")
    if card.get("textless"):
        tags.add("textless")
    if card.get("lang") == "ja":
        tags.add("japanese")
    if card.get("lang") == "ph":
        tags.add("phyrexian")
    if "etched" in frame_effects:
        tags.add("etched_frame")
    for pt in promo_types:
        if pt == "serialized":
            tags.add("serialized")
        elif pt == "poster":
            tags.add("poster")
        elif pt in ("prerelease", "promopack", "bundle", "buyabox", "boosterfun", "embossed"):
            tags.add(pt)
        elif pt in PROMO_TYPE_TAGS:
            tags.add(PROMO_TYPE_TAGS[pt])
        elif pt.endswith("foil") or pt in ("stepandcompleat", "oilslick", "neonink", "doublerainbow", "invisibleink"):
            tags.add(pt)
    if card.get("promo"):
        tags.add("promo")
    return tags


def iter_bulk_file(path: Path) -> Iterator[dict]:
    """Stream cards from a Scryfall bulk file: JSON array (one card per line), JSON Lines, optionally gzipped."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        first = fh.readline()
        if first.lstrip().startswith("{"):
            fh.seek(0)
            for line in fh:
                line = line.strip().rstrip(",")
                if line:
                    yield json.loads(line)
            return
        if first.strip() not in ("[", ""):
            fh.seek(0)
            yield from json.load(fh)
            return
        for line in fh:
            line = line.strip()
            if line in ("", "]", "["):
                continue
            if line.endswith(","):
                line = line[:-1]
            yield json.loads(line)


def download_default_cards(dest_dir: Path | None = None) -> Path:
    dest_dir = dest_dir or data_dir() / "catalogue"
    index = fetch_json(BULK_INDEX)
    entry = next(e for e in index["data"] if e["type"] == "default_cards")
    # Scryfall moved bulk files to gzipped JSON Lines (jsonl_download_uri); older indexes had download_uri.
    if entry.get("download_uri"):
        dest = dest_dir / "scryfall-default-cards.json"
        download(entry["download_uri"], dest, accept="application/json")
        return dest
    dest = dest_dir / "scryfall-default-cards.jsonl.gz"
    download(entry["jsonl_download_uri"], dest)
    return dest


def download_sets(dest_dir: Path | None = None) -> Path:
    dest_dir = dest_dir or data_dir() / "catalogue"
    dest = dest_dir / "scryfall-sets.json"
    download(SETS_URL, dest, accept="application/json")
    return dest


def load_sets(con: sqlite3.Connection, sets_path: Path) -> int:
    data = json.loads(sets_path.read_text(encoding="utf-8"))
    rows = [
        ("mtg", s["code"], s["name"], norm_name(s["name"]), s.get("set_type"), s.get("parent_set_code"), s.get("released_at"))
        for s in data["data"]
    ]
    con.executemany(
        """INSERT INTO card_set (game, set_code, name, name_norm, set_type, parent_code, released_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(game, set_code) DO UPDATE SET name = excluded.name, name_norm = excluded.name_norm,
             set_type = excluded.set_type, parent_code = excluded.parent_code, released_at = excluded.released_at""",
        rows,
    )
    return len(rows)


def card_row(card: dict) -> tuple:
    name = card["name"]
    flavor = card.get("flavor_name")
    if not flavor and card.get("card_faces"):
        flavor = card["card_faces"][0].get("flavor_name")
    image = (card.get("image_uris") or {}).get("normal")
    if not image and card.get("card_faces"):
        image = (card["card_faces"][0].get("image_uris") or {}).get("normal")
    return (
        "mtg:" + card["id"],
        "mtg",
        card["set"],
        card.get("collector_number"),
        name,
        norm_name(name),
        norm_name(front_face(name)),
        flavor,
        card.get("lang", "en"),
        card.get("rarity"),
        card.get("released_at"),
        " ".join(sorted(printing_tags(card))),
        " ".join(card.get("finishes") or ["nonfoil"]),
        None,
        None,
        card.get("oracle_id"),
        str(card["tcgplayer_id"]) if card.get("tcgplayer_id") else None,
        str(card["tcgplayer_etched_id"]) if card.get("tcgplayer_etched_id") else None,
        str(card["cardmarket_id"]) if card.get("cardmarket_id") else None,
        image,
        " ".join(str(i) for i in card.get("multiverse_ids") or []) or None,
    )


PRINTING_COLS = (
    "printing_id, game, set_code, collector_number, name, name_norm, front_norm, flavor_name, lang, rarity, "
    "released_at, variant_tags, finishes, edition, pitch, oracle_id, tcgplayer_id, tcgplayer_etched_id, "
    "cardmarket_id, image_url, multiverse_ids"
)
UPSERT_PRINTING = f"""INSERT INTO printing ({PRINTING_COLS}) VALUES ({', '.join('?' * 21)})
    ON CONFLICT(printing_id) DO UPDATE SET set_code = excluded.set_code, collector_number = excluded.collector_number,
      name = excluded.name, name_norm = excluded.name_norm, front_norm = excluded.front_norm,
      flavor_name = excluded.flavor_name, lang = excluded.lang, rarity = excluded.rarity,
      released_at = excluded.released_at, variant_tags = excluded.variant_tags, finishes = excluded.finishes,
      edition = excluded.edition, pitch = excluded.pitch, oracle_id = excluded.oracle_id,
      tcgplayer_id = excluded.tcgplayer_id, tcgplayer_etched_id = excluded.tcgplayer_etched_id,
      cardmarket_id = excluded.cardmarket_id, image_url = excluded.image_url,
      multiverse_ids = excluded.multiverse_ids"""


def load_cards(con: sqlite3.Connection, cards_path: Path, sets_path: Path | None = None) -> dict:
    run_id = db.start_run(con, "catalogue", "scryfall", str(cards_path))
    n_sets = load_sets(con, sets_path) if sets_path else 0
    seen_sets: dict[str, tuple] = {}
    batch, skus, total = [], [], 0
    for card in iter_bulk_file(cards_path):
        if card.get("object") != "card" or card.get("digital") or card.get("layout") in SKIP_LAYOUTS:
            continue
        if card.get("set_type") in SKIP_SET_TYPES:
            continue
        row = card_row(card)
        batch.append(row)
        for finish in row[12].split():
            skus.append((f"{row[0]}:{finish}", row[0], "mtg", finish))
        seen_sets.setdefault(card["set"], (card.get("set_name") or card["set"], card.get("set_type"), card.get("released_at")))
        if len(batch) >= 5000:
            total += _flush(con, batch, skus)
    total += _flush(con, batch, skus)
    # Sets seen on cards but missing from the sets file (or no sets file given).
    con.executemany(
        """INSERT OR IGNORE INTO card_set (game, set_code, name, name_norm, set_type, released_at)
           VALUES ('mtg', ?, ?, ?, ?, ?)""",
        [(code, n, norm_name(n), t, r) for code, (n, t, r) in seen_sets.items()],
    )
    db.set_meta(con, "catalogue_mtg_loaded_at", now_iso())
    db.finish_run(con, run_id, rows_seen=total)
    con.commit()
    return {"printings": total, "sets": n_sets or len(seen_sets)}


def _flush(con: sqlite3.Connection, batch: list, skus: list) -> int:
    n = len(batch)
    if n:
        con.executemany(UPSERT_PRINTING, batch)
        con.executemany("INSERT OR IGNORE INTO sku (sku_id, printing_id, game, finish) VALUES (?, ?, ?, ?)", skus)
    batch.clear()
    skus.clear()
    return n


def update(con: sqlite3.Connection, cards_file: Path | None = None, sets_file: Path | None = None) -> dict:
    """Download (unless files are given) and load the Scryfall catalogue."""
    downloaded = cards_file is None
    if downloaded:
        cards_file = download_default_cards()
    if sets_file is None and downloaded:
        try:
            sets_file = download_sets()
        except Exception:  # sets are optional: names come from the cards too
            sets_file = None
    return load_cards(con, Path(cards_file), Path(sets_file) if sets_file else None)
