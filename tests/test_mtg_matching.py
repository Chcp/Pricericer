import pytest

from pricer.catalog import scryfall
from pricer.match.catalogue import Catalogue
from pricer.match.mtg import MtgMatcher


@pytest.fixture
def matcher(con, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    return MtgMatcher(Catalogue(con, "mtg"))


def number_of(con, res):
    if not res.printing_id:
        return None
    return con.execute("SELECT collector_number FROM printing WHERE printing_id = ?", (res.printing_id,)).fetchone()[0]


def test_digital_cards_skipped(con, scryfall_file):
    r = scryfall.load_cards(con, scryfall_file)
    assert r["printings"] == 46


@pytest.mark.parametrize("title,code,set_name,finish,number,method", [
    ("Glen Elendra Archmage (Borderless 115)", "SLD", "Secret Lair Drop", "Foil", "115", "set+number"),
    ("Stensia Uprising (Extended Art)", "VOW", "Innistrad: Crimson Vow", "Nonfoil", "350", "set+name+variant"),
    ("Stensia Uprising", "VOW", "Innistrad: Crimson Vow", "Nonfoil", "180", "set+name"),
    ("Beast Within (Retro Frame)", "TSR", "Time Spiral Remastered", "Nonfoil", "390", "set+name+variant"),
    ("Beast Within", "TSR", "Time Spiral Remastered", "Foil", "190", "set+name"),
    ("Alpha Kavu (PLS-77)", "PLST", "The List", "Nonfoil", "PLS-77", "set+number"),
    ("Mutavault (Galactic Menagerie)", "TRC", "Commander: Star Trek", "Nonfoil", "301", "set+flavor_name"),
    ("Mutavault", "TRC", "Commander: Star Trek", "Nonfoil", "300", "set+name"),
    ("Delver of Secrets", "ISD", "Innistrad", "Nonfoil", "51", "set+name"),
    ("Vampire Rogue Token", "TOTJ", "Outlaws of Thunder Junction Tokens", "Foil", "12", "set+name"),
    ("Sol Ring", "CMM", "Commander Masters", "Etched", "410", "set+name"),
    ("Minsc and Boo, Timeless Heroes", "AFR&", "Adventures in the Forgotten Realms", "Nonfoil", "300", "set+name"),
])
def test_mtgmate_style(con, matcher, title, code, set_name, finish, number, method):
    res = matcher.match(title, code, set_name, finish)
    assert res.status == "matched", res
    assert number_of(con, res) == number
    assert res.method == method


@pytest.mark.parametrize("card,variant,number_raw,finish,expect", [
    ("Academy Ruins", "Surge Foil", "", "Foil", "450"),
    ("Academy Ruins", "Extended Art", "", "Nonfoil", "350"),
    ("Academy Ruins", "", "", "Foil", "250"),
    ("Academy Ruins", "", "250", "Nonfoil", "250"),
    ("Watery Grave", "Showcase, Surge Foil", "", "Foil", "400"),
    ("Watery Grave", "Showcase", "", "Nonfoil", "300"),
    ("Watery Grave", "", "", "Foil", "260"),
])
def test_gameology_style(con, matcher, card, variant, number_raw, finish, expect):
    set_code = "TRC" if card == "Academy Ruins" else "TRK"
    res = matcher.match(card, set_code, None, finish, raw_variant=variant, raw_collector_number=number_raw)
    assert res.status == "matched", res
    assert number_of(con, res) == expect


def test_number_written_into_the_title(con, matcher):
    assert number_of(con, matcher.match("Stensia Uprising #350", None, "Innistrad: Crimson Vow", "nonfoil")) == "350"
    assert number_of(con, matcher.match("Stensia Uprising", None, "Innistrad: Crimson Vow", "nonfoil")) == "180"


def test_foil_etched_variant_sets_finish(matcher):
    res = matcher.match("Sol Ring", "CMM", "Commander Masters", "Foil", raw_variant="Foil Etched")
    assert res.finish == "etched"
    assert res.sku_id.endswith(":etched")


def test_list_alias(con, matcher):
    res = matcher.match("Alpha Kavu", "LIST", "The List", "Nonfoil", raw_collector_number="PLS-77")
    assert number_of(con, res) == "PLS-77"


def test_same_frame_alt_arts_match_first(con, matcher):
    res = matcher.match("Forest", "FDN", "Foundations", "Nonfoil")
    assert res.status == "matched"
    assert number_of(con, res) == "280"
    assert ":first-of-2" in res.method


def test_variant_missing_goes_to_review(matcher):
    res = matcher.match("Stensia Uprising (Showcase)", "VOW", None, "Nonfoil")
    assert res.status == "review"


def test_unknown_set(matcher):
    res = matcher.match("Lightning Bolt", "ZZZ", "Nowhere", "Nonfoil")
    assert res.status == "unmatched"
    assert res.reason.startswith("unknown set")


def test_fuzzy_name_goes_to_review(matcher):
    res = matcher.match("Stensia Uprsing", "VOW", None, "Nonfoil")
    assert res.status == "review"
    assert res.method == "fuzzy"


def test_alias_table(con, scryfall_file):
    from pricer.match.engine import load_aliases

    scryfall.load_cards(con, scryfall_file)
    con.execute("INSERT INTO set_alias VALUES ('mtgmate', 'mtg', 'XSLD', 'sld')")
    m = MtgMatcher(Catalogue(con, "mtg"), load_aliases(con, "mtgmate", "mtg"))
    res = m.match("Glen Elendra Archmage (Borderless 115)", "XSLD", "Unknown name", "Foil")
    assert res.status == "matched"


def test_bulk_file_single_line_fallback(tmp_path):
    import json

    from tests.conftest import MTG_CARDS

    path = tmp_path / "one-line.json"
    path.write_text(json.dumps(MTG_CARDS[:3]), encoding="utf-8")
    assert [c["name"] for c in scryfall.iter_bulk_file(path)] == [c["name"] for c in MTG_CARDS[:3]]


def test_printing_tags():
    from tests.conftest import card

    assert scryfall.printing_tags(card("X", "a", "1", border="borderless", promo_types=["surgefoil"])) == {"borderless", "surgefoil"}
    assert scryfall.printing_tags(card("X", "a", "1", frame="1997", released="2021-03-19")) == {"retro"}
    assert scryfall.printing_tags(card("X", "a", "1", frame="1997", released="1999-03-19")) == set()


@pytest.mark.parametrize("card,code,set_name,variant,number_raw,finish,expect,finish_out", [
    # promo numbers carry a suffix the store leaves off; the set code says which promo
    ("The Book of Exalted Deeds", "AFR&", "Adventures in the Forgotten Realms Promos", "", "4", "Foil", "4a", "foil"),
    ("Cavern of Souls", "PPLCI", "The Lost Caverns of Ixalan Promos", "", "269", "Nonfoil", "269p", "nonfoil"),
    # surge foil copies of 40K cards are their own ★ numbers
    ("Mutilate", "40K", None, "Surge Foil", "203", "Foil", "203★", "foil"),
    ("Mutilate", "40K", None, "", "203", "Nonfoil", "203", "nonfoil"),
    # serial-numbered copy is the 'z' printing; the plain retro frame stays on 323
    ("Dark Confidant", "RVR", None, "Retro Frame, Serial Numbered", "323", "Foil", "323z", "foil"),
    ("Dark Confidant", "RVR", None, "Retro Frame", "323", "Foil", "323", "foil"),
    # etched-only printing listed as Foil, with Gameology's 'ETCHED FOIL' title prefix
    ("ETCHED FOIL Karametra, God of Harvests", "CMR", None, "Foil Etched", "522", "Foil", "522", "etched"),
    ("Karametra, God of Harvests", "CMR", None, "", "522", "Foil", "522", "etched"),
    # 'Flavour - Card' names and SEO titles with set code, number and set name
    ("Balin's Tomb - Ancient Tomb", "LTC", None, "", "357", "Nonfoil", "357", "nonfoil"),
    ("Balin's Tomb - Ancient Tomb", "LTC", None, "", "", "Nonfoil", "357", "nonfoil"),
    ("Kharn the Betrayer 40K 079 Warhammer 40000 Commander Magic", "40K", None, "", "79", "Nonfoil", "79", "nonfoil"),
    # a surge foil printing's nonfoil copy is the regular card, not the extended art
    ("Birds of Paradise", "MSC", None, "", "", "Nonfoil", "170", "nonfoil"),
    ("Birds of Paradise", "MSC", None, "Extended Art", "", "Nonfoil", "377", "nonfoil"),
    # 'Showcase' fits a showcase printing that is also full art when there is no plainer showcase
    ("Breeding Pool", "TRK", None, "Showcase", "", "Foil", "401", "foil"),
    ("Cavern of Souls", "LCI", None, "0410b, Borderless", "410", "Foil", "410b", "foil"),
])
def test_gameology_hard_cases(con, matcher, card, code, set_name, variant, number_raw, finish, expect, finish_out):
    res = matcher.match(card, code, set_name, finish, raw_variant=variant or None, raw_collector_number=number_raw or None)
    assert res.status == "matched", res
    assert number_of(con, res) == expect
    assert res.finish == finish_out


@pytest.mark.parametrize("card,code,variant,number_raw,finish", [
    ("Cavern of Souls", "LCI", "Neon Yellow", "410", "Foil"),          # 410a..410f: colour not in the catalogue
    ("Captain Kathryn Janeway", "TRK", "Borderless, Signed", "", "Foil"),  # signed copy is not a catalogue printing
])
def test_ambiguous_goes_to_review(con, matcher, card, code, variant, number_raw, finish):
    res = matcher.match(card, code, None, finish, raw_variant=variant, raw_collector_number=number_raw or None)
    assert res.status == "review", res


def test_single_printing_with_unknown_flavour_text_matches(con, matcher):
    res = matcher.match("Aisha of Sparks and Smoke (Ken, Burning Brawler)", "SLD", "Secret Lair Drop", "Nonfoil")
    assert res.status == "matched", res
    assert number_of(con, res) == "1234"
