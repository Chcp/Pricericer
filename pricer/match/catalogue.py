"""In-memory catalogue index used by the matchers (one per game)."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from pricer.match.variants import normalize_collector_number
from pricer.util import norm_name


@dataclass(frozen=True)
class Printing:
    printing_id: str
    set_code: str
    collector_number: str | None
    name: str
    name_norm: str
    front_norm: str
    flavor_norm: str
    lang: str
    tags: frozenset
    finishes: tuple
    edition: str | None
    tcgplayer_id: str | None
    pitch: str | None = None

    @property
    def number_norm(self) -> str | None:
        return normalize_collector_number(self.collector_number)


class Catalogue:
    def __init__(self, con: sqlite3.Connection, game: str):
        self.game = game
        self.sets: dict[str, dict] = {}
        self.sets_by_name: dict[str, list[str]] = defaultdict(list)
        self.children: dict[str, list[str]] = defaultdict(list)
        for r in con.execute("SELECT set_code, name, name_norm, parent_code, set_type FROM card_set WHERE game = ?", (game,)):
            self.sets[r["set_code"]] = dict(r)
            self.sets_by_name[r["name_norm"]].append(r["set_code"])
            if r["parent_code"]:
                self.children[r["parent_code"]].append(r["set_code"])
        self.promo_sets = {c for c, r in self.sets.items() if r["set_type"] == "promo"}
        self.by_front_name: dict[str, list[Printing]] = defaultdict(list)
        self.by_set_name: dict[tuple, list[Printing]] = defaultdict(list)
        self.by_set_number: dict[tuple, list[Printing]] = defaultdict(list)
        self.by_number: dict[str, list[Printing]] = defaultdict(list)
        self.by_name: dict[str, list[Printing]] = defaultdict(list)
        self.names_in_set: dict[str, set[str]] = defaultdict(set)
        self.by_set: dict[str, list[Printing]] = defaultdict(list)
        self.by_multiverse: dict[str, list[Printing]] = defaultdict(list)
        self.by_tcgplayer: dict[str, list[Printing]] = defaultdict(list)
        self.count = 0
        for r in con.execute(
            """SELECT printing_id, set_code, collector_number, name, name_norm, front_norm, flavor_name, lang,
                      variant_tags, finishes, edition, tcgplayer_id, pitch, multiverse_ids
               FROM printing WHERE game = ?""",
            (game,),
        ):
            p = Printing(
                r["printing_id"], r["set_code"], r["collector_number"], r["name"], r["name_norm"], r["front_norm"],
                norm_name(r["flavor_name"]), r["lang"], frozenset((r["variant_tags"] or "").split()),
                tuple((r["finishes"] or "").split()), r["edition"], r["tcgplayer_id"], r["pitch"] or None,
            )
            self.count += 1
            self.by_set_name[(p.set_code, p.name_norm)].append(p)
            if p.front_norm != p.name_norm:
                self.by_set_name[(p.set_code, p.front_norm)].append(p)
            if p.flavor_norm:
                self.by_set_name[(p.set_code, p.flavor_norm)].append(p)
            self.names_in_set[p.set_code].add(p.name_norm)
            if p.front_norm != p.name_norm:
                self.names_in_set[p.set_code].add(p.front_norm)
            if p.number_norm:
                self.by_set_number[(p.set_code, p.number_norm)].append(p)
                self.by_number[p.number_norm].append(p)
            self.by_name[p.name_norm].append(p)
            for n in {p.name_norm, p.front_norm}:
                self.by_front_name[n].append(p)
            for mv in (r["multiverse_ids"] or "").split():
                self.by_multiverse[mv].append(p)
            if p.tcgplayer_id:
                self.by_tcgplayer[p.tcgplayer_id].append(p)
            self.by_set[p.set_code].append(p)

    def __len__(self) -> int:
        return self.count

    def printings_in_set(self, set_code: str) -> list[Printing]:
        return self.by_set.get(set_code, [])

    def in_set(self, set_code: str, name_norm: str) -> list[Printing]:
        seen, out = set(), []
        for p in self.by_set_name.get((set_code, name_norm), []):
            if p.printing_id not in seen:
                seen.add(p.printing_id)
                out.append(p)
        return out
