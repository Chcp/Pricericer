import pytest

from pricer.match.variants import normalize_collector_number, parse_variant_text, split_name_and_paren
from pricer.util import norm_name, parse_money


@pytest.mark.parametrize("text,tags,number", [
    ("Borderless 115", {"borderless"}, "115"),
    ("Showcase 428 - Surge Foil", {"showcase", "surgefoil"}, "428"),
    ("Extended Art", {"extendedart"}, None),
    ("PLS-77", set(), "PLS-77"),
    ("Borderless 75★", {"borderless"}, "75★"),
    ("Showcase, Step-and-Compleat Foil", {"showcase", "stepandcompleat"}, None),
    ("JP Alternate Art, Silver Scroll Foil", {"japanese", "silverfoil"}, None),
    ("Retro Frame, Serial Numbered", {"retro", "serialized"}, None),
    ("Scroll Showcase", {"showcase"}, None),
    ("Anime Borderless, Confetti Foil", {"borderless", "confettifoil"}, None),
])
def test_parse_variant_text(text, tags, number):
    pv = parse_variant_text(text)
    assert pv.tags == tags
    assert pv.collector_number == number


def test_unknown_phrase_kept_as_possible_flavour_name():
    assert parse_variant_text("Galactic Menagerie").unknown == ["Galactic Menagerie"]


def test_split_name_and_paren():
    assert split_name_and_paren("Glen Elendra Archmage (Borderless 115)") == ("Glen Elendra Archmage", "Borderless 115")
    assert split_name_and_paren("Lightning Bolt") == ("Lightning Bolt", None)


def test_norm_name():
    assert norm_name("Minsc & Boo, Timeless Heroes") == "minsc and boo timeless heroes"
    assert norm_name("Æther Vial") == "aether vial"
    assert norm_name("Lim-Dûl’s Vault") == "lim duls vault"


def test_helpers():
    assert normalize_collector_number("0350") == "350"
    assert parse_money("A$1,234.50") == 1234.5
    assert parse_money("") is None


def test_clean_title():
    from pricer.match.variants import clean_title
    assert clean_title("ETCHED FOIL Akiri, Line-Slinger", "CMR") == ("Akiri, Line-Slinger", {"etched"})
    assert clean_title("Kharn the Betrayer 40K 079 Warhammer 40000 Commander Magic", "40K")[0] == "Kharn the Betrayer"
    assert clean_title("Nazgul 0730 Showcase Scrolls LTR 730 The Lord of the Rings: Tales of Middle earth Magic",
                       "LTR")[0] == "Nazgul"
    assert clean_title("Sol Ring", "CMR") == ("Sol Ring", set())
