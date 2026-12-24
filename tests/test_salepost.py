"""The sale post made from a priced card list."""

from pricer import cli
from pricer.salepost import sale_post

from tests.test_cardlist import cards, offer, price, sku  # noqa: F401 - cards is a fixture


def post(con, text):
    return sale_post(price(con, text))


def test_magic_groups_by_foil_and_treatment(cards):  # noqa: F811
    offer(cards, sku(cards, "Watery Grave", "trk", "260"), "ronin", "sell", 20.0)
    offer(cards, sku(cards, "Watery Grave", "trk", "260", "foil"), "ronin", "sell", 25.0)
    offer(cards, sku(cards, "Watery Grave", "trk", "300"), "ronin", "sell", 30.5)
    offer(cards, sku(cards, "Watery Grave", "trk", "400", "foil"), "ronin", "sell", 1040.0)
    offer(cards, sku(cards, "Sol Ring", "cmm", "410", "etched"), "ronin", "sell", 6.0)
    offer(cards, sku(cards, "Sol Ring", "cmm", "217"), "ronin", "sell", 2.0)
    p = post(cards, """2 Watery Grave (TRK) 260
1 Watery Grave (TRK) 260 *F*
1 Watery Grave (TRK) 300
1 Watery Grave (TRK) 400 *F*
1 Sol Ring (CMM) 410 *E*
1 Sol Ring (CMM) 217
1 Sol Ring (CMM) 217""")
    assert p.text == """FOR SALE: 8 cards, prices in AUD

FOIL (1 card, $25.00)
1x Watery Grave - Star Trek #260 - $25.00

FOIL - SHOWCASE, SURGE FOIL (1 card, $1,040.00)
1x Watery Grave - Star Trek #400 - $1,040.00

ETCHED FOIL (1 card, $6.00)
1x Sol Ring - Commander Masters #410 - $6.00

NON-FOIL (4 cards, $44.00)
2x Sol Ring - Commander Masters #217 - $2.00 each
2x Watery Grave - Star Trek #260 - $20.00 each

NON-FOIL - SHOWCASE (1 card, $30.50)
1x Watery Grave - Star Trek #300 - $30.50

TOTAL: 8 cards, $1,145.50"""
    assert p.notes == []


def test_fab_shows_foiling_edition_and_colour(cards):  # noqa: F811
    offer(cards, "fab:p1a", "ronin", "sell", 48.0)
    offer(cards, "fab:p1b", "ronin", "sell", 1.5)
    offer(cards, "fab:p1c", "ronin", "sell", 9.0)
    offer(cards, "fab:p2b", "ronin", "sell", 200.0)
    offer(cards, "fab:p3c", "ronin", "sell", 12.0)
    p = post(cards, "Qty,Game,Name,Number,Finish,Edition,Variant\n1,FaB,Spinal Crush,WTR044,standard,alpha,\n"
                    "2,FaB,Spinal Crush,WTR044,standard,unlimited,\n1,FaB,Spinal Crush,WTR044,rainbow,,\n"
                    "1,FaB,\"Briar, Warden of Thorns\",ROS254,cold,,\n1,FaB,Truce,ROS219,rainbow,,extendedart")
    assert p.text == """FOR SALE: 6 cards, prices in AUD

COLD FOIL - MARVEL (1 card, $200.00)
1x Briar, Warden of Thorns - ROS254 - $200.00

RAINBOW FOIL (1 card, $9.00)
1x Spinal Crush (red) - WTR044 Unlimited - $9.00

RAINBOW FOIL - EXTENDED ART (1 card, $12.00)
1x Truce (blue) - ROS219 - $12.00

NON-FOIL (3 cards, $51.00)
1x Spinal Crush (red) - WTR044 Alpha - $48.00
2x Spinal Crush (red) - WTR044 Unlimited - $1.50 each

TOTAL: 6 cards, $272.00"""


def test_the_post_claims_nothing_the_list_leaves_open(cards):  # noqa: F811
    offer(cards, "fab:p1a", "ronin", "sell", 48.0)
    offer(cards, "fab:p1b", "ronin", "sell", 1.5)
    offer(cards, sku(cards, "Watery Grave", "trk", "300"), "ronin", "sell", 3.0)
    p = post(cards, "Qty,Game,Name,Number\n1,FaB,Spinal Crush,WTR044\n1,MTG,Watery Grave,\n1,,Not A Card,")
    assert "1x Spinal Crush (red) - WTR044 - $1.50" in p.text           # which edition is not known
    assert "NON-FOIL (1 card, $3.00)\n1x Watery Grave - Star Trek - $3.00" in p.text     # nor whether it is the showcase
    assert "Not A Card" not in p.text
    assert p.text.index("=== MAGIC: THE GATHERING ===") < p.text.index("=== FLESH AND BLOOD ===")
    assert p.notes == ["1 line not recognised and left out.",
                       "2 lines without an exact printing or edition: priced as the cheapest one. "
                       "See NOTE in the table."]


def test_cards_without_a_price(cards):  # noqa: F811
    offer(cards, "fab:p3b", "ronin", "sell", 9.0)                       # only the foil Truce is for sale
    offer(cards, sku(cards, "Sol Ring", "cmm", "217"), "ronin", "sell", 2.0, condition="LP")
    p = post(cards, "2x Truce (blue)\n1 Sol Ring (CMM) 217")
    assert "NON-FOIL (2 cards)\n2x Truce (blue) - ROS219 - ask for price" in p.text
    assert p.text.endswith("TOTAL: 3 cards, $2.00 (not counting 2 cards without a price)")
    assert p.notes == ["2 cards not for sale in any store: they say \"ask for price\".",
                       "1 price from a played or ungraded copy, as no store has a near mint one."]
    assert sale_post(price(cards, "1x Not A Card (red)")).text == ""


def test_command_line(cards, tmp_path, capsys):  # noqa: F811
    offer(cards, sku(cards, "Sol Ring", "cmm", "217"), "ronin", "sell", 2.0)
    db_path = cards.execute("PRAGMA database_list").fetchone()[2]
    deck, out = tmp_path / "deck.txt", tmp_path / "post.txt"
    deck.write_text("1 Sol Ring (CMM) 217", encoding="utf-8")
    assert cli.main(["--db", db_path, "list", str(deck), "--post", str(out)]) == 0
    assert out.read_text(encoding="utf-8").endswith("TOTAL: 1 card, $2.00\n")
    assert "sale post" in capsys.readouterr().out
