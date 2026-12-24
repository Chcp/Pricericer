"""Collecting store sale prices: reading products, paging, marking what has sold, and showing it in the search."""

import datetime as dt
import json
import re
import sqlite3
import threading
import urllib.error

import pytest

from pricer import db, schedule
from pricer.catalog import scryfall
from pricer.importers.common import ImportWriter, Price, RawListing
from pricer.match.catalogue import Catalogue
from pricer.match.engine import match_listings
from pricer.match.mtg import MtgMatcher
from pricer.match.setnames import candidates
from pricer.match.variants import normalize_collector_number
from pricer.scrape import shopify, update
from pricer.scrape.parse import condition, parse
from pricer.scrape.shopify import Client, CollectionGone, StoreError
from pricer.search import condition_label, format_results, lowest_ask_sites, ordered_sites, search
from pricer.stores import BY_ID, STORES
from tests.store_samples import FAB, MTG, product

# ---- reading a product ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sample", MTG, ids=lambda s: f"{s[0]}: {s[1][:40]}")
def test_mtg_product(sample):
    got = parse(BY_ID[sample[0]], "mtg", product(sample))
    assert [(normalize_collector_number(x.raw_collector_number), x.raw_finish, {p.condition: p.price for p in x.prices})
            for x in got] == [(num, fin, prices) for _set, num, fin, prices in sample[6]]
    for x in got:
        assert x.raw_set_code or x.raw_set
        assert "(" not in x.raw_title and "[" not in x.raw_title
        if x.raw_set_code:
            assert x.raw_set_code.lower() == sample[6][0][0]


@pytest.mark.parametrize("sample", FAB, ids=lambda s: f"{s[0]}: {s[1][:40]}")
def test_fab_product(sample):
    names = {"standard": "Normal", "rainbow": "Rainbow Foil", "cold": "Cold Foil"}
    got = parse(BY_ID[sample[0]], "fab", product(sample))
    assert [(x.raw_collector_number, x.raw_finish, {p.condition: p.price for p in x.prices}) for x in got] == \
        [(s + num, names[fin], prices) for s, num, fin, prices in sample[6]]


def mtg(store="ronin", title="Skullclamp [Darksteel]", variants=(("Near Mint", "5.00", "DST-140-EN-NF-1"),), kind="MTG Single",
        tags=(), pid=1, available=True):
    p = product((store, title, "Magic: The Gathering", kind, list(tags), list(variants), None), pid)
    for v in p["variants"]:
        v["available"] = available
    return p


@pytest.mark.parametrize("title, expected", [
    ("Locust Swarm  (Mirage)", ("Locust Swarm", "Mirage", None, "nonfoil")),
    ("Mana Leak  (Arena Promos)  - Foil", ("Mana Leak", "Arena Promos", "Foil", "foil")),
    ("Forest (Full Art)  (Zendikar)", ("Forest", "Zendikar", "Full Art", "nonfoil")),
    ("Plains  (Planechase (2012 Edition))", ("Plains", "Planechase (2012 Edition)", None, "nonfoil")),
])
def test_good_games_titles_without_a_number_or_tags(title, expected):
    """The in-stock query gives no tags, so the set has to come from the title."""
    (x,) = parse(BY_ID["ggadelaide"], "mtg", mtg(title=title, variants=[("NM", "1.00", "aa_bb")], kind="Magic: The Gathering TCG"))
    assert (x.raw_title, x.raw_set, x.raw_variant, x.raw_finish) == expected


def test_fab_editions_and_art_from_the_sku():
    def one(title, variant, sku):
        p = product(("inngames", title, "Flesh and Blood", "Flesh And Blood Single", [], [(variant, "3.00", sku)], None))
        (x,) = parse(BY_ID["inngames"], "fab", p)
        return x.raw_title, x.raw_collector_number, x.raw_finish, x.raw_variant
    assert one("Snatch (Red) [U-WTR167] (Welcome to Rathe Unlimited)  Unlimited Normal", "Near Mint", "U-WTR167-C-EN-UNO-1") \
        == ("Snatch (Red)", "WTR167", "Normal", "unlimited")
    assert one("Arcanite Skullcap [Arcane Rising]", "Near Mint 1st Edition Cold Foil", "FAB-EN-ARC-ARC005-1EC-1") \
        == ("Arcanite Skullcap", "ARC005", "Cold Foil", "1st edition")
    assert one("Gravy Bones [High Seas]", "Near Mint Cold Foil", "FAB-EN-98DB-SEA121_MV-CF-1")[3] == "Marvel"


def test_what_is_left_out():
    store = BY_ID["ronin"]
    assert parse(store, "mtg", mtg(available=False)) == []                                    # sold out
    assert parse(store, "mtg", mtg(variants=[("Near Mint", "0.00", "DST-140-EN-NF-1")])) == []
    assert parse(store, "mtg", mtg(variants=[("Near Mint", "5.00", "DST-140-JA-NF-1")])) == []   # Japanese copy
    assert parse(store, "mtg", mtg(variants=[("Near Mint Non English", "5.00", "")])) == []
    assert parse(store, "mtg", mtg(title="Skullclamp - Darksteel - Near Mint, Italian")) == []
    assert parse(store, "mtg", mtg(title="Skullclamp (Signed) [Darksteel]")) == []
    assert parse(store, "mtg", mtg(title="Darksteel Booster Box", kind="Sealed Product")) == []
    assert parse(store, "fab", mtg(title="Playmat with a dragon", variants=[("Default Title", "30", "MAT-1")])) == []


def test_titles_the_first_live_run_got_wrong():
    def mtg_one(title):
        (x,) = parse(BY_ID["cardhub"], "mtg", mtg(title=title, variants=[("Near Mint", "5.00", "370708")]))
        return x.raw_title, x.raw_set, x.raw_collector_number, x.raw_variant
    assert mtg_one("Orcish Bowmasters (Borderless) (Surge Foil) (59) (The Hobbit: Eternal - Legal)") \
        == ("Orcish Bowmasters", "The Hobbit: Eternal - Legal", "59", "Borderless, Surge Foil")
    assert mtg_one("Patriotic Shield - Sword of Fire and Ice (Borderless) (100) (Marvel Universe Eternal-Legal)") \
        == ("Patriotic Shield - Sword of Fire and Ice", "Marvel Universe Eternal-Legal", "100", "Borderless")
    assert parse(BY_ID["ronin"], "mtg", mtg(title="HULK SMASH! Art Card (10) [Art Series: Marvel Super Heroes]")) == []

    def fab(title):
        p = product(("cherry", title, "FAB", "Singles", [], [("Near Mint", "3.00", "FAB-OUT057-N-COMMON-1")], None))
        return [x.raw_title for x in parse(BY_ID["cherry"], "fab", p)]
    assert fab("[] Bonds Of Ancestry Yellow (#OUT057) - Common - FAB Outsiders") == ["Bonds Of Ancestry (Yellow)"]
    assert fab("[] Playset 3 3x Surging Strike Yellow (#OUT084) - Common - FAB Outsiders") == []   # a price for three


def test_prerelease_and_promo_pack_copies_share_a_number(con, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    m = MtgMatcher(Catalogue(con, "mtg"))

    def number(set_name):
        r = m.match("The Book of Exalted Deeds", "PAFR", set_name, "foil", None, "4")
        row = con.execute("SELECT collector_number FROM printing WHERE printing_id = ?", (r.printing_id,)).fetchone()
        return r.status, row[0]
    assert number("Adventures in the Forgotten Realms Prerelease Promos") == ("matched", "4s")
    assert number("Promo Pack: Adventures in the Forgotten Realms") == ("matched", "4p")


def test_variant_words_inside_the_name_and_a_plain_foil_label(con, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    m = MtgMatcher(Catalogue(con, "mtg"))

    def number(*a):
        r = m.match(*a)
        row = con.execute("SELECT collector_number FROM printing WHERE printing_id = ?", (r.printing_id,)).fetchone()
        return r.status, row and row[0]
    assert number("Stensia Uprising Extended Art", "VOW", None, "nonfoil", None, "350") == ("matched", "350")
    assert number("Stensia Uprising Extended Art", "VOW", None, "nonfoil") == ("matched", "350")
    assert number("Stensia Uprising", "VOW", None, "foil", "Foil") == ("matched", "180")


def test_conditions_share_a_listing_and_keep_the_cheapest():
    p = mtg(variants=[("Near Mint", "5.00", "DST-140-EN-NF-1"), ("Near Mint", "4.50", "DST-140-EN-NF-1"),
                      ("Lightly Played", "4.00", "DST-140-EN-NF-2"), ("Near Mint Foil", "50.00", "DST-140-EN-FO-1")])
    plain, foil = parse(BY_ID["ronin"], "mtg", p)
    assert {x.condition: x.price for x in plain.prices} == {"NM": 4.5, "LP": 4.0}
    assert (foil.raw_finish, foil.prices[0].price, foil.prices[0].qty) == ("foil", 50.0, None)
    assert plain.site_key != foil.site_key


@pytest.mark.parametrize("text, code", [("Near Mint Foil", "NM"), ("Lightly Played", "LP"), ("Heavily Played", "HP"),
                                        ("Moderately Played", "MP"), ("Damaged", "DMG"), ("NM", "NM"), ("Geelong", None)])
def test_condition(text, code):
    assert condition(text) == code


# ---- set names --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("store_name, expected", [
    ("Commander: Kaldheim", ("name", "kaldheim commander")), ("Universes Beyond: Fallout", ("name", "fallout")),
    ("Promo Pack: Bloomburrow", ("promos-of", "bloomburrow")), ("Magic 2015 (M15)", ("code", "m15")),
    ("The List Reprints", ("code", "plst")), ("The Hobbit: Eternal-Legal", ("code", "hoc")),
    ("Bloomburrow Special Guests", ("code", "spg")), ("Mystery Booster", ("code", "plst")),
    ("March of the Machine: Multiverse Legends", ("name", "multiverse legends")),
])
def test_store_set_names(store_name, expected):
    assert expected in candidates(store_name)


def test_commander_deck_sets_are_not_their_main_set():
    got = candidates("Commander: Streets of New Capenna")
    assert ("commander-of", "streets of new capenna") in got and ("name", "streets of new capenna") not in got
    assert ("name", "the hobbit") not in candidates("Art Series: The Hobbit")


def test_set_names_the_catalogue_writes_differently():
    assert ("promos-of", "ravnica allegiance promos") in candidates("Promo Pack: Ravnica Allegiance Promos")
    assert ("name", "ravnica allegiance promos") in candidates("Promo Pack: Ravnica Allegiance Promos")
    assert ("name", "modern masters 2015") in candidates("Modern Masters (2015 Edition)")
    assert ("name", "magic 2010") in candidates("Magic 2010 Core Set")


def test_a_promo_heading_needs_the_collector_number(con, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    con.execute("UPDATE card_set SET set_type = 'promo' WHERE set_code IN ('pafr', 'plci')")
    m = MtgMatcher(Catalogue(con, "mtg"))
    r = m.match("Cavern of Souls", None, "Prerelease Cards", "foil", None, "269s")
    p = con.execute("SELECT set_code, collector_number FROM printing WHERE printing_id = ?", (r.printing_id,)).fetchone()
    assert r.status == "matched" and tuple(p) == ("plci", "269s")
    assert m.match("Cavern of Souls", None, "Prerelease Cards", "foil").status == "review"
    assert m.match("Sol Ring", None, "Prerelease Cards", "foil", None, "217").status == "unmatched"


# ---- fetching ---------------------------------------------------------------------------------------------------


def test_client_retries_and_waits_as_told(monkeypatch):
    c = Client(BY_ID["ronin"], interval=0)
    waits, answers = [], [urllib.error.HTTPError("u", 429, "slow down", {"Retry-After": "7"}, None), {"products": []}]
    monkeypatch.setattr(c, "_wait", waits.append)

    def fetch(url):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(c, "_fetch", fetch)
    assert c.get("/x") == {"products": []}
    assert 7 in waits


def test_client_slows_down_and_gives_up(monkeypatch):
    c = Client(BY_ID["ronin"], interval=1)
    monkeypatch.setattr(c, "_wait", lambda s: None)
    monkeypatch.setattr(c, "_fetch", lambda url: (_ for _ in ()).throw(urllib.error.HTTPError("u", 429, "slow", {}, None)))
    with pytest.raises(StoreError, match="429"):
        c.get("/x")
    assert c.interval == shopify.MAX_INTERVAL
    c._started -= shopify.MAX_STORE_SECONDS + 1
    before = c.requests
    with pytest.raises(StoreError, match="30 minutes"):
        c.get("/x")
    assert c.requests == before


def test_client_does_not_repeat_a_refusal(monkeypatch):
    c = Client(BY_ID["ronin"], interval=0)
    monkeypatch.setattr(c, "_fetch", lambda url: (_ for _ in ()).throw(urllib.error.HTTPError("u", 403, "no", {}, None)))
    with pytest.raises(StoreError, match="403"):
        c.get("/x")
    assert c.requests == 1


def shop_api(client, products, refuse=None):
    """Answer Client.in_stock from (id, created) pairs the way Shopify does, 250 a page and 25,000 a question."""
    asked = []

    def fetch(url, body=None):
        q = json.loads(body)["query"]
        asked.append(q)
        if refuse:
            return {"errors": [{"message": refuse}]}
        since = re.search(r'created_at:>=\\"([^"\\]+)', q)
        rows = [p for p in products if not since or p[1] >= since.group(1)]
        at = int(m.group(1)) if (m := re.search(r'after:"(\d+)"', q)) else 0
        assert at < 25_000, "Platform limit for pagination (25000 items) exceeded"
        nodes = [{"id": f"gid://shopify/Product/{i}", "title": "Skullclamp [Darksteel]", "handle": f"p{i}", "vendor": "Magic",
                  "productType": "MTG Single", "createdAt": day, "variants": {"nodes": [
                      {"title": "Near Mint", "sku": "DST-140-EN-NF-1", "availableForSale": True, "price": {"amount": "5.0"}},
                      {"title": "Lightly Played", "sku": "DST-140-EN-NF-2", "availableForSale": False, "price": {"amount": "4.0"}}]}}
                 for i, day in rows[at:at + 250]]
        return {"data": {"products": {"nodes": nodes, "pageInfo": {"hasNextPage": at + 250 < len(rows), "endCursor": str(at + 250)}}}}
    client._fetch = fetch
    return asked


def test_a_store_with_more_than_25000_cards_in_stock_is_read_in_full():
    c = Client(BY_ID["cardhouse"], interval=0)
    asked = shop_api(c, [(i, f"2026-01-01T{i // 3600:02}:{i // 60 % 60:02}:{i % 60:02}Z") for i in range(30_000)])
    ids = [p["id"] for _page, products in c.in_stock("MTG Single") for p in products]
    assert set(ids) == set(range(30_000)) and len(ids) == 30_001   # the two questions share one product
    assert len(asked) == 121 and "country:AU" in asked[0] and 'product_type:\\"MTG Single\\"' in asked[0]


def test_in_stock_products_are_parsed_like_the_others(con, clock):
    def factory(store, stop=None):
        c = Client(store, stop, interval=0)
        shop_api(c, [(1, "2026-01-01T00:00:00Z"), (2, "2026-01-02T00:00:00Z")])
        return c
    (r,) = update.update_stores(con, ["cardhouse"], ["mtg"], client_factory=factory, log=lambda s: None)
    assert r.complete and r.products == 2 and current(con) == {("1", "NM"): (5.0, None), ("2", "NM"): (5.0, None)}


def test_a_store_that_refuses_the_question_is_read_by_collection(con, clock):
    class Refusing(FakeShop):
        def __init__(self, store, stop=None):
            super().__init__(store, stop)
            shop_api(self, [], refuse="Access denied")
    FakeShop.shelves = {"cardhouse": {"mtg-singles": [[nm_lp(1, "5.00")]]}}
    (r,) = update.update_stores(con, ["cardhouse"], ["mtg"], client_factory=Refusing, log=lambda s: None)
    assert r.listings == 1 and "Access denied" in r.line()


def test_a_long_pause_is_never_shortened(monkeypatch):
    c = Client(BY_ID["ronin"], interval=60)
    monkeypatch.setattr(c, "_wait", lambda s: None)
    monkeypatch.setattr(c, "_fetch", lambda url: (_ for _ in ()).throw(urllib.error.HTTPError("u", 429, "slow", {}, None)))
    with pytest.raises(StoreError):
        c.get("/x")
    assert c.interval == 60


def test_set_collections_are_recognised():
    names = {"bloomburrow", "kaldheim commander"}
    assert shopify._is_set("MTG Singles - Bloomburrow", names)
    assert shopify._is_set("Bloomburrow Singles", names)
    assert shopify._is_set("Commander: Kaldheim", names)
    assert not shopify._is_set("Bloomburrow Sealed", names)


# ---- a whole update ---------------------------------------------------------------------------------------------


class FakeShop(Client):
    """Serves shelves[store id][collection] instead of the web."""
    shelves: dict = {}
    sizes: dict = {}

    def __init__(self, store, stop=None):
        super().__init__(store, stop, interval=0)

    def pages(self, handle, max_pages=100):
        pages = self.shelves.get(self.store.site_id, {}).get(handle, [])
        if isinstance(pages, Exception):
            raise pages
        yield from enumerate(pages[:max_pages], 1)

    def collection_size(self, handle):
        return self.sizes.get(handle)


@pytest.fixture
def clock(monkeypatch):
    """Each update runs one week after the one before."""
    now = [dt.datetime(2026, 12, 27, tzinfo=dt.timezone.utc)]
    monkeypatch.setattr("pricer.importers.common.now_iso", lambda: now[0].isoformat())
    return now


def run(con, shelves, store="ronin", sizes=None, **kw):
    FakeShop.shelves, FakeShop.sizes = {store: {"mtg-singles-instock": shelves}}, sizes or {}
    return update.update_stores(con, [store], ["mtg"], client_factory=FakeShop, log=lambda s: None, **kw)


def current(con):
    """{(product id, condition): (price, qty)} as it stands now."""
    rows = con.execute("SELECT l.site_product_id, o.condition, o.price, o.qty FROM observation o JOIN listing l USING (listing_id) "
                       "WHERE o.obs_id = (SELECT MAX(obs_id) FROM observation n WHERE n.listing_id = o.listing_id "
                       "AND n.condition = o.condition)")
    return {(r[0], r[1]): (r[2], r[3]) for r in rows}


def nm_lp(pid, nm=None, lp=None):
    return mtg(pid=pid, variants=[(t, p, "DST-140-EN-NF-1") for t, p in (("Near Mint", nm), ("Lightly Played", lp)) if p])


def test_sold_cards_are_marked_and_come_back(con, clock):
    run(con, [[nm_lp(1, "5.00", "4.00"), nm_lp(2, "9.00")]])
    clock[0] += dt.timedelta(days=7)
    (r,) = run(con, [[nm_lp(1, lp="4.00")]])                       # product 1 sold its NM copy, product 2 is gone
    assert r.complete and r.retired == 2
    assert current(con) == {("1", "NM"): (5.0, 0), ("1", "LP"): (4.0, None), ("2", "NM"): (9.0, 0)}
    clock[0] += dt.timedelta(days=7)
    run(con, [[nm_lp(1, "6.00", "4.00")]])
    assert current(con)[("1", "NM")] == (6.0, None)


def test_a_capped_collection_does_not_mark_the_rest_as_sold(con, clock):
    run(con, [[nm_lp(1, "5.00", "4.00")], [nm_lp(2, "9.00")]])
    clock[0] += dt.timedelta(days=7)
    (r,) = run(con, [[nm_lp(1, lp="4.00")], [nm_lp(2, "9.00")]], max_pages=1, sizes={"mtg-singles-instock": 5000})
    assert not r.complete and "PARTIAL" in r.line()
    assert current(con) == {("1", "NM"): (5.0, 0), ("1", "LP"): (4.0, None), ("2", "NM"): (9.0, None)}   # 1 was read, 2 was not
    clock[0] += dt.timedelta(days=21)
    run(con, [[nm_lp(1, lp="4.00")], [nm_lp(2, "9.00")]], max_pages=1, sizes={"mtg-singles-instock": 5000})
    assert current(con)[("2", "NM")] == (9.0, 0)                   # not seen for four weeks


def test_an_unreadable_store_keeps_its_prices(con, clock):
    run(con, [[nm_lp(1, "5.00")]])
    clock[0] += dt.timedelta(days=60)
    FakeShop.shelves = {"ronin": {"mtg-singles-instock": StoreError("HTTP 503")}}
    (r,) = update.update_stores(con, ["ronin"], ["mtg"], client_factory=FakeShop, log=lambda s: None)
    assert "NOT READ" in r.line() and current(con) == {("1", "NM"): (5.0, None)}


def test_a_store_that_stops_answering_is_left_alone(con, clock):
    """On 23 Dec one store refused hundreds of collections in turn, each retried for minutes, and held up all the rest."""
    asked = []

    class Down(FakeShop):
        def pages(self, handle, max_pages=100):
            asked.append(handle)
            return super().pages(handle, max_pages)
    first, second, *_ = BY_ID["luna"].mtg
    FakeShop.shelves = {"luna": {first: [[nm_lp(1, "5.00")]], second: StoreError("no usable answer (HTTP 429)")}}
    res = update.update_stores(con, ["luna"], client_factory=Down, log=lambda s: None)
    assert asked == [first, second]                                # nor the other nine, nor Flesh and Blood
    assert [(r.game, r.listings, r.complete) for r in res] == [("mtg", 1, False), ("fab", 0, False)]
    asked.clear()
    FakeShop.shelves = {"luna": {first: CollectionGone("gone")}}
    update.update_stores(con, ["luna"], ["mtg"], client_factory=Down, log=lambda s: None)
    assert len(asked) == len(BY_ID["luna"].mtg)                    # one missing collection is no reason to stop


def test_an_emptied_shop_is_not_believed(con, clock):
    run(con, [[nm_lp(i, "5.00") for i in range(1, 251)]])
    clock[0] += dt.timedelta(days=7)
    (r,) = run(con, [[nm_lp(1, "5.00")]])
    assert r.retired == 0 and "none were marked as sold" in r.line()


def test_one_broken_store_does_not_stop_the_others(con, clock):
    FakeShop.shelves = {"ronin": {"mtg-singles-instock": RuntimeError("boom")}, "area52": {"mtg-singles-instock": [[nm_lp(1, "5.00")]]}}
    res = update.update_stores(con, ["ronin", "area52"], ["mtg"], client_factory=FakeShop, log=lambda s: None)
    assert {r.store.site_id: r.listings for r in res} == {"ronin": 0, "area52": 1}


def test_stopping_ends_the_run(con):
    stop = threading.Event()
    stop.set()
    assert update.update_stores(con, client_factory=FakeShop, stop=stop, log=lambda s: None) == []


def test_unknown_store_is_named(con):
    with pytest.raises(ValueError, match="nosuchshop"):
        update.update_stores(con, ["nosuchshop"])


# ---- the search -------------------------------------------------------------------------------------------------


def offer(con, site, prices, sku_from, key=None):
    w = ImportWriter(con, site, "mtg", "test")
    lid = w.write(RawListing(site_key=key or f"shopify:{site}", raw_title="x", prices=prices))
    con.execute("INSERT INTO listing_match (listing_id, sku_id, status, matched_at) VALUES (?, ?, 'matched', 'now')", (lid, sku_from))
    w.finish()


@pytest.fixture
def board(con: sqlite3.Connection, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    sku, name = con.execute("SELECT sku_id, name FROM sku JOIN printing USING (printing_id) WHERE finish = 'nonfoil' LIMIT 1").fetchone()
    return con, sku, name


def test_search_shows_stock_cheapest_first(board):
    con, sku, name = board
    offer(con, "ronin", [Price("sell", 8.0, None), Price("sell", 2.0, None, "LP")], sku)
    offer(con, "area52", [Price("sell", 6.0, None)], sku)
    offer(con, "guf", [Price("sell", 5.0, None, "ANY")], sku)
    offer(con, "mint", [Price("sell", 1.0, 0)], sku)                            # sold out
    offer(con, "mtgmate", [Price("buy_cash", 3.0, 4)], sku, key="csv")
    (d,) = [x for x in search(con, name) if x["sku_id"] == sku]
    assert ordered_sites(d) == ["guf", "area52", "ronin", "mtgmate"]
    assert d["sites"]["ronin"]["sell"][0] == 8.0                                 # near mint, not the cheaper LP copy
    assert condition_label(d, "guf") == "ungraded" and condition_label(d, "ronin") == ""
    assert lowest_ask_sites(d) == ["area52"]                                     # ungraded copies are not compared
    assert "Area 52" in format_results([d]) and "(lowest)" in format_results([d])


def test_a_live_price_replaces_an_older_export(board):
    con, sku, name = board
    offer(con, "gameology", [Price("sell", 1.0, None)], sku, key="csv row")
    offer(con, "gameology", [Price("sell", 7.0, None)], sku)
    (d,) = [x for x in search(con, name) if x["sku_id"] == sku]
    assert d["sites"]["gameology"]["sell"][0] == 7.0


def test_new_listings_are_matched_without_redoing_the_rest(board, clock):
    con, _sku, _name = board
    run(con, [[nm_lp(1, "5.00")]])
    r = match_listings(con, rematch=False, retry_open=True)
    assert r["matched"] + r["review"] + r["unmatched"] == 1


# ---- list of stores and the weekly task -------------------------------------------------------------------------


def test_store_list(con):
    assert len({s.site_id for s in STORES}) == len(STORES) == len({s.host for s in STORES})
    assert all(s.mtg or s.fab for s in STORES)
    known = {r[0] for r in con.execute("SELECT site_id FROM site")}
    assert {s.site_id for s in STORES} <= known
    assert db.get_meta(con, "schema_version")


def test_weekly_task_is_valid_and_catches_up():
    import xml.etree.ElementTree as ET

    root = ET.fromstring(schedule.task_xml(dt.date(2026, 12, 23)).split("\n", 1)[1])
    text = {e.tag.split("}")[1]: e.text for e in root.iter()}
    assert text["StartWhenAvailable"] == "true" and schedule.FLAG in text["Arguments"]
    assert text["StartBoundary"] == "2026-12-23T09:00:00"
