"""US market prices (TCGplayer through TCGCSV) and the exchange rate. Samples have the form TCGCSV gave on 24 Dec 2026."""

import argparse

import pytest

from pricer import cardlist, cli, db, fx
from pricer.catalog import fabcube
from pricer.importers.common import ImportWriter, Price, RawListing
from pricer.match.engine import match_listings
from pricer.scrape import tcgcsv
from pricer.scrape.shopify import Client, CollectionGone, StoreError
from pricer.search import (aud_rates, best_bid_sites, format_results, in_aud, lowest_ask_sites, ordered_sites, search,
                           site_label)


def product(pid, name, number=None):
    data = [{"name": "Rarity", "value": "Majestic"}] + ([{"name": "Number", "value": number}] if number else [])
    return {"productId": pid, "name": name, "url": f"https://www.tcgplayer.com/product/{pid}/x", "extendedData": data}


def price(pid, market, kind="Normal"):
    return {"productId": pid, "lowPrice": 0.1, "midPrice": 9.0, "marketPrice": market, "subTypeName": kind}


GROUPS = {"results": [{"groupId": 1, "name": "Welcome to Rathe", "abbreviation": "WTR"},
                      {"groupId": 2, "name": "Rosetta", "abbreviation": "ROS"},
                      {"groupId": 3, "name": "Announced, nothing in it", "abbreviation": ""}]}


def files():
    return {
        "/last-updated.txt": "2026-12-23T20:06:05+0000\n",
        "/tcgplayer/62/groups": GROUPS,
        "/tcgplayer/62/1/products": {"results": [product(100, "Spinal Crush (Red)", "WTR044"), product(101, "Booster Box")]},
        "/tcgplayer/62/1/prices": {"results": [
            price(100, 40.0, "1st Edition Normal"), price(100, 20.0, "Unlimited Edition Normal"),
            price(100, 30.0, "Unlimited Edition Rainbow Foil"), price(101, 500.0)]},
        "/tcgplayer/62/2/products": {"results": [
            product(200, "Truce (Blue)", "ROS219"), product(201, "Truce (Blue) (Extended Art)", "ROS219"),
            product(202, "Truce (Blue) (Chinese Alternate Art)", "ROS219"), product(203, "Briar, Warden of Thorns", "ROS254")]},
        "/tcgplayer/62/2/prices": {"results": [
            price(200, 35.67), price(200, 41.0, "Rainbow Foil"), price(201, 60.0, "Rainbow Foil"), price(202, 5.0),
            price(203, None, "Cold Foil")]},
    }


class Mirror(Client):
    def __init__(self, answers, asked=None):
        self.answers, self.asked = answers, [] if asked is None else asked

    def __call__(self, store, stop=None, interval=0, max_seconds=0):
        assert interval >= 0.1                                    # what TCGCSV asks for
        return self

    def get(self, path):
        self.asked.append(path)
        a = self.answers.get(path, CollectionGone("not there"))
        if isinstance(a, Exception):
            raise a
        return a

    text = get


@pytest.fixture
def cards(con, fab_files):
    fabcube.load(con, *fab_files)
    con.execute("UPDATE printing SET tcgplayer_id = '100' WHERE collector_number = 'WTR044'")
    con.commit()
    return con


def read(con, answers=None):
    mirror = Mirror(answers or files())
    res = tcgcsv.update_reference(con, client_factory=mirror, log=lambda _t: None)
    match_listings(con, rematch=False, retry_open=True)
    return res, mirror.asked


def usd(con, name):
    return {d["sku_id"]: d["sites"]["tcgplayer"]["sell"] for d in search(con, name) if "tcgplayer" in d["sites"]}


def test_market_prices_reach_the_right_printing(cards):
    res, _ = read(cards)
    assert (res.complete, res.listings, res.unpriced, res.problems) == (True, 6, 1, [])
    # by product id: edition and foiling pick the printing
    assert usd(cards, "spinal crush") == {"fab:p1a": (40.0, None, "USD"), "fab:p1b": (20.0, None, "USD"),
                                         "fab:p1c": (30.0, None, "USD")}
    methods = {r[0] for r in cards.execute("SELECT m.method FROM listing_match m JOIN listing l USING (listing_id) "
                                           "WHERE l.raw_set_code = 'WTR'")}
    assert methods == {"tcgplayer_id"}
    # no product id in the catalogue: by card number, and the Chinese print is not taken for the English one
    assert usd(cards, "truce") == {"fab:p3a": (35.67, None, "USD"), "fab:p3b": (41.0, None, "USD"),
                                  "fab:p3c": (60.0, None, "USD")}


def test_one_product_id_shared_by_two_art_versions_is_told_apart(cards):
    cards.execute("UPDATE printing SET tcgplayer_id = '200' WHERE collector_number = 'ROS219'")
    read(cards)
    assert usd(cards, "truce")["fab:p3b"][0] == 41.0


def test_a_days_prices_are_read_once(cards):
    read(cards)
    res, asked = read(cards)
    assert res.fresh and asked == ["/last-updated.txt"]
    later = files()
    later["/last-updated.txt"] = "2026-12-24T20:06:05+0000\n"
    later["/tcgplayer/62/2/prices"]["results"][0]["marketPrice"] = 30.0
    later["/tcgplayer/62/1/prices"]["results"].pop(0)
    cards.execute("UPDATE observation SET last_seen = '2026-12-24T00:00:00+00:00'")
    res, _ = read(cards, later)
    assert (res.changed, res.retired) == (1, 1)
    assert usd(cards, "truce")["fab:p3a"][0] == 30.0
    assert "fab:p1a" not in usd(cards, "spinal crush")           # no market price any more: not an old one


def test_a_failed_read_keeps_the_prices_and_is_tried_again(cards):
    read(cards)
    cards.execute("UPDATE observation SET last_seen = '2026-12-24T00:00:00+00:00'")
    broken = files()
    broken["/last-updated.txt"] = "2026-12-24T20:06:05+0000\n"
    broken["/tcgplayer/62/1/products"] = StoreError("no usable answer after 4 tries (HTTP 403)")
    res, _ = read(cards, broken)
    assert not res.complete and "PARTIAL" in res.line() and res.retired == 0
    assert usd(cards, "spinal crush")["fab:p1a"][0] == 40.0
    assert not read(cards, broken)[0].fresh                      # not noted as read


def test_two_failures_in_a_row_end_the_read(cards):
    refusing = files()
    for n in (1, 2):
        refusing[f"/tcgplayer/62/{n}/products"] = StoreError("refused")
    res, asked = read(cards, refusing)
    assert "/tcgplayer/62/3/products" not in asked and "NOT READ" in res.line()


def test_market_price_is_a_reference_not_a_store(cards):
    read(cards)
    w = ImportWriter(cards, "guf", "fab", "t")
    w.write(RawListing("a", "Truce", raw_collector_number="ROS219", prices=[Price("sell", 90.0, None)]))
    w.finish()
    w = ImportWriter(cards, "ronin", "fab", "t")
    w.write(RawListing("a", "Truce", raw_collector_number="ROS219", prices=[Price("sell", 99.0, None), Price("buy_cash", 50.0, 1)]))
    w.finish()
    match_listings(cards, rematch=False)
    d = next(d for d in search(cards, "truce") if d["sku_id"] == "fab:p3a")
    assert ordered_sites(d) == ["guf", "ronin", "tcgplayer"]     # last, though 35.67 is the smallest number
    assert lowest_ask_sites(d) == ["guf"] and best_bid_sites(d) == ["ronin"]
    assert site_label(d, "tcgplayer") == "TCGplayer (US market)" and site_label(d, "guf") == "Guf"
    line = cardlist.price_list(cards, cardlist.parse("1x Truce (ROS219)"))[0]
    assert [o.site for o in line.asks] == ["guf", "ronin"]
    text = format_results([d], {"USD": 1.5})
    assert "A$53.51 (US$35.67)" in text and "sell AUD 90.00" in text


def test_prices_in_usd_show_aud_first():
    assert in_aud((1234.5, None, "USD"), {"USD": 1.5}) == "A$1,851.75 (US$1,234.50)"
    assert in_aud((35.67, None, "USD"), {}) == "US$35.67"        # no rate yet


def test_exchange_rate(con):
    assert fx.latest_rate(con) is None and aud_rates(con) == {}
    asked = []

    def answer(rate, date):
        return lambda url: asked.append(url) or {"date": date, "base": "USD", "quote": "AUD", "rate": rate}
    assert fx.update_rate(con, fetch=answer(1.54, "2026-12-24")) == (1.54, "2026-12-24")
    fx.update_rate(con, fetch=answer(1.50, "2026-12-17"))
    assert asked[0] == "https://api.frankfurter.dev/v2/rate/usd/aud"
    assert fx.latest_rate(con) == (1.54, "2026-12-24") and aud_rates(con) == {"USD": 1.54}
    for bad in (answer(154.0, "2026-12-25"), lambda url: {"message": "not found"}, lambda url: []):
        with pytest.raises(ValueError):
            fx.update_rate(con, fetch=bad)
    assert fx.latest_rate(con)[0] == 1.54


def _args(path, **kw):
    return argparse.Namespace(**{"db": str(path), "store": None, "game": None, "max_pages": 100, "no_catalogue": True,
                                 "slow_minutes": 0, **kw})


def test_update_stores_includes_the_market_prices(tmp_path, fab_files, monkeypatch, capsys):
    path = tmp_path / "p.db"
    con = db.connect(path)
    fabcube.load(con, *fab_files)
    con.close()
    read_stores = []
    monkeypatch.setattr("pricer.scrape.update.update_stores", lambda con, ids, games, max_pages: read_stores.append(ids) or [])
    real = tcgcsv.update_reference
    monkeypatch.setattr("pricer.scrape.tcgcsv.update_reference", lambda con: real(con, client_factory=Mirror(files())))
    monkeypatch.setattr("pricer.fx.update_rate", lambda con: (_ for _ in ()).throw(OSError("offline")))

    assert cli.cmd_update_stores(_args(path, store=["tcgplayer"])) == 0
    out = capsys.readouterr().out
    assert read_stores == [] and "6 market prices in USD" in out and "prices show in USD only" in out
    assert "6 newly matched" in out
    assert cli.cmd_update_stores(_args(path)) == 0
    assert read_stores == [[]] and "already up to date" in capsys.readouterr().out
    cli.cmd_update_stores(_args(path, game="mtg"))
    cli.cmd_update_stores(_args(path, store=["guf"]))
    cli.cmd_update_stores(_args(path, max_pages=1))              # a quick test
    assert "US market" not in capsys.readouterr().out


def test_one_market_price_for_each_printing(cards):
    """Seen live on 24 Dec 2026: a US$17.45 promo and a US$0.24 card on one printing, and a two-card token beside its half."""
    more = files()
    more["/tcgplayer/62/1/products"]["results"].append(product(110, "Spinal Crush (Red) - FAB442", "WTR044"))
    more["/tcgplayer/62/1/prices"]["results"].append(price(110, 1.0, "Unlimited Edition Normal"))
    more["/tcgplayer/62/2/products"]["results"] += [product(210, "Truce // Marked", "ROS219"), product(211, "Truce (Blue) - Pack", "ROS219")]
    more["/tcgplayer/62/2/prices"]["results"] += [price(210, 2.0), price(211, 70.0, "Rainbow Foil")]
    read(cards, more)
    assert usd(cards, "spinal crush")["fab:p1b"][0] == 20.0       # the product id wins over the card number
    assert usd(cards, "truce") == {"fab:p3a": (35.67, None, "USD"), "fab:p3b": (41.0, None, "USD"), "fab:p3c": (60.0, None, "USD")}
    asked = {r[0]: r[1] for r in cards.execute("SELECT l.raw_title, m.reason FROM listing l JOIN listing_match m USING (listing_id) "
                                               "WHERE m.status = 'review'")}
    assert asked["Spinal Crush (Red) - FAB442"] == "Spinal Crush (Red) fits this printing better"
    match_listings(cards, game="fab")                             # a full re-match ends the same way
    assert usd(cards, "spinal crush")["fab:p1b"][0] == 20.0


def test_a_persons_choice_of_market_price_stays(cards):
    read(cards)
    from pricer.match.engine import apply_review
    other = cards.execute("SELECT listing_id FROM listing WHERE raw_finish = '1st Edition Normal'").fetchone()[0]
    apply_review(cards, other, "fab:p1b")
    match_listings(cards, game="fab")
    assert usd(cards, "spinal crush")["fab:p1b"][0] == 40.0


def test_a_product_id_on_the_wrong_card_is_not_followed(cards):
    """The catalogue gave Tiara of Suspense (SUP272) the product id of Virtuoso Bodice (SUP273)."""
    cards.execute("UPDATE printing SET tcgplayer_id = '100' WHERE collector_number = 'ROS219'")
    cards.execute("UPDATE printing SET tcgplayer_id = '200' WHERE collector_number = 'WTR044'")
    read(cards)
    assert usd(cards, "spinal crush")["fab:p1b"][0] == 20.0 and usd(cards, "truce")["fab:p3a"][0] == 35.67


def test_same_number_but_another_name_is_left_to_a_person(cards):
    renamed = files()
    renamed["/tcgplayer/62/1/products"]["results"][0]["name"] = "Prism, Advent of Thrones"
    read(cards, renamed)
    assert usd(cards, "spinal crush") == {}


def test_the_listing_with_the_printings_own_art_and_name_is_kept(cards):
    cards.execute("UPDATE printing SET tcgplayer_id = '220' WHERE printing_id = 'fab:p3c'")     # the plain product's id
    cards.execute("UPDATE printing SET tcgplayer_id = '221' WHERE printing_id = 'fab:p3a'")     # a two-card token's id
    cards.execute("DELETE FROM sku WHERE sku_id = 'fab:p3b'")
    cards.execute("DELETE FROM printing WHERE printing_id = 'fab:p3b'")
    more = files()
    rosetta = "/tcgplayer/62/2/"
    more[rosetta + "products"]["results"] += [product(220, "Truce (Blue)", "ROS219"), product(221, "Truce // Marked", "ROS219")]
    more[rosetta + "prices"]["results"] = [price(200, 35.67), price(221, 2.0), price(201, 60.0, "Rainbow Foil"),
                                           price(220, 41.0, "Rainbow Foil")]
    read(cards, more)
    assert usd(cards, "truce") == {"fab:p3a": (35.67, None, "USD"), "fab:p3c": (60.0, None, "USD")}


@pytest.mark.parametrize("title,number,same", [
    ("Spinal Crush (Red)", "WTR044", True),
    ("Spinal Crush", "XTR044", True),                     # another set code for the same deck
    ("Spinal Crash", "XTR044", False),                    # ... but only with the very same name
    ("Spinal Crush (Red)", "WTR045", False),              # the neighbouring card
    ("Spinal Crush (Yellow) - WTR044", "WTR043", True),   # the title has the right number
    ("Spinal Crush - WTR 044", "WTR044", True),
    ("Spinal", "WTR044", True), ("Spinal Crush, Breaker of Backs", "WTR044", True),
    ("Spinal Crush // Bravo", "WTR044 // WTR038", True),
    ("Prism, Advent of Thrones", "WTR044", False),
])
def test_when_a_product_id_is_believed(cards, title, number, same):
    from pricer.match.catalogue import Catalogue
    from pricer.match.fab import FabMatcher

    res = FabMatcher(Catalogue(cards, "fab")).match(title, raw_finish="Unlimited Edition Rainbow Foil", raw_collector_number=number,
                                                    tcgplayer_id="100")
    assert (res.method == "tcgplayer_id") is same, res
