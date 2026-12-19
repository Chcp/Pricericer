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
    assert r["printings"] == 22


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
