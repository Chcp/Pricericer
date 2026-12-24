"""Match Flesh and Blood listings to fab-cube printings.

The FaB card id (e.g. ROS254) plus foiling, edition and art variation pins down a printing.
Sites write these in many ways: "Spinal Crush (1st Edition Normal)", "Durendal Marvel (Cold Foil)",
"Kabuto of Imperial Authority (Extended Art) (Cold Foil)".
"""

from __future__ import annotations

import difflib
import re

from pricer.match.catalogue import Catalogue
from pricer.match.result import MATCHED_AT, MatchResult, unmatched
from pricer.match.scoring import choose
from pricer.util import norm_name

STRONG = {"marvel", "extendedart", "fullart", "alt_art", "alt_border", "alt_text"}
CARD_ID = re.compile(r"\b([A-Z0-9]{3}[0-9]{3})\b")

FINISH_WORDS = [
    ("gold cold foil", "gold_cold"), ("gold foil", "gold_cold"), ("cold foil", "cold"),
    ("rainbow foil", "rainbow"), ("rainbow", "rainbow"), ("normal", "standard"), ("standard", "standard"),
    ("non foil", "standard"), ("nonfoil", "standard"),
]
EDITION_WORDS = [("1st edition", "first"), ("first edition", "first"), ("unlimited", "unlimited"), ("alpha", "alpha")]
TAG_WORDS = [("extended art", "extendedart"), ("marvel", "marvel"), ("full art", "fullart"),
             ("alternate art", "alt_art"), ("alt art", "alt_art"), ("alternate border", "alt_border")]
PITCH_WORDS = {"red": "1", "yellow": "2", "blue": "3", "1": "1", "2": "2", "3": "3"}


def parse_text(*texts: str | None) -> dict:
    blob = " ".join(t for t in texts if t).lower().replace("-", " ")
    out = {"finish": None, "edition": None, "tags": set(), "pitch": None}
    for word, val in FINISH_WORDS:
        if word in blob:
            out["finish"] = val
            break
    for word, val in EDITION_WORDS:
        if word in blob:
            out["edition"] = val
            break
    for word, val in TAG_WORDS:
        if word in blob:
            out["tags"].add(val)
    m = re.search(r"\((red|yellow|blue)\)|\bpitch ([123])\b", blob)
    if m:
        out["pitch"] = PITCH_WORDS[m.group(1) or m.group(2)]
    return out


def swapped(a: str, b: str) -> bool:
    """True if two neighbouring characters changed places, as stores type them: ASP019 for APS019."""
    diff = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return (len(a) == len(b) and len(diff) == 2 and diff[1] == diff[0] + 1
            and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])


def clean_name(title: str) -> str:
    t = re.sub(r"\([^)]*\)", " ", title)
    t = CARD_ID.sub(" ", t)
    t = re.sub(r"\b(marvel|extended art|1st edition|unlimited edition|unlimited|rainbow foil|cold foil|normal)\b",
               " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -")


def _same_card(p, listed_number: str | None, title: str, faces: set[str]) -> bool:
    """Do the listing's own number and name agree with the printing? The catalogue has a few product ids on the wrong card."""
    names = {p.name_norm, *p.name_norm.split(" // ")}
    faces = faces | {norm_name(re.sub(r"\s+-\s+[A-Z]{3} ?\d{3}$", "", title))}               # "... - FAB 163"
    own = (p.collector_number or "").upper()
    numbers = CARD_ID.findall(f"{listed_number or ''} {title}".upper())
    if numbers and own not in numbers:
        # TCGplayer has another set code for some starter decks: ARA005 for AUA005
        return bool(faces & names) and own[-3:] in {n[-3:] for n in numbers}
    return any(difflib.SequenceMatcher(None, a, b).ratio() >= 0.85 or a.startswith(b + " ") or b.startswith(a + " ")
               for a in faces if a for b in names)                                          # "Vynnset" for "Vynnset, Iron Maiden"


class FabMatcher:
    def __init__(self, cat: Catalogue):
        self.cat = cat

    def _by_tcgplayer(self, product: str, finish: str, info: dict):
        """The one printing fab-cube gives this TCGplayer product, finish and edition, or None if it is not one."""
        cands = [p for p in self.cat.by_tcgplayer.get(product, []) if finish in p.finishes]
        edition = info["edition"]
        if edition == "first" and not any(p.edition == "first" for p in cands):
            edition = "alpha"                       # what the first two sets call their first print run
        if edition and any(p.edition != "none" for p in cands):
            cands = [p for p in cands if p.edition == edition]
        if len(cands) > 1:
            cands = [p for p in cands if set(p.tags) & STRONG == info["tags"] & STRONG]
        return cands[0] if len(cands) == 1 else None

    def match(self, raw_title: str, raw_set_code: str | None = None, raw_set: str | None = None,
              raw_finish: str | None = None, raw_variant: str | None = None,
              raw_collector_number: str | None = None, card_name: str | None = None,
              tcgplayer_id: str | None = None) -> MatchResult:
        info = parse_text(raw_finish, raw_variant, raw_title)
        finish = info["finish"] or "standard"
        number = None
        for src in (raw_collector_number, raw_set_code, raw_title):
            m = CARD_ID.search((src or "").upper())
            if m:
                number = m.group(1)
                break
        name_norm = norm_name(card_name or clean_name(raw_title))

        method, conf, reason = "set+number", 0.95, ""
        cands = self.cat.by_number.get(number.lower(), []) if number else []
        faces = {norm_name(f) for f in re.split(r"\s*//\s*", card_name or clean_name(raw_title))} | {name_norm}
        faces.add(norm_name(re.sub(r"[()]", " ", raw_title)))       # a card called "Deep Blue" is not a blue "Deep"
        exact = self._by_tcgplayer(tcgplayer_id, finish, info) if tcgplayer_id else None
        if exact and _same_card(exact, raw_collector_number, raw_title, faces):
            return MatchResult(exact.printing_id, finish, "tcgplayer_id", 0.99, "", 1)
        if cands and name_norm and not any(faces & {p.name_norm, *p.name_norm.split(" // ")} for p in cands):
            reason = f"name differs from catalogue ({cands[0].name})"
            conf = 0.75
        if not cands:
            method, conf = "name", 0.85
            cands = list(self.cat.by_name.get(name_norm, []))
            if not cands and name_norm:
                close = difflib.get_close_matches(name_norm, list(self.cat.by_name), n=1, cutoff=0.88)
                if close:
                    cands = list(self.cat.by_name[close[0]])
                    method, conf, reason = "fuzzy", 0.65, f"closest name {close[0]!r}"
            if cands and number and conf >= MATCHED_AT:
                typo = [p for p in cands if swapped(number.lower(), (p.collector_number or "").lower())
                        and info["pitch"] in (None, p.pitch)]
                if typo:
                    cands = typo
                else:                   # a printing the catalogue does not have yet, not the older one it does have
                    conf, reason = 0.6, f"card number {number} is not in the catalogue"
        if not cands:
            return unmatched(f"no FaB printing for {raw_title!r} ({number or 'no card id'})")
        if info["pitch"]:
            cands = [p for p in cands if p.pitch == info["pitch"]] or cands
        with_finish = [p for p in cands if finish in p.finishes]
        notes = [reason] if reason else []
        if not with_finish:
            return MatchResult(None, None, None, 0.0,
                               f"catalogue has no {finish} printing of {cands[0].name} {number or ''}".strip(),
                               len(cands))
        edition = info["edition"]
        editions = {p.edition for p in with_finish}
        if edition == "first" and "first" not in editions and "alpha" in editions:
            edition = "alpha"  # Welcome to Rathe and Arcane Rising call their first print run "Alpha"
        if edition and edition not in editions:
            notes.append(f"site says {edition} edition; catalogue has no edition split for this card")
            conf = min(conf, 0.85)
            edition = None
        if edition:         # 1st edition Arcane Rising foils have other text: compare art within the edition only
            with_finish = [p for p in with_finish if p.edition == edition]

        def bonus(p):
            return 0.5 if p.edition in ("none", "unlimited") else 0.0

        ch = choose(with_finish, info["tags"] & STRONG, set(), STRONG, bonus=bonus)
        if not ch.perfect:
            conf = min(conf, 0.7)
            notes.append(ch.detail)
        elif ch.tied > 1:
            if ch.equivalent and len({p.edition for p in with_finish if set(p.tags) == set(ch.printing.tags)}) == 1:
                conf = min(conf, 0.9)  # duplicate catalogue entries for the same product
            else:
                conf = min(conf, 0.5)
                notes.append(f"{ch.tied} printings fit equally")
        return MatchResult(ch.printing.printing_id, finish, method, conf, "; ".join(n for n in notes if n), len(cands))
