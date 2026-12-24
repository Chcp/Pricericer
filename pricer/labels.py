"""The words shown for what the catalogue stores as codes: finishes, editions, pitch colours and treatments."""

from __future__ import annotations

from pricer.match.variants import FOIL_TAGS

# Foils first, as buyers look for them first.
FINISHES = {"foil": "Foil", "etched": "Etched foil", "cold": "Cold foil", "gold_cold": "Gold cold foil",
            "rainbow": "Rainbow foil", "nonfoil": "Non-foil", "standard": "Non-foil"}
EDITIONS = {"alpha": "Alpha", "first": "1st Edition", "unlimited": "Unlimited"}
PITCH_COLOURS = {"1": "red", "2": "yellow", "3": "blue"}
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


# Named on screen but not in a sale post, which lists TREATMENTS only.
SCREEN_ONLY = {"prerelease": "Prerelease", "promopack": "Promo pack", "buyabox": "Buy-a-box", "bundle": "Bundle promo",
               "promo": "Promo", "embossed": "Embossed", "rainbowfoil": "Rainbow foil", "dazzlefoil": "Dazzle foil",
               "half_size": "Half size"}


def treatments(tags: set[str], finish: str) -> str:
    """The treatments worth naming for a card in this finish, e.g. 'Borderless, Showcase'."""
    if "marvel" in tags:                                # its art always is full or alternate
        tags = {"marvel"}
    if finish == "nonfoil":                             # the catalogue marks both finishes of a surge foil printing
        tags = tags - FOIL_TAGS
    if finish == "etched":
        tags = tags - {"etched_frame"}
    return ", ".join(label for tag, label in TREATMENTS.items() if tag in tags)


def variant_label(tags: str | None, finish: str, edition: str | None = None) -> str:
    """What sets a printing apart, for the screen: 'Borderless, Prerelease', or for FaB 'Unlimited, Extended art'."""
    words = set((tags or "").split()) - {"boosterfun"}          # the catalogue's own grouping; says nothing to a buyer
    if words & {"prerelease", "promopack", "buyabox", "bundle"}:
        words.discard("promo")                                  # said already, more exactly
    if finish == "nonfoil":
        words -= {"rainbowfoil", "dazzlefoil"}
    extra = [label for tag, label in SCREEN_ONLY.items() if tag in words]
    unknown = sorted(w.replace("_", " ") for w in words if w not in TREATMENTS and w not in SCREEN_ONLY)
    return ", ".join(p for p in (EDITIONS.get(edition or ""), treatments(words, finish), *extra, *unknown) if p)
