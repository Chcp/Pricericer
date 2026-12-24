"""Match MTG site listings to Scryfall printings.

Ladder (strongest first): Multiverse ID, set + collector number, set + flavour name, set + name + variant tags,
fuzzy name within the set. Anything below 0.8 confidence goes to the review queue.
"""

from __future__ import annotations

import difflib
import re

from pricer.match.catalogue import Catalogue
from pricer.match.result import MatchResult, unmatched
from pricer.match.scoring import choose
from pricer.match.setnames import PROMO_BUCKETS, candidates
from pricer.match.variants import (
    FOIL_TAGS,
    FRAME_TAGS,
    WEAK_TAGS,
    clean_title,
    normalize_collector_number,
    parse_variant_text,
    split_name_and_paren,
    strip_trailing_variant_words,
)
from pricer.util import norm_name

STRONG = FRAME_TAGS | FOIL_TAGS
FINISHES = {"nonfoil": "nonfoil", "foil": "foil", "etched": "etched", "foil etched": "etched", "glossy": "nonfoil",
            "normal": "nonfoil", "non foil": "nonfoil", "regular": "nonfoil"}

# Site set codes that are not Scryfall codes. Extend in the set_alias table without code changes.
BUILTIN_ALIASES = {"list": "plst", "psld": "sld"}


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
        return out or self._sets_by_store_name(set_name)

    def _sets_by_store_name(self, set_name: str | None) -> list[str]:
        """The first reading of a store's own set name that is a catalogue set."""
        for kind, value in candidates(set_name):
            if kind == "code":
                found = [value] if value in self.cat.sets else []
            else:
                found = list(self.cat.sets_by_name.get(value, []))
            if kind == "promos-of":
                found = ["p" + s for s in found if "p" + s in self.cat.sets]
            elif kind == "commander-of":
                found = [c for s in found for c in self.cat.children.get(s, [])
                         if self.cat.sets[c]["set_type"] == "commander"]
            if found:
                return found
        return []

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
              raw_variant: str | None = None, raw_collector_number: str | None = None,
              raw_multiverse_id: str | None = None) -> MatchResult:
        m = re.search(r"\s+#(\d+[a-z]?)(?=\s|$)", raw_title, re.I)     # MagicCards.com.au: "Plains #262"
        if m:
            raw_title = raw_title[:m.start()] + raw_title[m.end():]
            raw_collector_number = raw_collector_number or m.group(1)
        title, title_tags = clean_title(raw_title, raw_set_code)
        name, paren = split_name_and_paren(title)
        pv = parse_variant_text(paren)
        vv = parse_variant_text(raw_variant)
        tags = pv.tags | vv.tags | title_tags
        unknown = pv.unknown + vv.unknown
        number = normalize_collector_number(raw_collector_number or vv.collector_number or pv.collector_number)
        detail = normalize_collector_number(vv.collector_number or pv.collector_number)
        if number and detail and detail != number and detail.startswith(number):
            number = detail                  # Gameology: Collector # "410", Variant "0410d, Borderless"
        code = (raw_set_code or "").strip().lower()
        if code.startswith("pp"):          # Gameology "PPLCI" = promo pack printing of LCI
            tags.add("promopack")
        if re.search(r"\bprerelease\b", raw_set or "", re.I):   # one collector number, two stamps: 189s and 189p
            tags.add("prerelease")
        elif re.search(r"\bpromo pack\b", raw_set or "", re.I):
            tags.add("promopack")
        if code.endswith("&") or (raw_set or "").strip().endswith("&"):   # Gameology "AFR&" = AFR embossed ampersand promos
            tags.add("embossed")
        if any(re.fullmatch(r"[A-Z0-9]{3,5}", u) for u in unknown):   # The List: original set code in Variant
            list_origin = next(u for u in unknown if re.fullmatch(r"[A-Z0-9]{3,5}", u)).lower()
        else:
            list_origin = None

        finish = FINISHES.get((raw_finish or "").strip().lower(), (raw_finish or "nonfoil").strip().lower())
        if "etched" in tags:
            finish = "etched"
            tags.discard("etched")

        # 0. Multiverse ID: Wizards' own id for the printing, so it outranks set, number and name. A different card
        #    name means the store's id is wrong, which is for a person to settle.
        hit = self.cat.by_multiverse.get((raw_multiverse_id or "").strip())
        if hit:
            names = [norm_name(name), norm_name(raw_title)]
            if any(_name_agrees(names, title, p) for p in hit):
                return self._finish(hit, finish, "multiverse_id", 0.99, tags, number_used=True, flavor=True,
                                    prefer_number=number)
            return self._finish(hit, finish, "multiverse_id", 0.75, tags, number_used=True, flavor=True,
                                reason=f"Multiverse ID {raw_multiverse_id} is {hit[0].name}")

        sets = self.resolve_sets(raw_set_code, raw_set)
        if not sets and norm_name(raw_set) in PROMO_BUCKETS:
            return self._from_promos(name, number, finish, tags)
        if not sets:
            return unmatched(f"unknown set {raw_set_code!r} ({raw_set})")

        # Candidate printings by name in the resolved sets, then related sets.
        names = [norm_name(name)]
        if paren and not pv.tags and not pv.collector_number:
            names.append(norm_name(raw_title))            # real names with brackets, e.g. "B.F.M. (Big Furry Monster)"
        stripped = re.sub(r"\s+(token|emblem)$", "", names[0])
        if stripped != names[0]:
            names.append(stripped)
        # "Flavour name - Card name" (Gameology's Universes Beyond / Secret Lair alternate names)
        if " - " in name:
            left, right = name.split(" - ", 1)
            names += [norm_name(right), norm_name(left)]
            unknown = [*unknown, left]
        cands = self._by_name(sets, names)
        if not cands:                    # "Aven Courier Extended Art": the variant is written into the name
            short, words = strip_trailing_variant_words(name)
            if words:
                cands = self._by_name(sets, [norm_name(short)])
                if cands:
                    tags |= words
        if not cands:                    # the store's code and set name can disagree: SPE beside "Marvel Universe"
            by_name = [s for s in self._sets_by_store_name(raw_set) if s not in sets]
            cands = self._by_name(by_name, names)
        if not cands:
            cands = self._by_name(self.related_sets(sets), names)

        # 1. Collector number (exact, then the same number with a promo suffix: 269p, 4a, 203★, EMA-78)
        if number:
            hit = _number_hits(cands, number, finish, list_origin)
            if hit:
                # the number already names the printing: no penalty for one that has a flavour name
                return self._finish(hit, finish, "set+number", 0.97, tags, number_used=True, flavor=True,
                                    prefer_number=number)
            in_set = _number_hits([p for s in sets for p in self.cat.printings_in_set(s)], number, finish,
                                  list_origin)
            if in_set and not cands:
                if _name_agrees(names, title, in_set[0]):
                    return self._finish(in_set, finish, "set+number+name", 0.95, tags, number_used=True)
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

        # 3. Flavour name (e.g. Star Trek / Marvel alternate names), exact, then a unique partial ("Godzilla")
        if unknown:
            fl = {norm_name(u) for u in unknown}
            fl |= {norm_name(t) for t in (paren, raw_variant) if t}   # whole text: "Ken, Burning Brawler"
            fl |= {f.split(" // ")[0] for f in fl}                     # "Optimus Prime // Optimus Prime"
            flav = [p for p in cands if p.flavor_norm and p.flavor_norm in fl]
            if not flav:
                part = [p for p in cands if p.flavor_norm and any(
                    len(u) >= 4 and (p.flavor_norm.startswith(u + " ") or f" {u} " in f" {p.flavor_norm} ")
                    for u in fl)]
                if len({p.flavor_norm for p in part}) == 1:
                    flav = part
            if flav:
                return self._finish(flav, finish, "set+flavor_name", 0.92, tags, flavor=True)

        method = "set+name+variant" if tags & STRONG else "set+name"
        conf = 0.9
        reason = ""
        # Variant words we could not read (e.g. "Signed", "Klingon") may name a printing the catalogue lacks:
        # without a collector number to confirm it, picking one of several printings is only a suggestion.
        leftover = [u for u in unknown if not _ignorable_phrase(u, list_origin)]
        if leftover and not method_cap and len({p.printing_id for p in cands}) > 1:
            conf, reason = 0.75, "variant text not understood: " + ", ".join(leftover)
        if number:
            conf, reason = 0.7, f"collector number {number} not found for this name"
        if method_cap:
            method, conf, reason = method_cap
        return self._finish(cands, finish, method, conf, tags, reason=reason)

    def _from_promos(self, name: str, number: str | None, finish: str, tags: set[str]) -> MatchResult:
        """A card a store files under "Prerelease Cards", "FNM Promos" and the like: any promo set may hold it."""
        cands = [p for p in self.cat.by_front_name.get(norm_name(name), []) if p.set_code in self.cat.promo_sets]
        if not cands:
            return unmatched(f"no promo printing of {name!r}")
        hit = [p for p in cands if number and p.number_norm == number]
        if len({p.set_code for p in hit}) == 1:
            return self._finish(hit, finish, "promo+number", 0.9, tags, number_used=True, flavor=True)
        return self._finish(hit or cands, finish, "promo", 0.6, tags,
                            reason="store lists it under a general promo heading")

    def _by_name(self, sets: list[str], names: list[str]) -> list:
        """The printings in these sets under the first of the names that has any."""
        for n in names:
            found = [p for s in sets for p in self.cat.in_set(s, n)]
            if found:
                return found
        return []

    def _finish(self, cands, finish, method, conf, tags, reason="", number_used=False, flavor=False,
                prefer_number: str | None = None) -> MatchResult:
        with_finish = [p for p in cands if finish in p.finishes]
        notes = [reason] if reason else []
        if not with_finish and finish in ("foil", "etched"):
            # Stores often list an etched-only printing as "Foil" (and the reverse): the other foil finish is it.
            other = "etched" if finish == "foil" else "foil"
            alt = [p for p in cands if other in p.finishes]
            if alt:
                with_finish, finish = alt, other
                conf = min(conf, 0.9)
        if not with_finish:
            with_finish = cands
            conf = min(conf, 0.7)
            notes.append(f"catalogue has no {finish} for this printing")
        strong = tags & STRONG
        weak = tags & WEAK_TAGS
        # A foil treatment (surge, galaxy ...) on a printing that is also sold nonfoil says nothing about the
        # nonfoil copy: Scryfall tags the whole printing, e.g. commander-deck cards that are surge foil only in foil.
        ignore = FOIL_TAGS if finish == "nonfoil" else frozenset()

        def bonus(p):
            b = 0.0 if flavor else _flavor_penalty(p)
            if ignore and set(p.tags) & FOIL_TAGS:  # all else equal, a nonfoil copy is the plain printing's
                b -= 0.1
            if prefer_number and p.number_norm == prefer_number:  # exact number beats a suffixed one (323 vs 323z)
                b += 0.5
            return b

        ch = choose(with_finish, strong, weak, STRONG, bonus=bonus, ignore=ignore)
        if number_used:
            numbers = sorted({p.collector_number for p in ch.tied_printings})
            if ch.tied > 1 and (not ch.equivalent or len(numbers) > 1):
                # e.g. Cavern of Souls 410 -> 410a..410f, six neon-ink colours priced differently
                conf = min(conf, 0.7)
                notes.append(f"{ch.tied} printings share collector number ({', '.join(numbers[:6])})")
            if ch.missing & {"serialized"}:   # a serial-numbered copy is a different product at a different price
                conf = min(conf, 0.7)
                notes.append(ch.detail)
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


# Variant phrases that carry no printing information the catalogue can use.
#  - "Foil Variant" (MTG Mate, 10E-era star-numbered foils): the finish filter already picks the foil printing.
#  - "Schematic" (BRR): Scryfall does not tag the schematic printings; they are the low numbers, which the
#    tie-break on collector number already prefers.
IGNORABLE_PHRASES = {"foil variant", "schematic", "emblem"}


def _ignorable_phrase(u: str, list_origin: str | None) -> bool:
    if list_origin and u.lower() == list_origin:
        return True
    return norm_name(u) in IGNORABLE_PHRASES


_SUFFIX = re.compile(r"^(\d+)[a-z★†]$")


def _loose_number(cat_number: str | None, number: str, list_origin: str | None) -> bool:
    if not cat_number or cat_number == number:
        return False
    m = _SUFFIX.match(cat_number)
    if m and m.group(1) == number:
        return True
    if "-" in cat_number:                           # The List: "EMA-78"
        origin, _, n = cat_number.rpartition("-")
        return normalize_collector_number(n) == number and (list_origin is None or origin.lower() == list_origin)
    return False


def _number_hits(cands, number: str, finish: str, list_origin: str | None = None) -> list:
    """Printings whose collector number is the listing's, preferring an exact number and the listed finish."""
    exact = [p for p in cands if p.number_norm == number]
    loose = [p for p in cands if _loose_number(p.number_norm, number, list_origin)]
    # Both groups go to the tag comparison (a "Serial Numbered" listing for 323 is printing 323z), with the
    # exact number preferred on ties; printings without the listed finish only when nothing else fits.
    with_finish = [p for p in exact + loose if finish in p.finishes]
    return with_finish or exact or loose


def _name_agrees(names: list[str], title: str, p) -> bool:
    """Set and number found a printing under another name: accept it if the names are clearly the same card."""
    full = norm_name(title)
    for target in {p.name_norm, p.front_norm, p.flavor_norm} - {""}:
        if target in full or any(n and (n in target) and len(n) >= 6 for n in names):
            return True
        if any(difflib.SequenceMatcher(None, n, target).ratio() >= 0.85 for n in names if n):
            return True
    return False


def _flavor_penalty(p) -> float:
    """A printing with a flavour name is a different product from the plain one unless the listing named it."""
    return -2.0 if p.flavor_norm else 0.0
