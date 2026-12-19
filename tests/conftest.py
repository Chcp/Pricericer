import json
import sqlite3
import uuid

import pytest

from pricer import db


def card(name, set_code, number, *, set_name=None, finishes=("nonfoil", "foil"), border="black", frame="2015",
         frame_effects=(), promo_types=(), full_art=False, lang="en", released="2021-01-01", flavor_name=None,
         promo=False, layout="normal", set_type="expansion"):
    c = {
        "object": "card", "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{set_code}/{number}/{name}/{lang}")),
        "oracle_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, name)), "name": name, "lang": lang, "layout": layout,
        "released_at": released, "set": set_code, "set_name": set_name or set_code.upper(), "set_type": set_type,
        "collector_number": number, "rarity": "rare", "border_color": border, "frame": frame,
        "frame_effects": list(frame_effects), "promo_types": list(promo_types), "full_art": full_art,
        "textless": False, "promo": promo, "digital": False, "finishes": list(finishes),
    }
    if flavor_name:
        c["flavor_name"] = flavor_name
    return c


MTG_CARDS = [
    card("Glen Elendra Archmage", "sld", "115", set_name="Secret Lair Drop", border="borderless"),
    card("Glen Elendra Archmage", "sld", "999", set_name="Secret Lair Drop"),
    card("Stensia Uprising", "vow", "180", set_name="Innistrad: Crimson Vow"),
    card("Stensia Uprising", "vow", "350", set_name="Innistrad: Crimson Vow", frame_effects=["extendedart"]),
    card("Beast Within", "tsr", "190", set_name="Time Spiral Remastered"),
    card("Beast Within", "tsr", "390", set_name="Time Spiral Remastered", frame="1997"),
    card("Alpha Kavu", "plst", "PLS-77", set_name="The List", finishes=("nonfoil",)),
    card("Mutavault", "trc", "300", set_name="Commander: Star Trek"),
    card("Mutavault", "trc", "301", set_name="Commander: Star Trek", flavor_name="Galactic Menagerie"),
    card("Delver of Secrets // Insectile Aberration", "isd", "51", set_name="Innistrad", layout="transform"),
    card("Vampire Rogue", "totj", "12", set_name="Outlaws of Thunder Junction Tokens", set_type="token"),
    card("Forest", "fdn", "280", set_name="Foundations"),
    card("Forest", "fdn", "281", set_name="Foundations"),
    card("Academy Ruins", "trc", "250", set_name="Commander: Star Trek"),
    card("Academy Ruins", "trc", "450", set_name="Commander: Star Trek", finishes=("foil",), promo_types=["surgefoil"]),
    card("Academy Ruins", "trc", "350", set_name="Commander: Star Trek", frame_effects=["extendedart"]),
    card("Sol Ring", "cmm", "410", set_name="Commander Masters", finishes=("etched",), frame_effects=["etched"]),
    card("Sol Ring", "cmm", "217", set_name="Commander Masters"),
    card("Watery Grave", "trk", "260", set_name="Star Trek"),
    card("Watery Grave", "trk", "300", set_name="Star Trek", frame_effects=["showcase"]),
    card("Watery Grave", "trk", "400", set_name="Star Trek", frame_effects=["showcase"], finishes=("foil",),
         promo_types=["surgefoil"]),
    card("Minsc & Boo, Timeless Heroes", "afr", "300", set_name="Adventures in the Forgotten Realms"),
    # Gameology cases (19 Dec 2026 buylist)
    card("The Book of Exalted Deeds", "pafr", "4a", set_name="Adventures in the Forgotten Realms Promos",
         finishes=("foil",), promo_types=["embossed", "instore"], promo=True, set_type="promo"),
    card("The Book of Exalted Deeds", "pafr", "4p", set_name="Adventures in the Forgotten Realms Promos",
         promo_types=["promopack", "stamped"], promo=True, set_type="promo"),
    card("The Book of Exalted Deeds", "pafr", "4s", set_name="Adventures in the Forgotten Realms Promos",
         finishes=("foil",), promo_types=["prerelease", "datestamped"], promo=True, set_type="promo"),
    card("Cavern of Souls", "plci", "269p", set_name="The Lost Caverns of Ixalan Promos",
         promo_types=["promopack"], promo=True, set_type="promo"),
    card("Cavern of Souls", "plci", "269s", set_name="The Lost Caverns of Ixalan Promos", finishes=("foil",),
         promo_types=["prerelease"], promo=True, set_type="promo"),
    card("Cavern of Souls", "lci", "269", set_name="The Lost Caverns of Ixalan"),
    card("Cavern of Souls", "lci", "410a", set_name="The Lost Caverns of Ixalan", border="borderless",
         finishes=("foil",), promo_types=["neonink"]),
    card("Cavern of Souls", "lci", "410b", set_name="The Lost Caverns of Ixalan", border="borderless",
         finishes=("foil",), promo_types=["neonink"]),
    card("Mutilate", "40k", "203", set_name="Warhammer 40,000 Commander", finishes=("nonfoil",)),
    card("Mutilate", "40k", "203★", set_name="Warhammer 40,000 Commander", finishes=("foil",),
         promo_types=["surgefoil"]),
    card("Khârn the Betrayer", "40k", "79", set_name="Warhammer 40,000 Commander"),
    card("Dark Confidant", "rvr", "323", set_name="Ravnica Remastered", frame="1997"),
    card("Dark Confidant", "rvr", "323z", set_name="Ravnica Remastered", frame="1997", finishes=("foil",),
         promo_types=["serialized", "doublerainbow"]),
    card("Karametra, God of Harvests", "cmr", "522", set_name="Commander Legends", finishes=("etched",),
         frame_effects=["etched"]),
    card("Karametra, God of Harvests", "cmr", "435", set_name="Commander Legends"),
    card("Ancient Tomb", "ltc", "357", set_name="Tales of Middle-earth Commander", border="borderless",
         flavor_name="Balin's Tomb"),
    card("Ancient Tomb", "ltc", "357x", set_name="Tales of Middle-earth Commander", finishes=("nonfoil",),
         frame_effects=["extendedart"]),
    card("Birds of Paradise", "msc", "170", set_name="Marvel Super Heroes Commander", promo_types=["surgefoil"]),
    card("Birds of Paradise", "msc", "377", set_name="Marvel Super Heroes Commander", finishes=("nonfoil",),
         frame_effects=["extendedart"]),
    card("Breeding Pool", "trk", "270", set_name="Star Trek"),
    card("Breeding Pool", "trk", "401", set_name="Star Trek", finishes=("foil",), frame_effects=["showcase"],
         full_art=True),
    card("Captain Kathryn Janeway", "trk", "187", set_name="Star Trek"),
    card("Captain Kathryn Janeway", "trk", "340", set_name="Star Trek", border="borderless"),
    card("Aisha of Sparks and Smoke", "sld", "1234", set_name="Secret Lair Drop", border="borderless"),
    card("Arena Only", "ana", "1", set_name="Arena"),
]
MTG_CARDS[-1]["digital"] = True


@pytest.fixture
def scryfall_file(tmp_path):
    path = tmp_path / "default-cards.json"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("[\n")
        fh.write(",\n".join(json.dumps(c) for c in MTG_CARDS))
        fh.write("\n]\n")
    return path


FAB_CARDS = [
    {"unique_id": "c1", "name": "Spinal Crush", "pitch": "1", "printings": [
        {"unique_id": "p1a", "id": "WTR044", "set_id": "WTR", "edition": "A", "foiling": "S", "rarity": "M", "art_variations": []},
        {"unique_id": "p1b", "id": "WTR044", "set_id": "WTR", "edition": "U", "foiling": "S", "rarity": "M", "art_variations": []},
        {"unique_id": "p1c", "id": "WTR044", "set_id": "WTR", "edition": "U", "foiling": "R", "rarity": "M", "art_variations": []},
    ]},
    {"unique_id": "c2", "name": "Briar, Warden of Thorns", "pitch": "", "printings": [
        {"unique_id": "p2a", "id": "ROS254", "set_id": "ROS", "edition": "N", "foiling": "C", "rarity": "V", "art_variations": []},
        {"unique_id": "p2b", "id": "ROS254", "set_id": "ROS", "edition": "N", "foiling": "C", "rarity": "V", "art_variations": ["FA"]},
    ]},
    {"unique_id": "c3", "name": "Truce", "pitch": "3", "printings": [
        {"unique_id": "p3a", "id": "ROS219", "set_id": "ROS", "edition": "N", "foiling": "S", "rarity": "M", "art_variations": []},
        {"unique_id": "p3b", "id": "ROS219", "set_id": "ROS", "edition": "N", "foiling": "R", "rarity": "M", "art_variations": []},
        {"unique_id": "p3c", "id": "ROS219", "set_id": "ROS", "edition": "N", "foiling": "R", "rarity": "M", "art_variations": ["EA"]},
    ]},
]
FAB_SETS = [{"id": "WTR", "name": "Welcome to Rathe", "printings": [{"initial_release_date": "2019-10-11T00:00:00Z"}]},
            {"id": "ROS", "name": "Rosetta", "printings": []}]


@pytest.fixture
def fab_files(tmp_path):
    c, s = tmp_path / "card.json", tmp_path / "set.json"
    c.write_text(json.dumps(FAB_CARDS), encoding="utf-8")
    s.write_text(json.dumps(FAB_SETS), encoding="utf-8")
    return c, s


@pytest.fixture
def con(tmp_path) -> sqlite3.Connection:
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()
