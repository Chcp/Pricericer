"""Match MTG site listings to Scryfall printings.

Ladder (strongest first): set + collector number, set + flavour name, set + name + variant tags,
fuzzy name within the set. Anything below 0.8 confidence goes to the review queue.
"""

from __future__ import annotations

import difflib
import re

from pricer.match.catalogue import Catalogue
from pricer.match.result import MatchResult, unmatched
from pricer.match.scoring import choose
from pricer.match.variants import (
    FOIL_TAGS, FRAME_TAGS, WEAK_TAGS, normalize_collector_number, parse_variant_text, split_name_and_paren,
)
from pricer.util import norm_name

STRONG = FRAME_TAGS | FOIL_TAGS
FINISHES = {"nonfoil": "nonfoil", "foil": "foil", "etched": "etched", "foil etched": "etched", "glossy": "nonfoil",
            "normal": "nonfoil", "non foil": "nonfoil", "regular": "nonfoil"}

# Site set codes that are not Scryfall codes. Extend in the set_alias table without code changes.
BUILTIN_ALIASES = {"list": "plst"}


class MtgMatcher:
    def __init__(self, cat: Catalogue, aliases: dict[str, str] | None = None):
        self.cat = cat
        self.aliases = {k.lower(): v.lower() for k, v in (aliases or {}).items()}

    # ---- set resolution -------------------------------------------------
    def resolve_sets(self, code: str | None, set_name: str | None) -> list[str]:
        out: list[str] = []
        c = (code or "").strip().lower()
        for cand in (self.aliases.get(c), BUILTIN_ALIASES.get(c), c):
            if cand and cand in self.cat.sets and cand not in out:
                out.append(cand)
        if c.startswith("pp") and "p" + c[2:] in self.cat.sets:  # Gameology "PPTDM" = prerelease/promo pack
            out.append("p" + c[2:])
        for s in self.cat.sets_by_name.get(norm_name(set_name), []):
            if s not in out:
                out.append(s)
        return out

    def related_sets(self, sets: list[str]) -> list[str]:
        """Child and sibling sets (tokens, promos, commander decks) to try when the name is missing."""
        out = []
        for s in sets:
            parent = self.cat.sets.get(s, {}).get("parent_code")
            for r in [*self.cat.children.get(s, []), *( [parent] if parent else []),
                      *(self.cat.children.get(parent, []) if parent else []), "t" + s, "p" + s]:
                if r in self.cat.sets and r not in sets and r not in out:
                    out.append(r)
        return out

    # ---- main entry -----------------------------------------------------
    def match(self, raw_title: str, raw_set_code: str | None, raw_set: str | None, raw_finish: str | None,
              raw_variant: str | None = None, raw_collector_number: str | None = None) -> MatchResult:
        name, paren = split_name_and_paren(raw_title)
        pv = parse_variant_text(paren)
        vv = parse_variant_text(raw_variant)
        tags = pv.tags | vv.tags
        unknown = pv.unknown + vv.unknown
        number = normalize_collector_number(raw_collector_number or vv.collector_number or pv.collector_number)

        finish = FINISHES.get((raw_finish or "").strip().lower(), (raw_finish or "nonfoil").strip().lower())
        if "etched" in tags:
            finish = "etched"
            tags.discard("etched")

        sets = self.resolve_sets(raw_set_code, raw_set)
        if not sets:
            return unmatched(f"unknown set {raw_set_code!r} ({raw_set})")

        # Candidate printings by name in the resolved sets, then related sets.
        names = [norm_name(name)]
        if paren and not pv.tags and not pv.collector_number:
            names.append(norm_name(raw_title))            # real names with brackets, e.g. "B.F.M. (Big Furry Monster)"
        stripped = re.sub(r"\s+(token|emblem)$", "", names[0])
        if stripped != names[0]:
            names.append(stripped)
        cands, used_sets = self._by_name(sets, names)
        if not cands:
            cands, used_sets = self._by_name(self.related_sets(sets), names)

        # 1. Collector number
        if number:
            hit = [p for p in cands if p.number_norm == number]
            if hit:
                return self._finish(hit, finish, "set+number", 0.97, tags, number_used=True)
            in_set = [p for s in sets for p in self.cat.by_set_number.get((s, number), [])]
            if in_set and not cands:
                return self._finish(in_set, finish, "set+number", 0.75, tags,
                                    reason=f"name differs from catalogue ({in_set[0].name})")
            # number disagrees with every same-name printing: fall through to tags, capped below

        # 2. Fuzzy name inside the set
        method_cap = None
        if not cands:
            pool = sorted({n for s in sets for n in self.cat.names_in_set.get(s, ())})
            close = difflib.get_close_matches(names[0], pool, n=2, cutoff=0.86)
            if close:
                cands = [p for s in sets for p in self.cat.in_set(s, close[0])]
                method_cap = ("fuzzy", 0.65, f"closest name {close[0]!r}")
        if not cands:
            return unmatched(f"no card named {name!r} in {'/'.join(sets)}")

        # 3. Flavour name (e.g. Star Trek / Marvel alternate names)
        if unknown:
            fl = {norm_name(u) for u in unknown}
            flav = [p for p in cands if p.flavor_norm and p.flavor_norm in fl]
            if flav:
                return self._finish(flav, finish, "set+flavor_name", 0.92, tags, flavor=True)

        method = "set+name+variant" if tags & STRONG else "set+name"
        conf = 0.9
        reason = ""
        if number:
            conf, reason = 0.7, f"collector number {number} not found for this name"
        if method_cap:
            method, conf, reason = method_cap
        return self._finish(cands, finish, method, conf, tags, reason=reason)

    def _by_name(self, sets: list[str], names: list[str]):
        for n in names:
            found = [p for s in sets for p in self.cat.in_set(s, n)]
            if found:
                return found, sets
        return [], sets

    def _finish(self, cands, finish, method, conf, tags, reason="", number_used=False, flavor=False) -> MatchResult:
        with_finish = [p for p in cands if finish in p.finishes]
        notes = [reason] if reason else []
        if not with_finish:
            with_finish = cands
            conf = min(conf, 0.7)
            notes.append(f"catalogue has no {finish} for this printing")
        strong = tags & STRONG
        weak = tags & WEAK_TAGS
        ch = choose(with_finish, strong, weak, STRONG, bonus=None if flavor else _flavor_penalty)
        if number_used:
            if ch.tied > 1 and not ch.equivalent:
                conf = min(conf, 0.7)
                notes.append(f"{ch.tied} printings share collector number")
        elif not ch.perfect:
            conf = min(conf, 0.7)
            notes.append(ch.detail)
        elif ch.tied > 1:
            if ch.equivalent:
                conf = min(conf, 0.8)
                method += f":first-of-{ch.tied}"
            else:
                conf = min(conf, 0.5)
                notes.append(f"{ch.tied} printings fit equally")
        return MatchResult(ch.printing.printing_id, finish, method, conf, "; ".join(n for n in notes if n), len(cands))


def _flavor_penalty(p) -> float:
    """A printing with a flavour name is a different product from the plain one unless the listing named it."""
    return -2.0 if p.flavor_norm else 0.0
