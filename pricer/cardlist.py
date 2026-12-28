"""Price a pasted card list: the lowest sale price and the highest buylist price for every card on it.

These are read, and told apart by themselves:

Moxfield text   1 Sol Ring (CMM) 703 *F*      (*F* foil, *E* etched; set, number and marks are optional)
FaB deck list   3x Sink Below (red)           (as Fabrary copies it; a card id such as (WTR215) may follow)
Pricer list     a table with a heading row, comma or tab separated, columns in any order:
                Qty,Game,Name,Set,Number,Finish,Edition,Variant,SKU

A Pricer list needs a name, a set and number, or a SKU on each row; everything else is optional and columns it does
not know are ignored. What `to_rows` writes is itself a Pricer list, so a priced list can be pasted back later.
Moxfield's collection CSV reads as a table too.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import sqlite3
from dataclasses import dataclass, field, replace

from pricer.labels import PITCH_COLOURS
from pricer.match.fab import CARD_ID, STRONG as FAB_TAGS, clean_name, parse_text
from pricer.match.variants import FOIL_TAGS, FRAME_TAGS, normalize_collector_number, phrase_tags
from pricer.search import CONDITION_LABEL, apply_offers, empty_offers, is_live_bid, offer_rows
from pricer.util import norm_name

MOXFIELD, FAB_DECK, TABLE = "Moxfield list", "FaB deck list", "Pricer list"

# --------------------------------------------------------------------------- reading the text


@dataclass
class Item:
    """One card as the list gives it."""
    line: int
    raw: str
    qty: int = 1
    name: str = ""
    set: str = ""
    number: str = ""
    finish: str = "plain"      # plain | foil | etched | rainbow | cold | gold_cold | any
    game: str = ""             # mtg | fab | '' = look in both
    edition: str = ""          # fab: alpha | first | unlimited
    variant: str = ""
    sku: str = ""


@dataclass
class CardList:
    format: str
    items: list[Item] = field(default_factory=list)

    @property
    def games(self) -> tuple[str, str]:
        """Where to look first for a card whose game is not given: about 200 names are cards in both games."""
        fab = sum(i.game == "fab" or bool(_COLOUR.search(i.name)) for i in self.items)
        return ("fab", "mtg") if self.format == FAB_DECK or fab * 2 > len(self.items) else ("mtg", "fab")


HEADINGS = {"deck", "main", "mainboard", "main deck", "maindeck", "sideboard", "commander", "commanders", "companion",
            "companions", "maybeboard", "considering", "tokens", "attractions", "stickers", "planes", "schemes",
            "contraptions", "signature spells", "about",
            "arena cards", "deck cards", "hero", "heroes", "weapon", "weapons", "equipment", "inventory"}
_COUNTED_HEADING = re.compile(r"^[A-Za-z][A-Za-z &/'-]* \(\d+\)$")                 # "Creatures (24)"
_QTY = re.compile(r"^(?:(\d+)\s*[xX]?|\((\d+)\))\s+(.+)$")                       # "3 ", "3x " or "(3) "
_COLOUR = re.compile(r"\((red|yellow|blue)\)", re.I)
_FAB_CARDS = re.compile(r"^(?:hero|weapons?|equipment):\s*(.+)$", re.I)              # Fabrary's own heading lines
_FAB_OTHER = re.compile(r"^(?:(?:name|format|class|deck build)\b.*:|made with .*fabrary|see the full deck)", re.I)
_MARK = re.compile(r"\*([A-Za-z]+)\*")                                              # *F* foil, *E* etched, *A* altered ...
_SET_NUMBER = re.compile(r"^(.+)\s+[(\[]([A-Za-z0-9_]{2,6})[)\]](?:\s+(\S+))?$")

COLUMNS = {
    "qty": ("qty", "quantity", "count", "amount"),
    "name": ("name", "card", "card name"),
    "set": ("set", "set code"),
    "number": ("number", "collector number", "collector #", "card number", "#"),
    "finish": ("finish", "foil", "foiling"),
    "edition": ("edition",),
    "variant": ("variant", "printing", "treatment"),
    "game": ("game",),
    "sku": ("sku",),
}
_FIELD = {heading: key for key, names in COLUMNS.items() for heading in names}


def parse(text: str) -> CardList:
    text = text.lstrip("\ufeff")
    table = _parse_table(text)
    return table if table is not None else _parse_moxfield(text)


def _parse_moxfield(text: str) -> CardList:
    out = CardList(MOXFIELD)
    previous = ""
    for n, raw in enumerate(text.splitlines(), 1):
        line = " ".join(raw.split())
        after, previous = previous, line.lower()
        bare = line.lower().rstrip(":")
        if bare in ("arena cards", "deck cards") or _FAB_OTHER.match(line) or _FAB_CARDS.match(line):
            out.format = FAB_DECK
        if (not line or line.startswith(("//", "#")) or bare in HEADINGS or _COUNTED_HEADING.match(line.rstrip(":"))
                or _FAB_OTHER.match(line) or (after == "about" and bare.startswith("name "))):
            continue
        m = _FAB_CARDS.match(line)
        if m:
            names = [m.group(1)] if bare.startswith("hero") else m.group(1).split(", ")
            out.items += [Item(n, name, name=name, game="fab") for name in names]
            continue
        item = _text_line(n, line)
        if item.qty:
            out.items.append(item)
    if out.format == MOXFIELD and out.games[0] == "fab":
        out.format = FAB_DECK
    return out


def _text_line(n: int, line: str) -> Item:
    item = Item(n, line)
    rest = re.split(r"\s#", line, maxsplit=1)[0]                                    # tags: "#Ramp #!Staple"
    marks = {m.upper() for m in _MARK.findall(rest)}
    item.finish = "etched" if "E" in marks else "foil" if "F" in marks else "plain"
    rest = " ".join(_MARK.sub(" ", rest).split())
    m = _QTY.match(rest)
    if m:
        item.qty, rest = int(m.group(1) or m.group(2)), m.group(3)
    m = _SET_NUMBER.match(rest)
    if m and m.group(2).lower() not in ("red", "yellow", "blue", "marvel"):
        item.name, item.set, item.number = m.group(1), m.group(2), m.group(3) or ""
    else:
        item.name = rest
    return _fab_id(item)


def _fab_id(item: Item) -> Item:
    """A FaB card id (ROS254) says the game, and people write it where the set or the number goes."""
    for text in (item.number, item.set):
        if CARD_ID.fullmatch(text.upper()) and not text.isdigit():
            item.number, item.game = text.upper(), "fab"
            if item.set.upper() == item.number:
                item.set = ""
            break
    return item


def _parse_table(text: str) -> CardList | None:
    """The list as a table, or None if its first line is not a heading row."""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    delimiter = next((d for d in "\t,;|" if d in head), None)
    if delimiter is None:
        return None
    rows = csv.reader(io.StringIO(text), delimiter=delimiter)
    keys: list[str | None] = []
    out = CardList(TABLE)
    for cells in rows:
        cells = [c.strip() for c in cells]
        if not any(cells):
            continue
        if not keys:
            keys = [_FIELD.get(c.lower()) for c in cells]
            if len(set(keys) - {None}) < 2 or not {"name", "number", "sku"} & set(keys):
                return None
            continue
        row = {}
        for key, cell in zip(keys, cells):
            if key and cell:
                row.setdefault(key, cell)
        if "set" not in keys and row.get("edition") and not _is_edition(row["edition"]):
            row["set"] = row.pop("edition")                        # Moxfield calls the set code "Edition"
        if not row or norm_name(row.get("name")) == "total" and len(row) <= 2:
            continue
        qty = re.sub(r"\.0+$", "", row.get("qty", "1"))
        item = Item(rows.line_num, " ".join(c for c in cells if c), int(qty) if qty.isdigit() else 1,
                    _unquote(row.get("name", "")), row.get("set", ""), row.get("number", ""), _finish(row.get("finish")),
                    _game(row.get("game")), row.get("edition", ""), row.get("variant", ""), row.get("sku", ""))
        if item.qty:
            out.items.append(_fab_id(item))
    return out if keys else None


def _is_edition(text: str) -> bool:
    return parse_text(text)["edition"] is not None or text.lower() in ("first", "1st", "none")


def _unquote(name: str) -> str:
    return name[1:] if name.startswith("'") else name               # see _cell


def _game(text: str | None) -> str:
    t = norm_name(text)
    return "fab" if t in ("fab", "flesh and blood") else "mtg" if t in ("mtg", "magic", "magic the gathering") else ""


def _finish(text: str | None) -> str:
    t = (text or "").lower().replace("-", " ").replace("_", " ").strip()
    if t == "any":
        return "any"
    if "etched" in t:
        return "etched"
    fab = parse_text(t)["finish"] or {"cold": "cold", "gold cold": "gold_cold"}.get(t)
    if fab:
        return "plain" if fab == "standard" else fab
    return "foil" if t in ("yes", "true", "y") or ("foil" in t and not t.startswith("non")) else "plain"


# --------------------------------------------------------------------------- which printings a line means

FINISH_SETS = {
    "plain": {"nonfoil", "standard"}, "foil": {"foil", "rainbow", "cold", "gold_cold"}, "etched": {"etched"},
    "rainbow": {"rainbow"}, "cold": {"cold"}, "gold_cold": {"gold_cold"},
}
# Printings nobody means when they only write a card's name: gold-bordered decks, oversized cards, tokens.
NOT_THE_CARD = {"memorabilia", "token", "minigame", "vanguard"}

_SKUS = """SELECT k.sku_id, k.finish, p.printing_id, p.game, p.set_code, p.collector_number, p.name, p.name_norm,
                  p.variant_tags, p.edition, p.pitch, p.oracle_id, p.tcgplayer_id, s.set_type,
                  s.name AS set_name
           FROM printing p JOIN sku k ON k.printing_id = p.printing_id
           LEFT JOIN card_set s ON s.game = p.game AND s.set_code = p.set_code WHERE """


def _product(r: sqlite3.Row) -> tuple:
    """What a store sells as one thing. fab-cube has two rows for the two faces of a Marvel; stores sell one card."""
    if r["game"] == "fab" and r["tcgplayer_id"]:
        return r["collector_number"], r["finish"], r["edition"], r["tcgplayer_id"]
    return (r["sku_id"],)


@dataclass
class Found:
    skus: list[sqlite3.Row]                                 # every SKU the line can mean
    notes: list[str] = field(default_factory=list)          # what about the line could not be followed
    foils: list[sqlite3.Row] = field(default_factory=list)  # for a name with no printing or mark: the same card in foil

    @property
    def exact(self) -> bool:
        """One printing in one finish, and the one the line asked for."""
        return self.products == 1 and not self.notes

    @property
    def products(self) -> int:
        return len({_product(r) for r in self.skus})


def resolve(con: sqlite3.Connection, item: Item, any_printing: bool = False, games=("mtg", "fab")) -> Found:
    found = _resolve(con, item, games)
    if any_printing and found.skus and len({r["oracle_id"] for r in found.skus}) == 1:
        first = found.skus[0]
        same = [r for r in con.execute(_SKUS + "p.game = ? AND p.name_norm = ?", (first["game"], first["name_norm"]))
                if r["oracle_id"] == first["oracle_id"]]
        finish = item.finish
        if item.sku:
            finish = "plain" if first["finish"] in FINISH_SETS["plain"] else first["finish"]
        same = _real_cards(same)
        found = Found(*_with_finish(same, finish))
        found.foils = _foils(same, found.skus, finish)
    return found


def _resolve(con, item: Item, games) -> Found:
    if item.sku:
        rows = con.execute(_SKUS + "k.sku_id = ?", (item.sku,)).fetchall()
        if rows and rows[0]["game"] == "fab":                         # both faces, as the store may be matched to either
            rows += [r for r in _by_number(con, "fab", set(), rows[0]["collector_number"])
                     if _product(r) == _product(rows[0]) and r["sku_id"] != rows[0]["sku_id"]]
        if rows:
            return Found(rows)
    sets = {g: _set_codes(con, g, item.set) for g in games if item.game in ("", g)}
    for game in sorted(sets, key=lambda g: not sets[g]):              # the game that has the set first
        rows, set_in_name = _by_name(con, game, item, bool(sets[game]))
        if not rows and not item.name and item.number:
            rows = _by_number(con, game, sets[game], item.number)
        if not rows:
            continue
        want = item
        if game == "fab":                                             # "Sink Below (red) (Rainbow Foil)"
            said = " ".join(re.findall(r"\(([^)]*)\)", item.name))
            info = parse_text(f"({said})", said, item.variant)
            want = replace(item, variant=f"{item.variant} {said}".strip())
            if item.finish == "plain" and info["finish"] not in (None, "standard"):
                want.finish = info["finish"]
            if info["pitch"]:
                rows = [r for r in rows if r["pitch"] == info["pitch"]] or rows
        rows, notes = _narrow(rows, want, sets[game], given_set=bool(item.set) and not set_in_name)
        every_finish = rows
        rows, more = _with_finish(rows, want.finish)
        notes += more
        foils = [] if item.set and not set_in_name or item.number else _foils(every_finish, rows, want.finish)
        if len({r["oracle_id"] for r in rows}) > 1:
            notes.append("red, yellow or blue is not stated" if game == "fab" else "several cards have this name")
        elif not item.game and not item.number and not sets[game] and not _COLOUR.search(item.name):
            other = "fab" if game == "mtg" else "mtg"
            if con.execute("SELECT 1 FROM printing WHERE game = ? AND name_norm = ?", (other, rows[0]["name_norm"])).fetchone():
                notes.append(f"read as {_GAME_NAME[game]}; {_GAME_NAME[other]} has a card with this name too")
        return Found(rows, notes, foils)
    return Found([], ["not recognised"])


_GAME_NAME = {"mtg": "MTG", "fab": "FaB"}


def _set_codes(con, game: str, text: str) -> set[str]:
    if not text:
        return set()
    return {r[0] for r in con.execute("SELECT set_code FROM card_set WHERE game = ? AND (set_code = ? OR name_norm = ?)",
                                      (game, text.lower() if game == "mtg" else text.upper(), norm_name(text)))}


def _by_name(con, game: str, item: Item, known_set: bool) -> tuple[list[sqlite3.Row], bool]:
    """Printings with the line's name, and whether its (set) turned out to be part of the name."""
    names = [(item.name, False)]
    if item.set and not known_set:
        names.insert(0, (f"{item.name} ({item.set})", True))          # Hazmat Suit (Used)
    if game == "fab":
        names.append((clean_name(item.name), False))
    names.append((item.name.replace("/", " / "), False))              # Fire/Ice, but only if "Dash I/O" is not a name itself
    for name, set_in_name in names:
        full = norm_name(re.sub(r"\s+/\s+", " // ", name))           # Moxfield writes "Fire / Ice"
        if not full:
            continue
        rows = con.execute(_SKUS + "p.game = ? AND p.name_norm = ?", (game, full)).fetchall()
        # only the front of a two-faced card was written
        rows = rows or con.execute(_SKUS + "p.game = ? AND p.front_norm = ?", (game, full.split(" // ")[0])).fetchall()
        if rows:
            return rows, set_in_name
    return [], False


def _by_number(con, game: str, sets: set[str], number: str) -> list[sqlite3.Row]:
    if game == "fab":
        return con.execute(_SKUS + "p.game = 'fab' AND p.collector_number = ?", (number.upper(),)).fetchall()
    want = normalize_collector_number(number)
    return [r for s in sets for r in con.execute(_SKUS + "p.game = 'mtg' AND p.set_code = ?", (s,))
            if normalize_collector_number(r["collector_number"]) == want]


def _narrow(rows, item: Item, sets: set[str], given_set: bool) -> tuple[list[sqlite3.Row], list[str]]:
    """Follow the set, number, edition and variant as far as the catalogue has them."""
    notes = []
    in_set = [r for r in rows if r["set_code"] in sets]
    if in_set:
        rows = in_set
    elif given_set:
        notes.append(f"no {item.set.upper()} printing found, so any printing")
    if item.number and (in_set or not given_set):
        want = normalize_collector_number(item.number)
        hits = [r for r in rows if normalize_collector_number(r["collector_number"]) == want]
        if hits:
            rows = _plain_unless_said(hits, item)
        else:
            notes.append(f"no #{item.number} found, so any number")
    elif not in_set:
        rows = _real_cards(rows)
    if rows[0]["game"] == "fab":
        given = {"first": "first", "1st": "first"}.get(item.edition.lower())
        edition = given or parse_text(item.edition, item.variant)["edition"]
        if edition:
            rows = ([r for r in rows if r["edition"] == edition]
                    or [r for r in rows if edition == "first" and r["edition"] == "alpha"] or rows)
    want_tags = _variant_tags(item, rows[0]["game"])
    if want_tags:
        rows = [r for r in rows if want_tags <= set(r["variant_tags"].split())] or rows
    return rows, notes


def _variant_tags(item: Item, game: str) -> set[str]:
    words = set(re.split(r"[\s,]+", item.variant.lower()))
    if game == "fab":
        return (words | parse_text(item.variant)["tags"]) & FAB_TAGS
    return (words | phrase_tags(item.variant)[0]) & (FRAME_TAGS | FOIL_TAGS)


def _plain_unless_said(rows, item: Item):
    """FaB prints a card's regular and extended art versions under one number: without a variant, the regular one."""
    if rows[0]["game"] != "fab" or _variant_tags(item, "fab"):
        return rows
    wanted = _with_finish(rows, item.finish)[0]
    return [r for r in wanted if not FAB_TAGS & set(r["variant_tags"].split())] or wanted


def _real_cards(rows):
    return [r for r in rows if r["set_type"] not in NOT_THE_CARD] or rows


def _with_finish(rows, finish: str) -> tuple[list[sqlite3.Row], list[str]]:
    if finish == "any":
        return rows, []
    hits = [r for r in rows if r["finish"] in FINISH_SETS[finish]]
    if hits:
        return hits, []
    have = sorted({r["finish"] for r in rows})
    # an unmarked card that only exists in foil is no surprise; a foil that does not exist is
    return rows, [] if finish == "plain" else [f"no {finish.replace('_', ' ')} found, so {' or '.join(have)}"]


def _foils(rows, plain, finish: str) -> list[sqlite3.Row]:
    chosen = {r["sku_id"] for r in plain}
    return [r for r in rows if r["sku_id"] not in chosen] if finish == "plain" else []


# --------------------------------------------------------------------------- prices


@dataclass
class Offer:
    price: float
    qty: int | None            # stock, or how many the store will buy; None = not stated
    site: str
    store: str
    sku: sqlite3.Row
    condition: str = "NM"
    url: str | None = None
    credit: float | None = None
    seen: str = ""

    @property
    def printing(self) -> str:
        return f"{self.sku['set_code'].upper()} #{self.sku['collector_number']}" if self.sku["game"] == "mtg" \
            else str(self.sku["collector_number"])


@dataclass
class Line:
    """A list line with its prices. `buy` and `sell` say how many copies go to which offer, best price first."""
    item: Item
    found: Found
    asks: list[Offer] = field(default_factory=list)
    bids: list[Offer] = field(default_factory=list)
    buy: list[tuple[Offer, int]] = field(default_factory=list)
    sell: list[tuple[Offer, int]] = field(default_factory=list)

    @property
    def skus(self) -> list[sqlite3.Row]:
        return self.found.skus

    @property
    def exact(self) -> bool:
        """The line names one printing in one finish, so a bid for it is a bid for the user's own card."""
        return self.found.exact

    @property
    def ask(self) -> Offer | None:
        return self.asks[0] if self.asks else None

    @property
    def bid(self) -> Offer | None:
        return self.bids[0] if self.bids else None

    @property
    def shown(self) -> sqlite3.Row | None:
        """The printing to show for the line: its own, else the one that is cheapest."""
        if self.exact and not self.foil_ask:
            return self.skus[0]
        priced = self.ask or self.bid
        return priced.sku if priced else None

    @property
    def foil_ask(self) -> bool:
        """Nobody has the plain card for sale, so the sale price is for a foil."""
        return bool(self.ask) and self.ask.sku["sku_id"] not in {r["sku_id"] for r in self.skus}

    @property
    def name(self) -> str:
        return self.skus[0]["name"] if self.skus else self.item.raw

    @property
    def bid_share(self) -> float | None:
        """The best bid as a share of the lowest sale price, for the same printing."""
        return self.bid.price / self.ask.price if (
            self.exact and self.ask and self.bid and not self.foil_ask) else None

    def notes(self) -> str:
        out = list(self.found.notes)
        if self.skus and not self.exact:
            if self.found.products > 1:
                out.append(f"any of {self.found.products} printings")
            if self.bid:
                out.append(f"bid is for {self.bid.printing} {self.bid.sku['finish']}")
        if self.foil_ask:
            out.append(f"only foil is for sale: {self.ask.printing} {self.ask.sku['finish'].replace('_', ' ')}")
        if self.ask and len(self.buy) > 1:
            out.append("buy " + ", ".join(f"{n} at {o.store} {o.price:,.2f}" for o, n in self.buy))
        short = self.item.qty - sum(n for _o, n in self.buy)
        if self.ask and short:
            out.append(f"{short} more not for sale")
        wanted = sum(n for _o, n in self.sell)
        if self.exact and self.bid and wanted < self.item.qty:
            out.append(f"stores want {wanted} of {self.item.qty}")
        return "; ".join(out)


def price_list(con: sqlite3.Connection, cards: CardList, any_printing: bool = False) -> list[Line]:
    """Every line of the list with its lowest sale price and highest cash bid.

    Near mint copies come first; a line with none falls back to the cheapest played or ungraded copy. Only AUD
    prices from stores count, not overseas market anchors. Copies a store has or wants are used up as the list goes
    on, so two lines for one card do not both take a store's last copy.
    """
    lines = [Line(item, resolve(con, item, any_printing, cards.games)) for item in cards.items]
    skus = {r["sku_id"]: r for line in lines for r in line.skus + line.found.foils}
    anchors = {r[0] for r in con.execute("SELECT site_id FROM site WHERE is_market_anchor = 1")}
    asks: dict[str, list[Offer]] = {}
    bids: dict[str, list[Offer]] = {}
    for sku_id, rows in offer_rows(con, list(skus)).items():
        d = empty_offers()
        apply_offers(d, rows)
        for site, sides in d["sites"].items():
            if site in anchors:
                continue
            common = dict(site=site, store=d["site_names"][site], sku=skus[sku_id], seen=d["seen"][site])
            for side, book in (("sell", asks), ("buy_cash", bids)):
                offer = sides.get(side)
                if not offer or not is_live_bid(offer) or offer[2] != "AUD" or offer[0] <= 0:
                    continue
                o = Offer(offer[0], offer[1], **common)
                if side == "sell":
                    o.condition, o.url = d["conditions"][site], d["urls"].get(site)
                elif is_live_bid(sides.get("buy_credit", (None, 0, ""))):
                    o.credit = sides["buy_credit"][0]
                book.setdefault(sku_id, []).append(o)
    left: dict[int, int] = {}
    for line in lines:
        ids = [r["sku_id"] for r in line.skus]
        line.asks = _cheapest_first(asks, ids) or _cheapest_first(asks, [r["sku_id"] for r in line.found.foils])
        line.bids = sorted((o for i in ids for o in bids.get(i, [])), key=lambda o: (-o.price, o.store))
        line.buy = _fill(line.asks, line.item.qty, left)
        if line.exact:
            line.sell = _fill(line.bids, line.item.qty, left)
    return lines


def _cheapest_first(asks: dict[str, list[Offer]], ids: list[str]) -> list[Offer]:
    return sorted((o for i in ids for o in asks.get(i, [])), key=lambda o: (o.condition != "NM", o.price, o.store))


def _fill(offers: list[Offer], qty: int, left: dict[int, int]) -> list[tuple[Offer, int]]:
    out = []
    for o in offers:
        if not qty:
            break
        n = qty if o.qty is None else min(qty, left.get(id(o), o.qty))
        if n:
            out.append((o, n))
            qty -= n
            if o.qty is not None:
                left[id(o)] = left.get(id(o), o.qty) - n
    return out


# --------------------------------------------------------------------------- summary and output


@dataclass
class Summary:
    cards: int
    lines: int
    buy_total: float
    buy_cards: int
    sell_total: float
    sell_cards: int
    buy_stores: list[tuple[str, int, float, str]]      # store, cards, AUD, date its prices were last read; most cards first
    sell_stores: list[tuple[str, int, float, str]]
    not_for_sale: list[Line]
    unsure: list[Line]                                 # bids that depend on which printing the user has
    unknown: list[Line]


def summarise(lines: list[Line]) -> Summary:
    def stores(side):
        by: dict[str, list] = {}
        for line in lines:
            for o, n in getattr(line, side):
                s = by.setdefault(o.store, [0, 0.0, ""])
                s[0] += n
                s[1] += n * o.price
                s[2] = max(s[2], o.seen[:10])
        return sorted(((k, *v) for k, v in by.items()), key=lambda s: (-s[1], -s[2], s[0]))

    buy, sell = stores("buy"), stores("sell")
    return Summary(
        cards=sum(x.item.qty for x in lines), lines=len(lines),
        buy_total=sum(s[2] for s in buy), buy_cards=sum(s[1] for s in buy),
        sell_total=sum(s[2] for s in sell), sell_cards=sum(s[1] for s in sell), buy_stores=buy, sell_stores=sell,
        not_for_sale=[x for x in lines if x.skus and not x.asks],
        unsure=[x for x in lines if x.bids and not x.exact],
        unknown=[x for x in lines if not x.skus],
    )


def summary_text(fmt: str, lines: list[Line]) -> str:
    """The summary as plain text. Lines in capitals are headings."""
    s = summarise(lines)
    if not lines:
        return "No cards found in that text."
    out = [f"{_count(s.cards, 'card')} on {_count(s.lines, 'line')}, read as a {fmt}", "",
           f"LOWEST SALE PRICES      A${s.buy_total:>10,.2f}   {s.buy_cards:,} of {s.cards:,} cards are for sale",
           f"HIGHEST BUYLIST PRICES  A${s.sell_total:>10,.2f}   {s.sell_cards:,} of {s.cards:,} cards are wanted, cash"]
    if s.unsure:
        out.append(f"Not counted: bids on {_count(len(s.unsure), 'line')} where the list does not say which printing you have")
    for heading, some in (("NOT RECOGNISED", s.unknown), ("NOT FOR SALE", s.not_for_sale)):
        if some:
            out += ["", f"{heading}  {_count(len(some), 'line')}"]
            out += [f"  line {x.item.line}: {x.item.raw if some is s.unknown else x.name}" for x in some]
    for heading, stores in (("WHERE TO BUY", s.buy_stores), ("WHERE TO SELL", s.sell_stores)):
        if stores:
            out += ["", heading]
            out += [f"  {name:<24}{_count(n, 'card'):>9} {total:>10,.2f}   prices from {_day(seen)}"
                    for name, n, total, seen in stores]
    return "\n".join(out)


def _count(n: int, what: str) -> str:
    return f"{n:,} {what}{'' if n == 1 else 's'}"


def _day(iso: str) -> str:
    return f"{dt.date.fromisoformat(iso):%d %b}".lstrip("0")


OUTPUT_HEADINGS = ["Qty", "Game", "Name", "Set", "Number", "Finish", "Edition", "Variant", "SKU",
                   "Lowest sale (AUD)", "Sale store", "Sale condition", "Sale printing", "Sale total (AUD)", "Sale link",
                   "Best cash bid (AUD)", "Bid store", "Bid printing", "Bid total (AUD)", "Credit at that store (AUD)",
                   "Bid % of sale", "Note"]


def to_rows(lines: list[Line]) -> list[list]:
    """Heading row and one row per line. The first nine columns are the card as a Pricer list gives it."""
    out: list[list] = [OUTPUT_HEADINGS]
    for x in lines:
        i, a, b = x.item, x.ask, x.bid
        if x.exact:
            k = x.skus[0]
            edition = "" if k["edition"] in (None, "none") else k["edition"]
            card = [k["game"].upper(), k["name"], k["set_code"].upper(), k["collector_number"], k["finish"], edition,
                    k["variant_tags"], k["sku_id"]]
        else:
            card = [(x.skus[0]["game"] if x.skus else i.game).upper(), _full_name(x), i.set.upper(), i.number,
                    "" if i.finish == "plain" else i.finish, i.edition, i.variant, ""]
        bought, sold = sum(n * o.price for o, n in x.buy), sum(n * o.price for o, n in x.sell)
        out.append([_cell(v) for v in [
            i.qty, *card,
            *([_money(a.price), a.store, CONDITION_LABEL.get(a.condition, a.condition), f"{a.printing} {a.sku['finish']}",
               _money(bought), a.url or ""] if a else [""] * 6),
            *([_money(b.price), b.store, f"{b.printing} {b.sku['finish']}", _money(sold) if x.exact else "",
               _money(b.credit)] if b else [""] * 5),
            "" if x.bid_share is None else f"{x.bid_share:.0%}", x.notes()]])
    return out


def _full_name(x: Line) -> str:
    """The name to read the line back by: with the colour, if that is what narrowed a FaB card down."""
    if not x.skus:
        return x.item.name or x.item.raw
    k, cards = x.skus[0], {r["oracle_id"] for r in x.skus}
    colour = PITCH_COLOURS.get(k["pitch"] or "")
    return f"{k['name']} ({colour})" if k["game"] == "fab" and colour and len(cards) == 1 else k["name"]


def _money(v: float | None) -> str:
    return "" if v is None else f"{v:.2f}"


def _cell(v):
    """Excel would run text that starts like a formula, such as the card "+2 Mace"."""
    return f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v


def to_text(lines: list[Line], delimiter: str = ",") -> str:
    buf = io.StringIO()
    csv.writer(buf, delimiter=delimiter, lineterminator="\n").writerows(to_rows(lines))
    return buf.getvalue()


def table_text(cards: list[dict]) -> str:
    """Cards known by their SKU as a Pricer list. The columns after the SKU are for the reader; `parse` passes them by."""
    extra = [k for k in ("condition", "place", "offer", "note") if any(c.get(k) for c in cards)]
    buf = io.StringIO()
    rows = csv.writer(buf, lineterminator="\n")
    rows.writerow([*OUTPUT_HEADINGS[:9], *(k.capitalize() for k in extra)])
    for c in cards:
        rows.writerow([_cell(v) for v in (c["qty"], c["game"].upper(), c["name"], c["set"].upper(), c["number"], c["finish"],
                                          c["edition"], c["variant"], c["sku"], *(c.get(k) or "" for k in extra))])
    return buf.getvalue()


def write_csv(lines: list[Line], path) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:     # the mark tells Excel it is UTF-8
        fh.write(to_text(lines).replace("\n", "\r\n"))
