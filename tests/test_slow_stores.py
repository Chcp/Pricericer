"""MTG Mate and MagicCards.com.au: read a set at a time, with long pauses. Samples copied from the stores 23 Dec 2026."""

import datetime as dt
import urllib.parse

import pytest

from pricer.catalog import scryfall
from pricer.match.engine import match_listings
from pricer.match.variants import normalize_collector_number
from pricer.scrape import slow
from pricer.scrape.shopify import Client, CollectionGone, StoreError
from pricer.search import search

MATE, MCA = slow.SLOW_STORES


def mate_card(uuid, name, price, stock, path, finish="Nonfoil", code="neo", set_name="Kamigawa: Neon Dynasty"):
    return {"uuid": uuid, "name": name, "price": price, "set_name": set_name, "set_code": code, "rarity": "rare",
            "quantity": stock, "colour": ["B"], "type": "Creature", "image": "x", "link_path": path, "finish": finish,
            "condition": "Regular"}


def row(title, price, stock, pid, cond="NM/M", set_name="Kaldheim"):
    form = f'<form><input type="hidden" name="product_id" value="{pid}" /><input name="quantity" value="1" /></form>'
    return (f'<tr class="odd"><td class="views-field views-field-field-product-photo-1"><img src="x.jpg" /></td>'
            f'<td class="views-field views-field-title-1 active">\n <a href="/content/buy/c{pid}">{title}</a> </td>'
            f'<td class="views-field views-field-field-set"> {set_name} </td><td class="views-field views-field-field-cost"> </td>'
            f'<td class="views-field views-field-field-type"> Land </td><td class="views-field views-field-field-rarity"> Rare </td>'
            f'<td class="views-field views-field-field-condition"> {cond} </td><td class="views-field views-field-field-color"> - </td>'
            f'<td class="views-field views-field-commerce-price"> {price} </td>'
            f'<td class="views-field views-field-commerce-stock"> {stock} </td>'
            f'<td class="views-field views-field-field-pproduct">{form}</td></tr>')


def page(*rows, more=False):
    nxt = '<ul class="pager"><li class="pager-next"><a href="/single-cards?page=1">next</a></li></ul>' if more else ""
    return ('<select name="field_set_tid[]"><option value="">- Any -</option><option value="632">\'Accessories\'</option>'
            '<option value="681" selected="selected">Kaldheim</option><option value="775">Star Trek Commander</option>'
            '<option value="700">zz (test items)</option></select><select name="field_foil_value"><option value="1">Foil</option></select>'
            f'<table class="views-table"><thead><tr><th>Name</th></tr></thead><tbody>{"".join(rows)}</tbody></table>{nxt}')


class Shop(Client):
    """Answers from `pages`: MTG Mate set code -> cards, (foil, set, page) -> HTML."""
    pages: dict = {}
    asked: list = []

    def __init__(self, store, stop=None, interval=0, max_seconds=60):
        super().__init__(store, stop, 0, max_seconds)

    def get(self, path):
        code = path.split("/")[2]
        self.asked.append(code)
        cards = self.pages.get(code)
        if cards is None:
            raise CollectionGone(f"{path} is no longer there")
        if isinstance(cards, Exception):
            raise cards
        return {"title": code, "uuid_data": {c["uuid"]: c for c in cards}}

    def text(self, path):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
        if not q:
            return page()
        assert q["commerce_stock_value[min]"] == ["1"]
        key = (int(q["field_foil_value"][0]), q["field_set_tid[]"][0], int(q["page"][0]))
        self.asked.append(key)
        return self.pages.get(key, page())


@pytest.fixture
def quick(monkeypatch):
    """The stores without their pauses, and a clock that can be moved."""
    now = [dt.datetime(2026, 12, 27, tzinfo=dt.timezone.utc)]

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]
    monkeypatch.setattr(slow.dt, "datetime", Clock)
    monkeypatch.setattr("pricer.importers.common.now_iso", lambda: now[0].isoformat())
    Shop.pages, Shop.asked = {}, []
    return now


def run(con, store, sets=None):
    fast = slow.SlowStore(store.site_id, store.name, store.host, 0, (lambda c, con: sets) if sets else store.sets, store.read)
    (r,) = slow.update_slow_stores(con, 1, [fast], client_factory=Shop, log=lambda s: None)
    return r


def stock(con):
    return {r[0]: r[1] for r in con.execute(
        "SELECT l.raw_title, o.qty FROM observation o JOIN listing l USING (listing_id) ORDER BY o.obs_id")}


def test_mtg_mate_card():
    item = slow._mate_card(MATE, "neo", mate_card("u1", "Akki Ronin (Showcase 319)", 80, 4, "/cards/Akki_Ronin/NEO/319:foil", "Foil"))
    assert (item.raw_set_code, item.raw_collector_number, item.raw_finish) == ("NEO", "319", "Foil")
    assert (item.prices[0].price, item.prices[0].qty, item.prices[0].condition) == (0.8, 4, "NM")
    assert item.url == "https://www.mtgmate.com.au/cards/Akki_Ronin/NEO/319:foil"
    star = slow._mate_card(MATE, "40k", mate_card("u3", "Sol Ring", 900, 1, "/cards/Sol_Ring/40K/249%E2%98%85:foil", "Foil"))
    assert star.raw_collector_number == "249★" and star.url.endswith("/249%E2%98%85:foil")
    assert normalize_collector_number("249%E2%98%85") == "249★"        # as stored by the first read
    assert slow._mate_card(MATE, "neo", mate_card("u2", "Aether Vial", 700, 0, "/cards/Aether_Vial/DST/91")) is None


def test_magiccards_table():
    t = slow._table(page(row("(Borderless Foil) Barkchannel Pathway // Tidechannel Pathway", "$11.99", 1, 40445),
                         row("Righteous Valkyrie", "$1,011.99", 2, 7, "SP"), more=True))
    assert t.more and not slow._table(page()).more
    a, b = (slow._mca_card(MCA, "681", r, foil) for r, foil in zip(t.rows, (False, True)))
    assert (a.raw_title, a.raw_variant, a.raw_finish, a.raw_set) == (
        "Barkchannel Pathway // Tidechannel Pathway", "Borderless", "foil", "Kaldheim")
    assert (a.site_key, a.url) == ("web:681|40445", "https://magiccards.com.au/content/buy/c40445")
    assert (b.raw_finish, b.prices[0].price, b.prices[0].condition, b.prices[0].qty) == ("foil", 1011.99, "LP", 2)


def test_magiccards_reads_every_page_and_both_finishes(con, quick):
    Shop.pages = {(0, "681", 0): page(row("Axgard Armory", "$1.49", 3, 1), more=True), (0, "681", 1): page(row("Birgi", "$54.99", 1, 2)),
                  (1, "681", 0): page(row("Axgard Armory", "$2.49", 1, 3))}
    r = run(con, MCA)
    assert r.listings == 3 and r.read == 2 and r.waiting == 0
    assert Shop.asked == [(0, "775", 0), (1, "775", 0), (0, "681", 0), (0, "681", 1), (1, "681", 0)]   # newest first, no sleeves


def test_sold_cards_leave_only_with_their_own_set(con, quick):
    vial, ronin = mate_card("u1", "Aether Vial", 700, 2, "/cards/Aether_Vial/DST/91"), mate_card("u2", "Akki Ronin", 60, 4, "/cards/x/NEO/1")
    Shop.pages = {"dst": [vial], "neo": [ronin, mate_card("u3", "Swamp", 20, 9, "/cards/Swamp/NEO/2")]}
    assert run(con, MATE, ["neo", "dst"]).listings == 3
    quick[0] += dt.timedelta(days=7)
    Shop.pages = {"neo": [ronin], "dst": StoreError("HTTP 503")}
    r = run(con, MATE, ["neo", "dst"])
    assert (r.retired, r.waiting) == (1, 1) and "503" in r.line()
    assert stock(con) == {"Aether Vial": 2, "Akki Ronin": 4, "Swamp": 0}


def test_an_interrupted_read_carries_on(con, quick):
    Shop.pages = {"neo": [], "dst": StoreError("no answer"), "lea": []}
    assert run(con, MATE, ["neo", "dst", "lea", "zzz"]).waiting == 3
    Shop.pages["dst"] = []
    Shop.asked.clear()
    assert run(con, MATE, ["neo", "dst", "lea", "zzz"]).waiting == 0
    assert Shop.asked == ["dst", "lea", "zzz"]
    quick[0] += dt.timedelta(days=7)
    Shop.asked.clear()
    run(con, MATE, ["neo", "dst", "lea", "zzz"])
    assert sorted(Shop.asked) == ["dst", "lea", "neo"]                 # zzz does not exist: not asked for every week


def test_an_empty_answer_does_not_empty_a_set(con, quick):
    Shop.pages = {"neo": [mate_card(f"u{i}", f"Card {i}", 100, 1, f"/cards/x/NEO/{i}") for i in range(30)]}
    run(con, MATE, ["neo"])
    quick[0] += dt.timedelta(days=7)
    Shop.pages = {"neo": []}
    r = run(con, MATE, ["neo"])
    assert r.retired == 0 and "came back empty" in r.line()


def test_which_sets_mtg_mate_is_asked_for(con, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    everything = slow.mate_sets(None, con)
    assert "vow" in everything and "isd" in everything
    con.execute("INSERT INTO listing (site_id, game, site_key, raw_title, raw_set_code, first_seen, last_seen) "
                "VALUES ('mtgmate', 'mtg', 'k', 'Delver of Secrets', 'ISD', 'x', 'x')")
    con.execute("UPDATE card_set SET released_at = ? WHERE set_code = 'trk'", (dt.date.today().isoformat(),))
    con.execute("UPDATE card_set SET released_at = '2011-01-01' WHERE set_code != 'trk'")
    assert slow.mate_sets(None, con) == ["trk", "isd"]


def test_sale_price_joins_the_buylist_price_in_the_search(con, quick, scryfall_file):
    scryfall.load_cards(con, scryfall_file)
    Shop.pages = {"vow": [mate_card("u1", "Stensia Uprising (Extended Art)", 250, 3, "/cards/Stensia_Uprising/VOW/350", code="vow",
                                    set_name="Innistrad: Crimson Vow")]}
    run(con, MATE, ["vow"])
    match_listings(con)
    (d,) = search(con, "stensia uprising")
    assert d["number"] == "350" and d["sites"]["mtgmate"]["sell"] == (2.5, 3, "AUD")
