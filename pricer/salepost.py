"""A priced card list as a post to paste into Facebook, a forum or a chat.

    FOR SALE: 4 cards, prices in AUD

    FOIL - BORDERLESS (1 card, $80.86)
    1x Atraxa, Praetors' Voice - Double Masters #190 - $80.86

    NON-FOIL (3 cards, $7.50)
    3x Beast Within - Time Spiral Remastered #190 - $2.50 each

    TOTAL: 4 cards, $88.36

Plain text only: these places show no tables, and their letters differ in width, so nothing is lined up with spaces.
Every price is the lowest store sale price of the card. The post says only what is known about the user's copy: where
the list leaves the set or the edition open, so does the post, and `SalePost.notes` tells the user.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pricer.cardlist import Line, _count
from pricer.match.variants import FOIL_TAGS

FACEBOOK_LIMIT = 63_206             # characters in one post

GAMES = {"mtg": "MAGIC: THE GATHERING", "fab": "FLESH AND BLOOD"}
# Foils first, as buyers look for them first.
FINISHES = {"foil": "Foil", "etched": "Etched foil", "cold": "Cold foil", "gold_cold": "Gold cold foil",
            "rainbow": "Rainbow foil", "nonfoil": "Non-foil", "standard": "Non-foil"}
EDITIONS = {"alpha": "Alpha", "first": "1st Edition", "unlimited": "Unlimited"}
COLOURS = {"1": "red", "2": "yellow", "3": "blue"}
TREATMENTS = {
    "serialized": "Serialized", "borderless": "Borderless", "showcase": "Showcase", "extendedart": "Extended art",
    "fullart": "Full art", "retro": "Retro frame", "japanese": "Japanese", "phyrexian": "Phyrexian", "poster": "Poster",
    "concept": "Concept", "textless": "Textless", "etched_frame": "Etched frame",
    "marvel": "Marvel", "alt_art": "Alternate art", "alt_border": "Alternate border", "alt_text": "Alternate text",
    "stepandcompleat": "Step-and-compleat foil", "oilslick": "Oil slick foil", "neonink": "Neon ink",
    "doublerainbow": "Double rainbow foil", "invisibleink": "Invisible ink", "chocobotrackfoil": "Chocobo track foil",
    "firstplacefoil": "First place foil",
}
TREATMENTS |= {t: f"{t.removesuffix('foil').capitalize()} foil" for t in sorted(FOIL_TAGS) if t not in TREATMENTS}


@dataclass
class SalePost:
    text: str
    notes: list[str] = field(default_factory=list)      # what the user should look at before posting


@dataclass
class _Entry:
    game: str
    finish: str
    treatment: str
    label: str
    price: float | None
    qty: int

    @property
    def total(self) -> float:
        return round((self.price or 0) * self.qty, 2)


def sale_post(lines: list[Line]) -> SalePost:
    known = [x for x in lines if x.skus and x.item.qty]
    merged: dict[tuple, _Entry] = {}                    # the same card on two lines is one line in the post
    for x in known:
        e = _entry(x)
        same = merged.setdefault((e.game, e.finish, e.treatment, e.label, e.price), e)
        if same is not e:
            same.qty += e.qty
    entries = list(merged.values())
    if not entries:
        return SalePost("", ["No recognised cards to sell."])

    groups: dict[tuple, list[_Entry]] = {}
    for e in entries:
        groups.setdefault((e.game, e.finish, e.treatment), []).append(e)
    games, finishes, treatments = list(GAMES), list(FINISHES), list(TREATMENTS.values())

    def place(key):
        game, finish, treatment = key
        return games.index(game), finishes.index(finish), [treatments.index(t) for t in treatment.split(", ") if t]

    out = [f"FOR SALE: {_count(sum(e.qty for e in entries), 'card')}, prices in AUD"]
    both, last = len({e.game for e in entries}) > 1, None
    for key in sorted(groups, key=place):
        game, finish, treatment = key
        if both and game != last:
            out += ["", f"=== {GAMES[game]} ==="]
            last = game
        some = sorted(groups[key], key=lambda e: e.label.lower())
        heading = FINISHES[finish] + (f" - {treatment}" if treatment else "")
        out += ["", f"{heading.upper()} ({_sum(some)})"]
        out += [f"{e.qty}x {e.label} - " + ("ask for price" if e.price is None else
                                            f"${e.price:,.2f}" + (" each" if e.qty > 1 else "")) for e in some]
    out += ["", f"TOTAL: {_sum(entries)}"]
    unpriced = sum(e.qty for e in entries if e.price is None)
    if unpriced:
        out[-1] += f" (not counting {_count(unpriced, 'card')} without a price)"
    text = "\n".join(out)
    return SalePost(text, _notes(lines, known, unpriced, text))


def _sum(entries: list[_Entry]) -> str:
    cards = _count(sum(e.qty for e in entries), "card")
    return cards if all(e.price is None for e in entries) else f"{cards}, ${sum(e.total for e in entries):,.2f}"


def _entry(x: Line) -> _Entry:
    def common(column: str):
        """What every printing the line can mean agrees on, else nothing."""
        values = {r[column] for r in x.skus}
        return values.pop() if len(values) == 1 else None

    game = x.skus[0]["game"]
    # A price for a foil says nothing about the plain card on the list.
    ask = None if x.foil_ask else x.ask
    finish = common("finish") or (ask.sku["finish"] if ask else x.skus[0]["finish"])
    name = x.skus[0]["name"]
    colour = COLOURS.get(common("pitch") or "")
    if game == "fab" and colour:
        name += f" ({colour})"
    number = common("collector_number")
    if game == "mtg":
        where = " ".join(p for p in (common("set_name") or (common("set_code") or "").upper(),
                                     f"#{number}" if number and common("set_code") else "") if p)
    else:
        where = " ".join(p for p in (number, EDITIONS.get(common("edition") or "")) if p)
    return _Entry(game, finish, _treatment(x, game, finish), f"{name} - {where}" if where else name,
                  ask.price if ask else None, x.item.qty)


def _treatment(x: Line, game: str, finish: str) -> str:
    tags = set.intersection(*(set(r["variant_tags"].split()) for r in x.skus))
    if "marvel" in tags:                                # its art always is full or alternate
        tags = {"marvel"}
    if finish == "nonfoil":                             # the catalogue marks both finishes of a surge foil printing
        tags -= FOIL_TAGS
    if finish == "etched":
        tags -= {"etched_frame"}
    return ", ".join(label for tag, label in TREATMENTS.items() if tag in tags)


def _notes(lines: list[Line], known: list[Line], unpriced: int, text: str) -> list[str]:
    out = []
    unknown = sum(not x.skus for x in lines)
    if unknown:
        out.append(f"{_count(unknown, 'line')} not recognised and left out.")
    # Set, number or edition left open: the price is the cheapest one's, which may be far below the user's own.
    loose = sum(not x.exact and bool(x.ask) and not x.foil_ask for x in known)
    if loose:
        out.append(f"{_count(loose, 'line')} without an exact printing or edition: priced as the cheapest one. "
                   "See NOTE in the table.")
    if unpriced:
        out.append(f"{_count(unpriced, 'card')} not for sale in any store: they say \"ask for price\".")
    played = sum(bool(x.ask) and not x.foil_ask and x.ask.condition != "NM" for x in known)
    if played:
        out.append(f"{_count(played, 'price')} from a played or ungraded copy, as no store has a near mint one.")
    if len(text) > FACEBOOK_LIMIT:
        out.append(f"{len(text):,} characters, and Facebook takes {FACEBOOK_LIMIT:,} in one post: split it in two.")
    return out
