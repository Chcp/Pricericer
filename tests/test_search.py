"""Tests for card search: which results come first, and the best sale price and bid of each printing."""

from pricer.importers.common import ImportWriter, Price, RawListing
from pricer.search import headline, search
from pricer.util import norm_name


def add_card(con, name, number="1", sell=1.0):
    pid = f"mtg:{name}:{number}"
    con.execute("INSERT INTO printing (printing_id, game, set_code, collector_number, name, name_norm, front_norm, finishes) "
                "VALUES (?, 'mtg', 'tst', ?, ?, ?, ?, 'nonfoil')",
                (pid, number, name, norm_name(name), norm_name(name.split(" // ")[0])))
    con.execute("INSERT INTO sku (sku_id, printing_id, game, finish) VALUES (?, ?, 'mtg', 'nonfoil')", (f"{pid}:nonfoil", pid))
    w = ImportWriter(con, "ronin", "mtg", "test")
    listing = w.write(RawListing(f"shopify:{pid}", name, prices=[Price("sell", sell, None)]))
    con.execute("INSERT INTO listing_match (listing_id, sku_id, status, matched_at) VALUES (?, ?, 'matched', '')",
                (listing, f"{pid}:nonfoil"))
    w.finish()


def test_the_card_asked_for_comes_first(con):
    for name in ("Absolute Ringer", "Sol Ring Token", "Urza's Sol Ring", "Sol Ring"):
        add_card(con, name)
    assert [d["name"] for d in search(con, "sol ring")] == ["Sol Ring", "Sol Ring Token", "Urza's Sol Ring", "Absolute Ringer"]
    assert [d["name"] for d in search(con, "sol ring", limit=2)] == ["Sol Ring", "Sol Ring Token"]


def test_the_front_face_of_a_two_faced_card_counts_as_its_name(con):
    add_card(con, "A Blaze of Glory")
    add_card(con, "Blaze // Ice")
    assert [d["name"] for d in search(con, "blaze")] == ["Blaze // Ice", "A Blaze of Glory"]


def test_results_carry_the_set_name(con):
    add_card(con, "Sol Ring")
    con.execute("INSERT INTO card_set (game, set_code, name, name_norm) VALUES ('mtg', 'tst', 'Test Set', 'test set')")
    (d,) = search(con, "sol ring")
    assert d["set_name"] == "Test Set"


def test_headline_takes_near_mint_first_and_skips_references_and_closed_offers():
    d = {"sites": {"lp": {"sell": (2.0, 1, "AUD")}, "nm": {"sell": (3.0, None, "AUD")}, "us": {"sell": (0.5, None, "USD")},
                   "gone": {"sell": (1.0, 0, "AUD")}, "buys": {"buy_cash": (0.8, 2, "AUD")},
                   "full": {"buy_cash": (0.9, 0, "AUD")}},
         "conditions": {"lp": "LP", "nm": "NM"}, "anchors": {"us"},
         "site_names": {s: s for s in ("lp", "nm", "us", "gone", "buys", "full")}}
    assert headline(d) == ("nm", "buys")
    del d["sites"]["nm"]
    assert headline(d) == ("lp", "buys")
    assert headline({"sites": {}, "conditions": {}, "anchors": set(), "site_names": {}}) == (None, None)
