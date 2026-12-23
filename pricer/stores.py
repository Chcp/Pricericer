"""Australian stores whose singles prices Pricer collects itself.

Every store here runs on Shopify, which publishes its catalogue at /collections/<handle>/products.json.
To add a store, add one line: its id, name, address and the collections holding its singles
(prefer an "in stock" collection). pricer/scrape/shopify.py reads the title and SKU styles in use.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Store:
    site_id: str
    name: str
    host: str
    mtg: tuple[str, ...] = ()      # collections to read, best first
    fab: tuple[str, ...] = ()
    mtg_types: tuple[str, ...] = ()  # over the page limit: ask for these product types instead (Client.in_stock)
    fab_types: tuple[str, ...] = ()
    by_set: bool = False           # over the page limit, but the store also has a collection per set: read those too
    default_condition: str = "ANY"  # when a listing states no condition. ANY = shown as "ungraded" in the search
    notes: str = ""

    @property
    def url(self) -> str:
        return f"https://{self.host}"


# Collections checked 23 Dec 2026.
STORES: tuple[Store, ...] = (
    Store("progamers", "Pro Gamers", "progamers.com.au",
          mtg=("mtg-singles-instock", "mtg-creatures", "mtg-instants", "mtg-sorceries", "mtg-enchantments",
               "mtg-artifacts", "mtg-lands", "mtg-planeswalkers"), mtg_types=("MTG Single",),
          fab=("flesh-and-blood-single",), notes="Ravenhall VIC."),
    Store("goodgames", "Good Games", "www.goodgames.com.au",
          mtg=("magic-the-gathering-all-singles-in-stock", "magic-the-gathering-singles"),
          mtg_types=("Magic: The Gathering TCG",),
          fab=("flesh-and-blood-all-singles-in-stock",)),
    Store("ggmorley", "Good Games Morley", "goodgamesmorley.com.au",
          mtg=("mtg-singles-gl", "see-more-mtg", "mtg-commanders-gl"),
          mtg_types=("Magic: The Gathering TCG", "MTG Single"),
          notes="Perth WA. Own stock and prices."),
    Store("ggnorth", "Good Games North", "goodgamesnorth.com.au", mtg=("commanders",),
          notes="Joondalup WA. Own stock and prices."),
    Store("ggadelaide", "Good Games Adelaide", "ggadelaide.com.au", mtg=("mtg-singles-instock",),
          mtg_types=("Magic: The Gathering TCG",),
          notes="Adelaide SA. Own stock and prices."),
    Store("gameology", "Gameology", "www.gameology.com.au", mtg=("magic-the-gathering-singles",),
          default_condition="NM"),
    Store("gamesportal", "Games Portal", "gamesportal.com.au", mtg=("magic-singles-instock",),
          mtg_types=("MTG Single",),
          fab=("flesh-and-blood-singles",)),
    Store("guf", "Guf", "guf.com.au",
          mtg=("mtg-singles-instock-all-stores", "mtg-singles-instock-werribee", "mtg-singles-instock-geelong",
               "mtg-singles-instock-ballarat", "mtg-singles-instock-bendigo"), mtg_types=("MTG Single",),
          notes="Lists stock per shop, not per condition."),
    Store("spellroo", "Spellroo", "spellroogaming.com.au", mtg=("magic-the-gathering-singles",),
          fab=("flesh-and-blood-tcg-singles",)),
    Store("tcgsingles", "TCG Singles", "tcgsingles.com.au", mtg=("all-magic-the-gathering",),
          fab=("all-flesh-and-blood",), notes="Lismore NSW."),
    Store("ronin", "Ronin Games", "roningames.com.au", mtg=("mtg-singles-instock",)),
    Store("eternalmagic", "Eternal Magic", "eternalmagic.cc", mtg=("mtg-singles-instock",),
          fab=("fab-singles-instock",), notes="Perth WA."),
    Store("mint", "Mint Collectables", "mintcollectables.com.au", mtg=("magic-the-gathering-singles",)),
    Store("cherry", "Cherry Collectables", "www.cherrycollectables.com.au", fab=("all-flesh-blood",)),
    Store("collectorsmith", "The CollectorSmith", "thecollectorsmith.com.au", mtg=("mtg-cards",)),
    Store("cardhub", "The Card Hub", "thecardhubaustralia.com.au", mtg=("mtg-singles",), by_set=True),
    Store("shufflencut", "Shuffle n Cut", "shuffleandcutgames.com", mtg=("mtg-singles",)),
    Store("ozzie", "Ozzie Collectables", "ozziecollectables.com", mtg=("mtg-singles",)),
    Store("fabwombat", "FAB Wombat", "fabwombat.com", fab=("all",)),
    Store("flukeandbox", "Fluke & Box", "www.flukeandbox.com", fab=("flesh-blood-singles",),
          fab_types=("Flesh And Blood Single",), notes="Springwood NSW."),
    Store("fabled", "Fabled Games", "fabledgames.store", mtg=("magic-the-gathering-singles",),
          notes="Adelaide SA."),
    Store("luna", "Luna Cards", "lunacards.com.au",
          mtg=("mtg-singles-2025", "mtg-singles-2023-2024", "mtg-singles-2021-2022", "mtg-singles-2018-2019",
               "mtg-singles-2016-2017", "mtg-singles-2015s", "mtg-singles-2011-2014", "mtg-singles-2010",
               "mtg-singles-2005s", "mtg-singles-2000s", "mtg-singles-1990s"),
          fab=("flesh-and-blood-singles-test", "flesh-and-blood-singles-second-half",
               "flesh-and-blood-singles-third-half"), notes="Bentleigh VIC."),
    Store("area52", "Area 52", "singles.area52.com.au", mtg=("mtg-singles-instock",), notes="Hobart TAS."),
    Store("elemental", "Elemental Arcade", "elementalarcade.com.au", mtg=("magic-the-gathering-tcg-singles",),
          mtg_types=("MTG Single",),
          fab=("flesh-and-blood-singles",), notes="Gosford NSW."),
    Store("fromthedeep", "From The Deep Games", "fromthedeepgames.com.au", mtg=("mtg-singles-instock",),
          notes="Penrith NSW."),
    Store("inngames", "Inn Games", "inngames.com.au", mtg=("mtg-singles-instock",),
          fab=("flesh-and-blood-singles",), notes="Moss Vale NSW."),
    Store("kastle", "Kastle Cards & Games", "kastlecardsandgames.com", mtg=("magic-the-gathering",),
          notes="O'Halloran Hill SA."),
    Store("lotsmoore", "Lots Moore", "online.lotsmoore.com.au", mtg=("mtg-singles-instock",),
          notes="Tamworth NSW."),
    Store("manamarket", "Mana Market", "manamarket.com.au", mtg=("magic-the-gathering-singles",),
          fab=("flesh-and-blood-singles",), notes="Southport QLD."),
    Store("playmantis", "Playmantis", "playmantis.com.au", mtg=("magic-the-gathering-singles",),
          mtg_types=("Single Card",), notes="Annerley QLD."),
    Store("plentyofgames", "Plenty of Games", "plentyofgames.com.au", mtg=("mtg-singles-instock",),
          mtg_types=("MTG Single",),
          fab=("flesh-and-blood-singles",), notes="Melbourne VIC."),
    Store("rhystic", "Rhystic Nostalgia", "rhysticnostalgiagaming.com.au", mtg=("mtg-singles-instock",),
          notes="Ormond VIC."),
    Store("shuffled", "Shuffled", "shuffled.com.au", mtg=("mtg-singles-instock",), notes="Daw Park SA."),
    Store("tabernacle", "Tabernacle Games", "tcg.tabernaclegames.com.au", mtg=("mtg-singles-instock",),
          mtg_types=("MTG Single",),
          notes="Fitzroy North VIC."),
    Store("cardhouse", "The Card House", "cardhouse.com.au", mtg=("mtg-singles",), by_set=True,
          mtg_types=("MTG Single",), notes="Maroochydore QLD."),
    Store("mtgsinglesau", "MTG Singles Australia", "mtgsinglesaustralia.com", mtg=("mtg-singles-instock",)),
    Store("thatgamestore", "That Game Store", "thatgamestore.com.au", mtg=("mtg-singles-australia-instock",),
          mtg_types=("MTG Single",),
          fab=("flesh-and-blood-in-stock",), notes="ACT."),
)

BY_ID = {s.site_id: s for s in STORES}
