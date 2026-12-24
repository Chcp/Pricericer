"""Store names for MTG sets that differ from the catalogue's (Scryfall's).

Most Australian stores use TCGplayer's set names: "Commander: Kaldheim" for "Kaldheim Commander", "Promo Pack: Ikoria",
"Universes Beyond: Fallout". Rules cover the patterns; ALIASES covers the rest.
"""

from __future__ import annotations

import re

from pricer.util import norm_name

ALIASES = {
    # Scryfall files the first Mystery Booster under The List: the cards are the same objects
    "mystery booster": "plst",
    "secret lair drop promos": "sld", "secret lair heads i win tails you lose": "sld",
    "ultimate masters box topper": "puma", "marvel eternal legal": "mar", "afr and": "pafr",
    "the list reprints": "plst", "the list": "plst",
    "secret lair drop series": "sld", "secret lair series": "sld", "secret lair": "sld",
    "secret lair countdown kit": "slc", "secret lair 30th anniversary countdown kit": "slc", "secret lair showdown": "slp",
    "slx cards": "slx",
    "7th edition": "7ed", "8th edition": "8ed", "9th edition": "9ed", "10th edition": "10e",
    "4th edition": "4ed", "5th edition": "5ed", "6th edition": "6ed", "classic sixth edition": "6ed", "sixth edition": "6ed",
    "alpha edition": "lea", "alpha": "lea", "beta edition": "leb", "beta": "leb", "unlimited": "2ed", "revised": "3ed",
    "timeshifted": "tsb",
    "the brothers war retro frame artifacts": "brr", "strixhaven mystical archives": "sta",
    "marvel universe eternal legal": "mar", "star trek stardates": "sds",
    "commander the lord of the rings tales of middle earth": "ltc", "the lord of the rings commander": "ltc",
    "lord of the rings tales of middle earth": "ltr", "the hobbit eternal legal": "hoc",
    "avatar the last airbender eternal legal": "tle", "marvels spider man eternal legal": "spe",
    "commander teenage mutant ninja turtles": "tmc", "teenage mutant ninja turtles commander": "tmc",
    "ultimate masters box toppers": "puma", "commander": "cmd",
    "guilds of ravnica guild kits": "gk1", "ravnica allegiance guild kits": "gk2",
    "jurassic world": "rex", "warhammer 40000": "40k", "promo pack ikoria": "piko", "promo pack strixhaven": "pstx",
    "media promos": "pmei", "store championship promos": "sch",
    "masterpiece series amonkhet invocations": "mp2", "masterpiece series kaladesh inventions": "mps",
    "zendikar expeditions": "exp", "deckmasters garfield vs finkel": "dkm", "battle royale box set": "brb",
    "modern event deck": "md1", "magic modern event deck": "md1", "30th anniversary promos": "p30a",
    "avatar eternal": "tle", "enchanting tales": "wot", "marvel universe eternal legel": "mar",
    "duels of the planeswalkers decks": "dpa", "revised/3rd edition": "3ed", "starter commander": "scd",
    "duskmourn": "dsk", "duskmourn commander": "dsc", "the hobbit commander": "hoc", "warhammer 40k commander": "40k",
    "commander 2011 edition": "cmd", "commander anthology 2": "cm2",
    "commanders arsenal": "cm1", "commander anthology volume ii": "cm2",
}

# Store categories that gather promos from many sets. The card's own number and name pick the printing, so these are
# searched across every promo set and are only accepted when the number agrees (see MtgMatcher).
PROMO_BUCKETS = {
    "prerelease cards", "fnm promos", "unique and miscellaneous promos", "game day and store championship promos",
    "buy a box promos", "wpn and gateway promos", "launch party and release event promos", "judge promos",
    "magic player rewards", "standard showdown promos", "open house promos", "arena promos", "magicfest cards",
    "junior series promos", "special occasion", "promotional cards", "promos", "friday night magic", "gateway promos",
}


def candidates(name: str | None) -> list[tuple[str, str]]:
    """Readings of a store's set name, best first, after the exact name.

    ('name', catalogue name), ('code', set code), ('promos-of', set name) or ('commander-of', set name)."""
    n = norm_name(name)
    if not n:
        return []
    out: list[tuple[str, str]] = []
    if n in ALIASES:
        out.append(("code", ALIASES[n]))
    m = re.search(r"\(([A-Z0-9]{3,4})\)\s*$", name or "")                  # "Magic 2015 (M15)"
    if m:
        out.append(("code", m.group(1).lower()))
    if re.fullmatch(r"[A-Z0-9]{3}", (name or "").strip()):                  # "M14"
        out.append(("code", name.strip().lower()))
    m = re.fullmatch(r"(.+) (\d{4}) edition", n)                             # "Modern Masters (2015 Edition)"
    if m:
        out += [("name", f"{m.group(1)} {m.group(2)}"), ("name", m.group(1))]
    if re.fullmatch(r"magic \d{4} core set", n):
        out.append(("name", n[: -len(" core set")]))
    if n.startswith("lost caverns of ixalan"):
        out.append(("name", "the " + n))
    for prefix in ("promo pack ", "promos "):
        if n.startswith(prefix):
            out.append(("promos-of", n[len(prefix):]))
    if n.startswith("art series "):
        out.append(("name", n[len("art series "):] + " art series"))
    for prefix in ("universes beyond ", "magic the gathering ", "mtg ", "special guests "):
        if n.startswith(prefix):
            rest = n[len(prefix):]
            out.append(("name", rest))
            out += [c for c in candidates(rest) if c not in out]
    if n.startswith("commander "):
        out.append(("name", n[len("commander "):] + " commander"))
        out.append(("commander-of", n[len("commander "):]))             # "New Capenna Commander" belongs to its set
    elif n.endswith(" commander"):
        out.append(("commander-of", n[: -len(" commander")]))
    if n.endswith(" special guests"):
        out.append(("code", "spg"))
    if n.endswith(" eternal legal"):
        out.append(("name", n[: -len(" legal")]))
    if n.endswith(" promo pack"):
        out.append(("promos-of", n[: -len(" promo pack")]))
    # "March of the Machine: Multiverse Legends": the part after a colon is often the catalogue's whole name
    # (but "Commander: X", "Promo Pack: X" and "Art Series: X" are not X itself)
    # unless the rest names a promo set itself: "Promo Pack: Ravnica Allegiance Promos"
    if ": " in (name or "") and not n.endswith(" commander") and (
            not re.match(r"(?:commander|promo pack|art series|prerelease)\b", n)
            or n.startswith("promo pack") and n.endswith(" promos")):
        out.append(("name", norm_name(name.split(": ", 1)[1])))
        out.append(("name", norm_name(name.rsplit(": ", 1)[1])))
    return [c for i, c in enumerate(out) if c not in out[:i]]
