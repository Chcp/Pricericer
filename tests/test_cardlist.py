"""Pasted card lists: reading them, finding the printings, and the prices put beside them."""

import csv
import io

import pytest

from pricer import cardlist, cli
from pricer.catalog import fabcube, scryfall
from pricer.importers.common import ImportWriter, Price, RawListing


@pytest.fixture
def cards(con, scryfall_file, fab_files):
    scryfall.load_cards(con, scryfall_file, None)
    fabcube.load(con, *fab_files)
    # a gold-bordered printing nobody means by the name alone, and a name that is a card in both games
    con.execute("INSERT INTO card_set (game, set_code, name, name_norm, set_type) VALUES ('mtg', 'wc99', 'Worlds', 'worlds', 'memorabilia')")
    for pid, game, code, number, name, finish in (("mtg:gold", "mtg", "wc99", "sr1", "Beast Within", "nonfoil"),
                                                  ("mtg:truce", "mtg", "ptk", "31", "Truce", "nonfoil")):
        con.execute("INSERT INTO printing (printing_id, game, set_code, collector_number, name, name_norm, front_norm, finishes, oracle_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (pid, game, code, number, name, name.lower(), name.lower(), finish, "o" + pid))
        con.execute("INSERT INTO sku (sku_id, printing_id, game, finish) VALUES (?, ?, ?, ?)", (f"{pid}:{finish}", pid, game, finish))
    con.execute("UPDATE printing SET oracle_id = (SELECT oracle_id FROM printing WHERE name = 'Beast Within' AND set_code = 'tsr') "
                "WHERE printing_id = 'mtg:gold'")
    con.commit()
    return con


def sku(con, name, set_code, number, finish="nonfoil"):
    return con.execute("SELECT sku_id FROM sku JOIN printing USING (printing_id) WHERE name = ? AND set_code = ? AND "
                       "collector_number = ? AND finish = ?", (name, set_code, number, finish)).fetchone()[0]


def offer(con, sku_id, site, side, price, qty=None, condition="NM", key="1", credit=None):
    w = ImportWriter(con, site, sku_id[:3], source="test")
    prices = [Price(side, price, qty, condition)] + ([Price("buy_credit", credit, qty)] if credit else [])
    listing = w.write(RawListing(f"{site}:{sku_id}:{side}:{key}", "x", url=f"https://{site}.example/1", prices=prices))
    con.execute("INSERT INTO listing_match (listing_id, sku_id, status, matched_at) VALUES (?, ?, 'matched', '')", (listing, sku_id))
    w.finish()


def price(con, text, **kw):
    return cardlist.price_list(con, cardlist.parse(text), **kw)


# ---------------------------------------------------------------- reading


def test_moxfield_lines():
    got = cardlist.parse("""Commander
1 Atraxa, Praetors' Voice (2XM) 190 *F*

Deck
4x Lightning Bolt
1 Mutilate (40K) 203★ *F* #Board Wipes #!Staple
1 Karametra, God of Harvests (CMR) *E* 522
2 Alpha Kavu (PLST) PLS-77
Sol Ring
0 Nothing

SIDEBOARD:
Creatures (12)
1 Fire / Ice
""")
    assert got.format == cardlist.MOXFIELD
    assert [(i.qty, i.name, i.set, i.number, i.finish) for i in got.items] == [
        (1, "Atraxa, Praetors' Voice", "2XM", "190", "foil"), (4, "Lightning Bolt", "", "", "plain"),
        (1, "Mutilate", "40K", "203★", "foil"), (1, "Karametra, God of Harvests", "CMR", "522", "etched"),
        (2, "Alpha Kavu", "PLST", "PLS-77", "plain"), (1, "Sol Ring", "", "", "plain"), (1, "Fire / Ice", "", "", "plain")]
    assert got.items[1].line == 5


def test_fab_deck_list():
    got = cardlist.parse("""Name: Test
Hero: Briar, Warden of Thorns
Weapons: Rosetta Thorn, Durendal
Format: Classic Constructed

Arena cards
1x Crown of Providence

Deck cards
3x Spinal Crush (red)
(2) Truce (blue)
1 Lightning Greaves (ROS071)

Made with love at the FaBrary
See the full deck @ https://fabrary.net/decks/1
""")
    assert got.format == cardlist.FAB_DECK and got.games == ("fab", "mtg")
    assert [(i.qty, i.name) for i in got.items] == [
        (1, "Briar, Warden of Thorns"), (1, "Rosetta Thorn"), (1, "Durendal"), (1, "Crown of Providence"),
        (3, "Spinal Crush (red)"), (2, "Truce (blue)"), (1, "Lightning Greaves")]
    assert (got.items[-1].number, got.items[-1].game, got.items[-1].set) == ("ROS071", "fab", "")


@pytest.mark.parametrize("d", [",", "\t", ";"])
def test_table_with_columns_in_any_order(d):
    got = cardlist.parse(f"Finish{d}Name{d}Extra{d}Qty{d}Set code\nFoil{d}Sol Ring{d}?{d}3{d}CMM\n\n{d}Truce{d}{d}{d}\nEtched foil{d}Sol Ring{d}{d}1.0{d}\n")
    assert got.format == cardlist.TABLE
    assert [(i.qty, i.name, i.set, i.finish) for i in got.items] == [
        (3, "Sol Ring", "CMM", "foil"), (1, "Truce", "", "plain"), (1, "Sol Ring", "", "etched")]


def test_moxfield_collection_csv_is_a_table_whose_edition_is_the_set():
    got = cardlist.parse('"Count","Tradelist Count","Name","Edition","Condition","Language","Foil","Tags","Last Modified","Collector Number"\n'
                         '"2","0","Minsc & Boo, Timeless Heroes","afr","Near Mint","English","foil","","2026-01-01","300"\n')
    i = got.items[0]
    assert (i.qty, i.name, i.set, i.number, i.finish, i.edition) == (2, "Minsc & Boo, Timeless Heroes", "afr", "300", "foil", "")


def test_a_fab_edition_column_is_not_a_set():
    got = cardlist.parse("Name,Number,Edition\nSpinal Crush,WTR044,first\nSpinal Crush,WTR044,Unlimited\nTruce,ROS219,none")
    assert [(i.set, i.edition) for i in got.items] == [("", "first"), ("", "Unlimited"), ("", "none")]


def test_a_card_name_with_commas_is_not_a_heading_row():
    assert cardlist.parse("Khârn the Betrayer\nBriar, Warden of Thorns").format == cardlist.MOXFIELD
    assert cardlist.parse("  \n").items == []


@pytest.mark.parametrize("text, want", [("", "plain"), ("Normal", "plain"), ("non-foil", "plain"), ("Foil", "foil"), ("etched", "etched"),
                                        ("Rainbow Foil", "rainbow"), ("cold", "cold"), ("gold_cold", "gold_cold"), ("any", "any"),
                                        ("standard", "plain"), ("No", "plain")])
def test_finish_words(text, want):
    assert cardlist._finish(text) == want


# ---------------------------------------------------------------- finding the printing


def found(con, text, **kw):
    line = price(con, text, **kw)[0]
    return [(r["set_code"], r["collector_number"], r["finish"]) for r in line.skus], line


def test_exact_printing_and_finish(cards):
    assert found(cards, "1 Mutilate (40K) 203★ *F*")[0] == [("40k", "203★", "foil")]
    assert found(cards, "1 Beast Within (TSR) 390")[0] == [("tsr", "390", "nonfoil")]
    assert found(cards, "1 Karametra, God of Harvests (CMR) 522 *E*")[1].exact
    assert found(cards, "1 Delver of Secrets / Insectile Aberration (ISD) 51")[1].exact
    assert found(cards, "1 Delver of Secrets")[1].exact
    assert found(cards, "1 Delver of Secrets/Insectile Aberration")[1].exact


def test_name_alone_means_any_normal_printing_that_can_be_played(cards):
    skus, line = found(cards, "1 Beast Within")
    assert skus == [("tsr", "190", "nonfoil"), ("tsr", "390", "nonfoil")] and not line.exact  # not the gold-bordered wc99
    assert found(cards, "1 Beast Within (WC99) sr1")[0] == [("wc99", "sr1", "nonfoil")]


def test_what_could_not_be_followed_is_said_and_never_called_exact(cards):
    _, line = found(cards, "1 Stensia Uprising (VOW) 999")
    assert not line.exact and "no #999 found" in line.notes()
    _, line = found(cards, "1 Stensia Uprising (ZZZ) 180")
    assert not line.exact and "no ZZZ printing found" in line.notes()
    _, line = found(cards, "1 Mutilate (40K) 203 *E*")
    assert not line.exact and "no etched found" in line.notes()
    skus, line = found(cards, "1 Mutlate")
    assert skus == [] and line.notes() == "not recognised"


def test_an_unmarked_card_that_only_exists_in_foil(cards):
    skus, line = found(cards, "1 Breeding Pool (TRK) 401")
    assert skus == [("trk", "401", "foil")] and line.exact


def test_fab_printings(cards):
    head = "Qty,Name,Number,Finish,Edition,Variant\n"
    assert found(cards, head + "1,Spinal Crush,WTR044,Rainbow Foil,,")[1].skus[0]["sku_id"] == "fab:p1c"
    assert len(found(cards, head + "1,Spinal Crush,WTR044,,,")[0]) == 2                         # alpha or unlimited
    assert found(cards, head + "1,Spinal Crush,WTR044,,1st Edition,")[1].skus[0]["edition"] == "alpha"
    assert found(cards, head + "1,Spinal Crush,WTR044,,unlimited,")[1].exact
    assert found(cards, "Name,Number,Edition\nSpinal Crush,WTR044,first")[1].exact
    assert found(cards, head + "1,Truce,ROS219,Rainbow Foil,,Extended Art")[1].skus[0]["sku_id"] == "fab:p3c"
    line = found(cards, head + "1,Truce,ROS219,Rainbow Foil,,")[1]                               # no variant: the regular one
    assert line.exact and line.skus[0]["sku_id"] == "fab:p3b"
    assert found(cards, "3x Truce (blue) (ROS219)")[1].skus[0]["sku_id"] == "fab:p3a"


def test_two_catalogue_rows_for_one_marvel_are_one_card(cards):
    cards.execute("UPDATE printing SET tcgplayer_id = '577788' WHERE collector_number = 'ROS254'")
    offer(cards, "fab:p2b", "guf", "sell", 200.0)
    head = "Name,Set code,Finish,Printing\n"
    line = price(cards, head + '"Briar, Warden of Thorns",ROS254,Cold Foil,Regular')[0]
    assert line.exact and line.ask.price == 200.0
    assert price(cards, "Qty,SKU\n1,fab:p2a")[0].ask.price == 200.0


def test_a_name_in_both_games_goes_to_the_game_of_the_list(cards):
    assert found(cards, "1 Truce")[1].skus[0]["game"] == "mtg"
    assert "FaB has a card with this name too" in found(cards, "1 Truce")[1].notes()
    assert found(cards, "3x Truce (blue)")[1].skus[0]["game"] == "fab"
    assert found(cards, "Name,Game\nTruce,FaB")[1].skus[0]["game"] == "fab"
    assert found(cards, "1 Truce (ROS)")[1].skus[0]["game"] == "fab"


def test_any_printing_keeps_the_card_and_the_finish(cards):
    skus, _ = found(cards, "1 Watery Grave (TRK) 260 *F*", any_printing=True)
    assert skus == [("trk", "260", "foil"), ("trk", "300", "foil"), ("trk", "400", "foil")]
    skus, _ = found(cards, f"SKU,Qty\n{sku(cards, 'Watery Grave', 'trk', '400', 'foil')},1", any_printing=True)
    assert len(skus) == 3


# ---------------------------------------------------------------- prices


def test_lowest_sale_and_highest_bid(cards):
    s = sku(cards, "Beast Within", "tsr", "190")
    other = sku(cards, "Beast Within", "tsr", "390")
    offer(cards, s, "ronin", "sell", 8.0)
    offer(cards, s, "guf", "sell", 5.0, condition="ANY")       # ungraded: only if there is no near mint copy
    offer(cards, s, "area52", "sell", 6.0)
    offer(cards, s, "shuffled", "sell", 1.0, qty=0)            # sold out
    offer(cards, s, "tcgplayer", "sell", 2.0)                  # overseas anchor
    offer(cards, other, "area52", "sell", 3.0)
    offer(cards, s, "mtgmate", "buy_cash", 2.0, qty=1, credit=2.5)
    offer(cards, s, "gameology", "buy_cash", 1.5)
    offer(cards, s, "goodgames", "buy_cash", 9.0, qty=0)       # not buying
    line = price(cards, "1 Beast Within (TSR) 190")[0]
    assert (line.ask.price, line.ask.store, line.ask.url) == (6.0, "Area 52", "https://area52.example/1")
    assert (line.bid.price, line.bid.store, line.bid.credit) == (2.0, "MTG Mate", 2.5)
    assert line.bid_share == pytest.approx(1 / 3)

    line = price(cards, "4 Beast Within")[0]                   # any printing: cheapest sale, but bids are not a promise
    assert (line.ask.price, line.ask.printing) == (3.0, "TSR #390")
    assert line.bid.price == 2.0 and line.sell == [] and line.bid_share is None
    assert "bid is for TSR #190 nonfoil" in line.notes()


def test_the_higher_of_two_bids_from_one_store(cards):
    s = sku(cards, "Beast Within", "tsr", "190")
    for key, p in (("a", 1.0), ("b", 3.0), ("c", 2.0)):
        offer(cards, s, "mtgmate", "buy_cash", p, qty=4, key=key)
    assert price(cards, "1 Beast Within (TSR) 190")[0].bid.price == 3.0


def test_quantities_follow_stock_and_buy_limits(cards):
    s = sku(cards, "Beast Within", "tsr", "190")
    offer(cards, s, "mtgmate", "sell", 1.0, qty=3)
    offer(cards, s, "ronin", "sell", 2.0)
    offer(cards, s, "mtgmate", "buy_cash", 0.5, qty=3)
    a, b = price(cards, "2 Beast Within (TSR) 190\n2 Beast Within (TSR) 190")
    assert [(o.site, n) for o, n in a.buy] == [("mtgmate", 2)]
    assert [(o.site, n) for o, n in b.buy] == [("mtgmate", 1), ("ronin", 1)]      # the first line took two of the three
    assert "buy 1 at MTG Mate 1.00, 1 at Ronin Games 2.00" in b.notes() and "stores want 1 of 2" in b.notes()
    s = cardlist.summarise([a, b])
    assert (s.buy_total, s.buy_cards, s.sell_total, s.sell_cards) == (5.0, 4, 1.5, 3)
    assert s.buy_stores[0][:3] == ("MTG Mate", 3, 3.0)


def test_played_copies_only_when_there_is_no_near_mint_one(cards):
    s = sku(cards, "Beast Within", "tsr", "190")
    offer(cards, s, "ronin", "sell", 4.0, condition="LP")
    offer(cards, s, "guf", "sell", 3.0, condition="ANY")
    line = price(cards, "1 Beast Within (TSR) 190")[0]
    assert (line.ask.price, line.ask.condition) == (3.0, "ANY")


def test_a_card_sold_only_in_foil_is_for_sale(cards):
    """Crown of Providence, 24 Dec: three stores had it in cold foil and the list said not for sale."""
    offer(cards, "fab:p3b", "ronin", "sell", 9.0)
    offer(cards, "fab:p3a", "mtgmate", "buy_cash", 1.0)
    line = price(cards, "1 Truce (blue)")[0]
    assert (line.ask.price, line.shown["finish"], line.notes()) == (9.0, "rainbow", "only foil is for sale: ROS219 rainbow")
    assert line.bid.price == 1.0 and line.bid_share is None                              # the bid is for the plain card
    assert price(cards, "1 Truce (blue) (ROS219)", any_printing=True)[0].ask.price == 9.0
    assert price(cards, "1 Truce (blue) (ROS219)")[0].ask is None                         # this one names its printing
    assert cardlist.summarise([line]).not_for_sale == []
    offer(cards, "fab:p3a", "guf", "sell", 20.0)
    assert price(cards, "1 Truce (blue)")[0].ask.price == 20.0                            # the plain card, once there is one


# ---------------------------------------------------------------- output


def test_summary(cards):
    offer(cards, sku(cards, "Beast Within", "tsr", "190"), "ronin", "sell", 8.0)
    text = "2 Beast Within (TSR) 190\n1 Stensia Uprising\n1 Nonsense Card"
    out = cardlist.summary_text("Moxfield list", price(cards, text))
    assert "4 cards on 3 lines, read as a Moxfield list" in out
    assert "16.00   2 of 4 cards are for sale" in out
    assert "line 3: 1 Nonsense Card" in out and "line 2: Stensia Uprising" in out
    assert "Ronin Games" in out
    assert cardlist.summary_text("Moxfield list", []) == "No cards found in that text."


def test_the_output_can_be_pasted_back(cards):
    offer(cards, sku(cards, "Beast Within", "tsr", "190"), "ronin", "sell", 8.0)
    text = "2 Beast Within (TSR) 190 *F*\n1 Beast Within\n3 Truce (blue)\n1 Stensia Uprising (VOW) 999\n1 Nonsense, Card"
    first = price(cards, text)
    for d in (",", "\t"):
        out = cardlist.to_text(first, d)
        again = cardlist.parse(out)
        assert again.format == cardlist.TABLE
        second = cardlist.price_list(cards, again)
        assert [[r["sku_id"] for r in x.skus] for x in second] == [[r["sku_id"] for r in x.skus] for x in first]
        assert [x.item.qty for x in second] == [2, 1, 3, 1, 1]
        assert cardlist.to_text(second, d).splitlines()[:5] == out.splitlines()[:5]


def test_csv_file_opens_in_excel(cards, tmp_path):
    cards.execute("UPDATE printing SET name = '+2 Mace', name_norm = '2 mace', front_norm = '2 mace' WHERE name = 'Stensia Uprising'")
    lines = price(cards, "1 +2 Mace (VOW) 180\n1 Khârn the Betrayer (40K) 79")
    cardlist.write_csv(lines, tmp_path / "out.csv")
    raw = (tmp_path / "out.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw and b"\r\r" not in raw
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0]["Name"] == "'+2 Mace" and rows[1]["Name"] == "Khârn the Betrayer"      # not run as a formula
    assert price(cards, raw.decode("utf-8-sig"))[0].exact


def test_command_line(cards, tmp_path, capsys):
    path = cards.execute("PRAGMA database_list").fetchone()[2]
    (tmp_path / "list.txt").write_text("1 Beast Within (TSR) 190\n", encoding="utf-8")
    assert cli.main(["--db", path, "list", str(tmp_path / "list.txt"), "--out", str(tmp_path / "o.csv")]) == 0
    assert "1 card on 1 line" in capsys.readouterr().out
    assert (tmp_path / "o.csv").is_file()
