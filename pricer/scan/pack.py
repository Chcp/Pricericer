"""The catalogue and today's prices in one small file for the scanner: 126,000 printings in about 1 MB.

A Flesh and Blood card is a row per finish in the database; here a printing is one row with the finishes it exists in,
as in Magic. Prices follow the card list's rules (search.headline): Australian dollars, near mint first, no overseas
references, nothing sold out.
"""

from __future__ import annotations

import base64
import datetime as dt
import gzip
import sqlite3
import zlib
from array import array
from functools import lru_cache
from importlib import resources
from pathlib import Path

from pricer.labels import EDITIONS, PITCH_COLOURS, variant_label
from pricer.scan import blob
from pricer.search import CONDITION_ORDER

VERSION = 4                                       # kept on disk between starts, so a new layout needs a new number
FINISHES = ("nonfoil", "foil", "etched", "standard", "rainbow", "cold", "gold_cold")       # the order web/data.js knows
RARITIES = " CURMSTFLPVB"                                                                  # the letters printed on cards
LETTER = {"common": "C", "uncommon": "U", "rare": "R", "mythic": "M", "majestic": "M", "special": "S", "bonus": "S",
          "super_rare": "S", "token": "T", "fabled": "F", "legendary": "L", "promo": "P", "marvel": "V", "basic": "B"}
PITCH = {p: i for i, p in enumerate(PITCH_COLOURS, 1)}         # what the top of a card tells: its strip (0 is none)
WHITE, OTHER = 4, 5                                            # or its border
NO_PICTURE, NEW_CARD = -1, 1                                   # a card newer than the picture list has the current layout


@lru_cache(maxsize=1)
def _picture_file() -> bytes:
    return resources.files("pricer.scan").joinpath("data/pictures.tsv.gz").read_bytes()


@lru_cache(maxsize=1)
def pictures() -> tuple[int, dict[tuple[str, str, str], tuple[int, int, int, str, bool, int]]]:
    """How many fingerprints there are, and every known printing's (fingerprint, line, total, printed set code, white border,
    fingerprint of its own).

    Magic printings are found by set and number, Flesh and Blood ones by the name of their picture file. Printings with the
    same art that look the same (name, layout, frame, border, showcase and the like) share a fingerprint. Those too old to
    carry a number, and those whose picture is still far from the shared one, have one of their own besides. A blank cell in
    the file repeats the one above it, "+" is the next fingerprint, "=" the next one after that, for this printing alone,
    and "-" stands for no set.
    """
    out, last, top = {}, ["", "", "0", "0", "", "0"], -1
    for row in gzip.decompress(_picture_file()).decode("utf-8").splitlines():
        game, set_code, number, art, *rest = row.split("\t")
        last = [new or old for new, old in zip((game, set_code, *rest), last)]
        top += art[0] == "+"
        shared, own = top if art[0] == "+" else int(art.rstrip("=")), NO_PICTURE
        if art[-1] == "=":
            top += 1
            own = top
        out[last[0], last[1], number] = (shared, int(last[2]), int(last[3]), last[4], last[5] == "1", own)
    return top + 1, out


def picture_name(url: str | None) -> str:
    """'WTR043-RF' from the address of a Flesh and Blood picture."""
    return (url or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]


def load_fresh(path: Path) -> dict[tuple[str, str, str], bytes]:
    """Fingerprints the scan page made for cards newer than the ones that came with Pricer."""
    out = {}
    if path.exists():
        for row in path.read_text(encoding="utf-8").splitlines():
            game, set_code, number, text = row.split("\t")
            out[game, set_code, number] = base64.b64decode(text)
    return out


def add_fresh(path: Path, prints: dict[tuple[str, str, str], bytes]) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        for key, data in prints.items():
            fh.write("\t".join((*key, base64.b64encode(data).decode("ascii"))) + "\n")


def stamp(con: sqlite3.Connection, fresh: int = 0) -> str:
    """Changes when the prices, the catalogue, the matches or the fingerprints do. The same stamp needs no new file."""
    run = con.execute("SELECT MAX(run_id), MAX(finished_at) FROM scrape_run").fetchone()
    row = con.execute("SELECT (SELECT MAX(rowid) FROM printing), (SELECT MAX(matched_at) FROM listing_match)").fetchone()
    return f"{VERSION} {zlib.crc32(_picture_file()):08x} {run[0]} {run[1]} {row[0]} {row[1]} {fresh}"


def build(con: sqlite3.Connection, fresh: dict[tuple[str, str, str], bytes] | None = None) -> tuple[bytes, dict]:
    """The file, and the printings that have a picture but no fingerprint yet: {(game, set, number): address}."""
    arts, known = pictures()
    fresh, unseen = fresh or {}, {}
    order = {key: arts + i for i, key in enumerate(fresh)}
    prices = _prices(con)
    sets = {(r["game"], r["set_code"]): r for r in con.execute(
        "SELECT game, set_code, name, parent_code, substr(released_at, 1, 4) AS year FROM card_set")}
    names, codes, editions, variants = _Index(), _Index(), _Index(), _Index()
    heads: list[dict] = []
    col = {k: array(t) for k, t in (("name", "I"), ("set", "H"), ("art", "i"), ("line", "B"), ("finishes", "B"), ("edition", "B"),
                                    ("variant", "H"), ("rarity", "B"), ("top", "B"), ("total", "H"), ("code", "H"),
                                    ("low", "I"), ("next", "I"), ("bid", "I"), ("stores", "B"),
                                    ("owner", "I"), ("owned", "I"))}      # the printings with a picture of their own, and that
    numbers: list[str] = []
    for card in _printings(con):
        first = card[0]
        game, set_code, number = first["game"], first["set_code"], first["collector_number"] or ""
        if not heads or (heads[-1]["game"], heads[-1]["code"]) != (game, set_code):
            s = sets.get((game, set_code))
            heads.append({"game": game, "code": set_code, "name": s["name"] if s else set_code.upper(),
                          "year": int(s["year"] or 0) if s else 0, "start": len(numbers)})
        parent = sets[game, set_code]["parent_code"] if (game, set_code) in sets else None
        new = (NO_PICTURE, NEW_CARD if game == "mtg" else 4, 0, parent if parent and set_code.startswith("p") else set_code,
               False, NO_PICTURE)
        keys = [(game, set_code, number)] if game == "mtg" else [(game, "-", picture_name(r["image_url"])) for r in card]
        art, line, total, code, white, own = next((known[k] for k in keys if k in known), new)
        if art < 0:
            art = next((order[k] for k in keys if k in order), NO_PICTURE)
            if art < 0 and first["image_url"]:
                unseen[keys[0]] = first["image_url"]
        by_finish = {FINISHES.index(r["finish"]): r["sku_id"] for r in reversed(card) if r["finish"] in FINISHES}
        for r in card:                                          # both faces of a Marvel: take the one the stores are matched to
            if r["finish"] in FINISHES and r["sku_id"] in prices:
                by_finish[FINISHES.index(r["finish"])] = r["sku_id"]
        if own >= 0:
            col["owner"].append(len(numbers))
            col["owned"].append(own)
        numbers.append(number)
        for key, value in (("name", names[first["name"]]), ("set", len(heads) - 1), ("art", art), ("line", line),
                           ("finishes", sum(1 << i for i in by_finish)), ("edition", editions[first["edition"] or ""]),
                           ("variant", variants[first["variant_tags"]]),
                           ("rarity", RARITIES.index(LETTER.get(first["rarity"], " "))),
                           ("top", PITCH.get(first["pitch"], 0) if game == "fab" else WHITE if white else OTHER),
                           ("total", total), ("code", codes[code or set_code])):
            col[key].append(value)
        for i in sorted(by_finish):
            for key, value in zip(("low", "next", "bid", "stores"), prices.get(by_finish[i], (0, 0, 0, 0))):
                col[key].append(value)
        heads[-1]["end"] = len(numbers)
    dates = con.execute("SELECT MAX(finished_at) FROM scrape_run WHERE kind != 'catalogue'").fetchone()[0]
    head = {"version": VERSION, "made": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}", "prices": (dates or "")[:10],
            "arts": arts + len(fresh), "unseen": len(unseen), "sets": heads,
            "codes": codes.items, "editions": editions.items, "editionNames": [EDITIONS.get(e, "") for e in editions.items],
            "variants": variants.items, "variantNames": [variant_label(v, "") for v in variants.items],
            "colours": ["", *PITCH_COLOURS.values(), "", ""]}
    prints = array("b", b"".join(fresh.values()))
    return blob.dump(head, {"names": names.items, "number": numbers, "fresh": prints, **col}), unseen


class _Index(dict):
    """Gives every new text the next number."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[str] = []

    def __missing__(self, text: str) -> int:
        self[text] = len(self.items)
        self.items.append(text)
        return self[text]


def _printings(con: sqlite3.Connection):
    """The rows of one printing at a time, a row per finish, in the order of game, set and number."""
    rows = con.execute("""SELECT p.printing_id, p.game, p.set_code, p.collector_number, p.name, p.edition, p.variant_tags,
                                 p.rarity, p.pitch, p.image_url, k.sku_id, k.finish
                          FROM printing p JOIN sku k ON k.printing_id = p.printing_id
                          ORDER BY p.game, p.set_code, p.collector_number, p.name, p.edition, p.variant_tags, p.rowid""")
    card, last = [], None
    for r in rows:
        key = r["printing_id"] if r["game"] == "mtg" else (r["collector_number"], r["name"], r["edition"], r["variant_tags"])
        if key != last and card:
            yield card
            card = []
        card.append(r)
        last = key
    if card:
        yield card


def _prices(con: sqlite3.Connection) -> dict[str, tuple[int, int, int, int]]:
    """For each SKU the lowest and next-lowest sale price and the best cash bid in cents, and how many stores sell it."""
    asks: dict[str, dict[str, tuple]] = {}
    bids: dict[str, int] = {}
    worst = len(CONDITION_ORDER)
    order = {c: i for i, c in enumerate(CONDITION_ORDER)}
    for sku, site, web, side, condition, price in con.execute(
        """SELECT m.sku_id, l.site_id, l.site_key LIKE 'shopify:%' OR l.site_key LIKE 'web:%', o.side, o.condition, o.price
           FROM (SELECT MAX(obs_id) AS id FROM observation GROUP BY listing_id, side, condition, language) latest
           JOIN observation o ON o.obs_id = latest.id
           JOIN listing_match m ON m.listing_id = o.listing_id AND m.status = 'matched'
           JOIN listing l ON l.listing_id = o.listing_id
           JOIN site s ON s.site_id = l.site_id AND s.is_market_anchor = 0
           WHERE o.currency = 'AUD' AND o.price > 0 AND (o.qty IS NULL OR o.qty != 0)
             AND (o.side = 'sell' OR (o.side = 'buy_cash' AND o.condition = 'NM'))"""):
        cents = round(price * 100)
        if side == "buy_cash":
            bids[sku] = max(cents, bids.get(sku, 0))
            continue
        rank = (order.get(condition, worst), not web, cents)
        sites = asks.setdefault(sku, {})
        if site not in sites or rank < sites[site]:
            sites[site] = rank
    out = {}
    for sku in asks.keys() | bids.keys():
        best = sorted((r[0] != order["NM"], r[2]) for r in asks.get(sku, {}).values())
        out[sku] = (best[0][1] if best else 0, best[1][1] if len(best) > 1 else 0, bids.get(sku, 0), min(len(best), 255))
    return out
