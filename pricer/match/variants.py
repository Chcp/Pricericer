"""Canonical variant tags and parsers for site variant text.

A printing's tags come from the catalogue (Scryfall frame effects, border, promo types;
fab-cube art variations). A listing's tags come from the site's free text, e.g.
MTG Mate "Glen Elendra Archmage (Borderless 115)" or Gameology Variant "Showcase, Surge Foil".
The matcher compares the two sets.
"""

from __future__ import annotations

import re
from urllib.parse import unquote
from dataclasses import dataclass, field

# Tags that describe the card frame/treatment. Mismatches on these mean a different printing.
FRAME_TAGS = {
    "borderless", "extendedart", "showcase", "retro", "fullart", "textless", "japanese",
    "phyrexian", "serialized", "poster", "etched_frame", "concept",
}
# Special foil treatments (Scryfall promo_types). A listing that names one must match it.
FOIL_TAGS = {
    "surgefoil", "galaxyfoil", "halofoil", "texturedfoil", "gildedfoil", "stepandcompleat",
    "confettifoil", "raisedfoil", "oilslick", "fracturefoil", "manafoil",
    "ripplefoil", "neonink", "doublerainbow", "silverfoil", "invisibleink", "dragonscalefoil",
    "chocobotrackfoil", "firstplacefoil", "cosmicfoil", "singularityfoil", "duneshardfoil",
    "facetfoil", "scrollfoil",
}
# Weak tags: used to break ties, never counted as a mismatch.
# "Rainbow foil" is what some stores call an ordinary Secret Lair foil, so it only breaks ties.
WEAK_TAGS = {"promo", "prerelease", "promopack", "bundle", "buyabox", "boosterfun", "alt_art", "rainbowfoil",
             "embossed"}

# Phrase (normalised) -> tags. Longest phrases are tried first.
PHRASES = {
    "borderless": {"borderless"},
    "anime borderless": {"borderless"},
    "anime art": {"borderless"},
    "borderless poster": {"borderless", "poster"},
    "poster showcase": {"showcase", "poster"},
    "extended art": {"extendedart"},
    "extended": {"extendedart"},
    "showcase": {"showcase"},
    "showcase scrolls": {"showcase"},
    "scroll showcase": {"showcase"},
    "clan showcase": {"showcase"},
    "dossier showcase": {"showcase"},
    "ichor showcase": {"showcase"},
    "draconic showcase": {"showcase"},
    "magnified showcase": {"showcase"},
    "eternal night showcase": {"showcase"},
    "manga showcase": {"showcase"},
    "japan showcase": {"showcase", "japanese"},
    "retro frame": {"retro"},
    "retro": {"retro"},
    "full art": {"fullart"},
    "textless": {"textless"},
    "jp alternate art": {"japanese"},
    "japanese": {"japanese"},
    "jp": {"japanese"},
    "phyrexian": {"phyrexian"},
    "serial numbered": {"serialized"},
    "serialized": {"serialized"},
    "serialised": {"serialized"},
    "foil etched": {"etched"},
    "etched": {"etched"},
    "promo": {"promo"},
    "prerelease": {"prerelease"},
    "promo pack": {"promopack"},
    "buy a box": {"buyabox"},
    "bundle": {"bundle"},
    "alternate art": {"alt_art"},
    "step and compleat foil": {"stepandcompleat"},
    "step and compleat": {"stepandcompleat"},
    "oil slick raised foil": {"oilslick", "raisedfoil"},
    "oil slick": {"oilslick"},
    "silver scroll foil": {"silverfoil"},
    "silver scroll": {"silverfoil"},
    "foil": set(),                       # the finish says it already
    "non foil": set(),
    "nonfoil": set(),
    "rainbow foil": {"rainbowfoil"},
    "embossed foil": {"embossed"},
    "embossed": {"embossed"},
    "concept praetor": {"concept"},
    "concept praetor step and compleat foil": {"concept", "stepandcompleat"},
    "textured foil": {"texturedfoil"},
    "gilded foil": {"gildedfoil"},
    "double rainbow": {"doublerainbow"},
    "neon ink foil": {"neonink"},
    "neon ink": {"neonink"},
    "invisible ink": {"invisibleink"},
}

_FOIL_WORD = re.compile(r"^([a-z ]+?) foil$")


def _norm(text: str) -> str:
    s = text.lower().replace("-", " ").replace("&", " and ")
    s = re.sub(r"[^a-z0-9★ ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def phrase_tags(phrase: str) -> tuple[set[str], bool]:
    """Tags for one comma/dash separated phrase. Returns (tags, recognised)."""
    p = _norm(phrase)
    if not p:
        return set(), True
    if p in PHRASES:
        return set(PHRASES[p]), True
    m = _FOIL_WORD.match(p)
    if m:
        key = m.group(1).replace(" ", "")
        tag = key + "foil" if key + "foil" in FOIL_TAGS else key
        if tag in FOIL_TAGS:
            return {tag}, True
        if key in ("gold", "foil", ""):
            return set(), True  # generic "Foil Variant"/"Gold Foil": no reliable signal
        return {key + "foil"}, False
    # multi-word phrase containing known phrases, e.g. "Borderless Poster", "Anime Borderless"
    tags: set[str] = set()
    hit = False
    for key in sorted(PHRASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}\b", p):
            tags |= PHRASES[key]
            p = re.sub(rf"\b{re.escape(key)}\b", " ", p)
            hit = True
    if hit and not p.strip():
        return tags, True
    return tags, False


@dataclass
class ParsedVariant:
    tags: set[str] = field(default_factory=set)
    collector_number: str | None = None
    unknown: list[str] = field(default_factory=list)  # phrases we could not interpret (maybe a flavour name)


_NUM_ONLY = re.compile(r"^(?:#)?([0-9]+[a-z★†]*|[A-Z0-9]{2,5}-[0-9]+[a-z★]*)$", re.I)
_TRAILING_NUM = re.compile(r"^(.*?)\s+#?([0-9]+[a-z★†]*)$", re.I)
_LEADING_NUM = re.compile(r"^#?([0-9]+[a-z★†]*)\s+(.*)$", re.I)


def parse_variant_text(text: str | None) -> ParsedVariant:
    """Parse free variant text such as 'Showcase 428 - Surge Foil' or 'Borderless, 0350'."""
    out = ParsedVariant()
    if not text:
        return out
    parts = re.split(r"\s*,\s*|\s+-\s+", text.strip())
    for part in parts:
        part = part.strip()
        if not part:
            continue
        m = _NUM_ONLY.match(part)
        if m:
            out.collector_number = m.group(1).lstrip("#")
            continue
        m = _TRAILING_NUM.match(part)
        if m and phrase_tags(m.group(1))[1]:
            out.collector_number = m.group(2)
            part = m.group(1)
        else:
            m = _LEADING_NUM.match(part)
            if m and phrase_tags(m.group(2))[1]:
                out.collector_number = m.group(1)
                part = m.group(2)
        tags, ok = phrase_tags(part)
        out.tags |= tags
        if not ok:
            out.unknown.append(part)
    return out


def split_name_and_paren(raw: str) -> tuple[str, str | None]:
    """'Glen Elendra Archmage (Borderless 115)' -> ('Glen Elendra Archmage', 'Borderless 115')."""
    m = re.match(r"^(.*\S)\s*\(([^()]*)\)\s*$", raw.strip())
    if not m:
        return raw.strip(), None
    return m.group(1), m.group(2)


def normalize_collector_number(num: str | None) -> str | None:
    if not num:
        return None
    n = unquote(num.strip()).lower()                    # MTG Mate, read from its links: "2%E2%98%85" is 2★
    m = re.match(r"^0*(\d.*)$", n)
    return m.group(1) if m else n


def strong_tags(tags: set[str]) -> set[str]:
    return {t for t in tags if t in FRAME_TAGS or t in FOIL_TAGS}


_ETCHED_PREFIX = re.compile(r"^(?:etched foil|foil etched)\s+", re.I)


def clean_title(raw: str, set_code: str | None = None) -> tuple[str, set[str]]:
    """Strip store decoration from a card title. Returns (title, tags found in the decoration).

    Handles Gameology's 'ETCHED FOIL Akiri, Line-Slinger' prefix and its SEO-style titles such as
    'Kharn the Betrayer 40K 079 Warhammer 40000 Commander Magic' (name, set code, number, set name, 'Magic').
    """
    tags: set[str] = set()
    t = raw.strip()
    m = _ETCHED_PREFIX.match(t)
    if m:
        tags.add("etched")
        t = t[m.end():]
    if set_code and re.search(r"\bMagic$", t):
        m = re.match(rf"^(.*?)\s+{re.escape(set_code)}\s+\d+[a-z]?\b", t, re.I)
        if m:
            head = m.group(1)
            # words between the name and the set code are variant words, e.g. 'Showcase Textured', '0730 Showcase'
            words = head.split()
            for i in range(len(words), 0, -1):
                tail = " ".join(words[i:])
                tail_tags, ok = phrase_tags(re.sub(r"\b\d+\b", " ", tail).replace("Textured", "Textured Foil")
                                            .replace("Surge", "Surge Foil"))
                if ok or not tail:
                    if tail:
                        tags |= tail_tags
                    continue
                break
            name_words = []
            for w in words:
                if re.fullmatch(r"\d{3,4}", w):
                    break
                name_words.append(w)
            t = " ".join(name_words) or head
            t = strip_trailing_variant_words(t)[0]
    return t, tags


def strip_trailing_variant_words(t: str) -> tuple[str, set[str]]:
    """'Aven Courier Extended Art' -> ('Aven Courier', {'extendedart'})."""
    words = t.split()
    found: set[str] = set()
    while len(words) > 1:
        tags, ok = phrase_tags(words[-1])
        if ok and tags or words[-1].lower() in ("surge", "textured", "scrolls"):
            words.pop()
            found |= tags if ok else set()
            continue
        if len(words) > 2:
            tags, ok = phrase_tags(" ".join(words[-2:]))
            if ok and tags:
                words = words[:-2]
                found |= tags
                continue
        break
    return " ".join(words), found
