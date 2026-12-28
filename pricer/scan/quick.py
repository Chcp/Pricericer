"""Quick entry: "WTR043", "mh3 123f x2", then just "124" for the next card of that set, typed instead of photographed.

web/quick.js reads the same things on the scan page; tests/quick_cases.json holds both to the same answers.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from pricer.cardlist import Item
from pricer.labels import PITCH_COLOURS
from pricer.util import norm_name

FINISH = {"f": "foil", "foil": "foil", "r": "foil", "rf": "foil", "rainbow": "foil", "c": "cold", "cf": "cold", "cold": "cold",
          "e": "etched", "etched": "etched"}
PLAIN = ("nonfoil", "standard")
_TIMES = re.compile(r"x(\d{1,3})|(\d{1,3})x", re.I)
_FAB = re.compile(r"(?:u-)?([a-z0-9]{3})(\d{3})", re.I)
_NUMBER = re.compile(r"(?:[a-z0-9]{2,5}-)?[a-z]*\d+[a-z]?|\d+[★*]", re.I)
_NEXT = re.compile(r"\d+[a-z★*]?", re.I)
_MARKED = re.compile(r"(\d+)([frce])", re.I)                                  # "123f" is card 123 in foil, "123a" is a number


@dataclass
class Entry:
    """What was typed: a set and number, or else a name."""
    qty: int = 1
    finish: str = "plain"                                                     # plain | foil | cold | etched
    game: str = ""
    set: str = ""
    number: str = ""
    name: str = ""


def parse(text: str, known: Callable[[str, str], bool], last: tuple[str, str] | None = None) -> Entry:
    """known(game, set) says whether a set exists; last is the game and set of the card before."""
    out, words = Entry(), []
    for w in text.split():
        times = _TIMES.fullmatch(w)
        if times:
            out.qty = int(times[1] or times[2])
        else:
            words.append(w)
    if len(words) > 1 and words[-1].lower() in FINISH:
        out.finish = FINISH[words.pop().lower()]
    first, second = (*words, "", "")[:2]
    fab = _FAB.fullmatch(first)
    if fab and not second and known("fab", fab[1]):
        out.game, out.set, out.number = "fab", fab[1].lower(), first.upper()
    elif len(words) == 2 and _NUMBER.fullmatch(second) and known("mtg", first):
        out.game, out.set, out.number = "mtg", first.lower(), _marked(out, second)
    elif not second and last and _NEXT.fullmatch(first):
        out.game, out.set = last[0], last[1].lower()
        n = _marked(out, first)
        out.number = n if last[0] == "mtg" else last[1].upper() + re.sub(r"\D+$", "", n).zfill(3)
    else:
        out.name = " ".join(words)
    return out


def _marked(out: Entry, number: str) -> str:
    m = _MARKED.fullmatch(number)
    if m:
        out.finish, number = FINISH[m[2].lower()], m[1]
    return number.replace("*", "★")


@dataclass
class Printing:
    """One printing, with the SKU of every finish it exists in."""
    game: str
    name: str
    set: str
    set_name: str
    number: str
    edition: str
    variant: str
    pitch: str = ""
    skus: dict[str, str] = field(default_factory=dict)

    @property
    def title(self) -> str:
        """'Debilitate (blue)', as in the card list."""
        colour = PITCH_COLOURS.get(self.pitch)
        return f"{self.name} ({colour})" if colour else self.name

    def finish(self, want: str) -> str:
        """The finish asked for if there is one, else the closest ("plain" or "foil"), else its first."""
        if want in self.skus:
            return want
        plain = want in (*PLAIN, "plain")
        return next((f for f in self.skus if (f in PLAIN) == plain), next(iter(self.skus)))

    def item(self, entry: Entry) -> Item:
        finish = self.finish(entry.finish)
        return Item(0, self.name, entry.qty, self.name, self.set, self.number, finish, self.game, self.edition, self.variant,
                    self.skus[finish])


class Finder:
    """Looks typed cards up in the catalogue."""

    def __init__(self, con: sqlite3.Connection) -> None:
        sets = con.execute("SELECT DISTINCT game, set_code FROM printing")
        self.sets = {(r["game"], r["set_code"].lower()): r["set_code"] for r in sets}
        self.names: dict[str, str] | None = None                # compared name: name, read when a name is first typed

    def parse(self, text: str, last: tuple[str, str] | None = None) -> Entry:
        return parse(text, lambda game, code: (game, code.lower()) in self.sets, last)

    def look(self, con: sqlite3.Connection, entry: Entry, limit: int = 60) -> tuple[list[Printing], list[str]]:
        """The printings an entry means, newest first; or, for part of a name, the names it can be, the likeliest first."""
        if entry.number:
            number = entry.number if entry.game == "fab" else entry.number.lstrip("0") or "0"
            return _printings(con, "p.game = ? AND p.set_code = ? AND p.collector_number = ? COLLATE NOCASE",
                              (entry.game, self.sets.get((entry.game, entry.set), ""), number), limit), []
        want = norm_name(entry.name)
        if len(want) < 2:
            return [], []
        if self.names is None:
            self.names = {r[0]: r[1] for r in con.execute("SELECT name_norm, name FROM printing GROUP BY name_norm")}
        hits = [want] if want in self.names else [n for n in self.names if all(w in n for w in want.split())]
        if len(hits) == 1:
            return _printings(con, "p.game IN ('mtg', 'fab') AND p.name_norm = ?", (hits[0],), limit), []
        hits.sort(key=lambda n: (not n.startswith(want), len(n)))
        return [], [self.names[n] for n in hits[:12]]


def _printings(con: sqlite3.Connection, where: str, args: tuple, limit: int) -> list[Printing]:
    out: dict[tuple, Printing] = {}
    for r in con.execute(f"""SELECT p.game, p.name, p.set_code, p.collector_number, p.edition, p.variant_tags, p.pitch,
                                    k.finish, k.sku_id, s.name AS set_name
                             FROM printing p JOIN sku k ON k.printing_id = p.printing_id
                             LEFT JOIN card_set s ON s.game = p.game AND s.set_code = p.set_code
                             WHERE {where}
                             ORDER BY s.released_at DESC, p.set_code, LENGTH(p.collector_number), p.collector_number,
                                      p.rowid""", args):
        edition = "" if r["edition"] in (None, "none") else r["edition"]
        key = r["game"], r["name"], r["set_code"], r["collector_number"], edition, r["variant_tags"]
        if key not in out:
            if len(out) == limit:
                break
            out[key] = Printing(r["game"], r["name"], r["set_code"], r["set_name"] or r["set_code"], *key[3:], r["pitch"] or "")
        out[key].skus.setdefault(r["finish"], r["sku_id"])
    return list(out.values())
