"""Multiverse ID matching, MTG Mate buy quantities, zero-copy bids, split exports and the in-app database."""

import sqlite3

import pytest

from pricer import db, search, util
from pricer.catalog import scryfall
from pricer.importers import gameology, mtgmate
from pricer.importers.common import export_parts
from pricer.match.engine import match_listings
from tests.conftest import card

import json

REAL_HEADER = "Set,Set code,Card,Finish,Rarity,Cash (AUD),Store credit (AUD),MTG Mate qty,Set release date\n"
GL_HEADER = ("Set,Set code,Card,Variant,Collector #,Finish,Rarity,Cash (AUD),Store credit (AUD),On hot list,"
             "Gameology sell price (AUD),Gameology stock,Set release date\n")


def catalogue(con, tmp_path, *cards):
    p = tmp_path / "cards.json"
    p.write_text("[\n" + ",\n".join(json.dumps(c) for c in cards) + "\n]\n", encoding="utf-8")
    scryfall.load_cards(con, p)


def cavern(number="345", mv=(639090,), **kw):
    c = card("Cavern of Souls", "lci", number, set_name="The Lost Caverns of Ixalan", **kw)
    c["multiverse_ids"] = list(mv)
    return c


def qty(con):
    return [r[0] for r in con.execute("SELECT qty FROM observation WHERE side = 'buy_cash' ORDER BY obs_id")]


# ---- buy quantities

def test_real_mtgmate_header_keeps_quantity(con, tmp_path):
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER + "LCI,LCI,Cavern of Souls,Foil,mythic,90.00,112.50,0,2023-11-17\n", encoding="utf-8")
    mtgmate.run(con, f)
    assert qty(con) == [0]


def test_missing_quantity_column_stops_the_import(con, tmp_path):
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER.replace("MTG Mate qty", "Something") + "LCI,LCI,X,Foil,mythic,1,1,0,2023\n", encoding="utf-8")
    with pytest.raises(ValueError, match="quantity column"):
        mtgmate.run(con, f)
    assert con.execute("SELECT COUNT(*) FROM listing").fetchone()[0] == 0


def test_reimport_repairs_rows_saved_without_quantity(con, tmp_path):
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER + "LCI,LCI,Cavern of Souls,Foil,mythic,90.00,112.50,0,2023-11-17\n", encoding="utf-8")
    mtgmate.run(con, f)
    con.execute("UPDATE observation SET qty = NULL")
    mtgmate.run(con, f)
    assert qty(con)[-1] == 0


# ---- zero-copy bids

def test_zero_copy_bid_is_never_best(con, tmp_path):
    catalogue(con, tmp_path, cavern(border="borderless"))
    mm, gl = tmp_path / "mtgmate_buylist.csv", tmp_path / "gl.csv"
    mm.write_text(REAL_HEADER + "The Lost Caverns of Ixalan,LCI,Cavern of Souls (Borderless 345),Foil,mythic,90.00,112.50,0,\n",
                  encoding="utf-8")
    gl.write_text(GL_HEADER + 'The Lost Caverns of Ixalan,LCI,Cavern of Souls,"0345, Borderless",345,Foil,Mythic,68.87,79.2,,105.95,0,\n',
                  encoding="utf-8")
    mtgmate.run(con, mm)
    gameology.run(con, gl)
    match_listings(con)
    (d,) = search.search(con, "cavern")
    assert set(d["sites"]) == {"mtgmate", "gameology"}
    assert search.best_bid_sites(d) == ["gameology"]
    assert "not buying" in search.format_results([d])
    d["sites"]["gameology"]["buy_cash"] = (68.87, 0, "AUD")
    assert search.best_bid_sites(d) == []


# ---- split exports

def test_part_files_load_with_the_main_file(con, tmp_path):
    a, b = tmp_path / "mtgmate_buylist.csv", tmp_path / "mtgmate_buylist_part2.csv"
    shared = "LCI,LCI,Shared,Foil,mythic,5.00,6.25,2,\n"
    a.write_text(REAL_HEADER + "LCI,LCI,One,Foil,mythic,1,1.25,1,\n" + shared, encoding="utf-8")
    b.write_text(REAL_HEADER + "10E,10E,Two,Foil,rare,2,2.5,4,\n" + shared, encoding="utf-8")
    (tmp_path / "mtgmate_buylist_old.csv").write_text("junk", encoding="utf-8")
    assert export_parts(a) == [a, b]
    assert export_parts(b) == [b]
    r = mtgmate.run(con, a)
    assert r["rows_seen"] == 3  # a row repeated in the next part counts once
    titles = {x[0] for x in con.execute("SELECT raw_title FROM listing")}
    assert titles == {"One", "Two", "Shared"}


# ---- Multiverse ID

def test_multiverse_id_beats_every_other_measure(con, tmp_path):
    """The listing's set, number and variant all point at 345; its Multiverse ID says 410, and that wins."""
    catalogue(con, tmp_path, cavern("345", (111,)), cavern("410", (222,), border="borderless"))
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER.replace("Set,", "Multiverse ID,Set,", 1)
                 + "222,LCI,LCI,Cavern of Souls (345),Foil,mythic,90,112.5,1,\n", encoding="utf-8")
    mtgmate.run(con, f)
    match_listings(con)
    r = con.execute("""SELECT m.method, m.status, p.collector_number FROM listing_match m
                       JOIN sku USING (sku_id) JOIN printing p USING (printing_id)""").fetchone()
    assert tuple(r) == ("multiverse_id", "matched", "410")


def test_multiverse_id_with_another_cards_name_goes_to_review(con, tmp_path):
    other = card("Sol Ring", "cmm", "217", set_name="Commander Masters")
    other["multiverse_ids"] = [222]
    catalogue(con, tmp_path, cavern("345", (111,)), other)
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER.replace("Set,", "Multiverse ID,Set,", 1)
                 + "222,LCI,LCI,Cavern of Souls,Foil,mythic,90,112.5,1,\n", encoding="utf-8")
    mtgmate.run(con, f)
    match_listings(con)
    assert con.execute("SELECT status FROM listing_match").fetchone()[0] == "review"


def test_listing_without_multiverse_id_falls_back_and_gains_one(con, tmp_path):
    catalogue(con, tmp_path, cavern("345", (111,)))
    f = tmp_path / "mtgmate_buylist.csv"
    f.write_text(REAL_HEADER + "LCI,LCI,Cavern of Souls (345),Foil,mythic,90,112.5,1,\n", encoding="utf-8")
    mtgmate.run(con, f)
    match_listings(con)
    (d,) = search.search(con, "cavern")
    assert d["multiverse"] == "111"
    assert [x["sku_id"] for x in search.search(con, "111")] == [d["sku_id"]]  # searchable by the ID itself


def test_both_faces_ids_find_the_card(con, tmp_path):
    c = card("Delver of Secrets // Insectile Aberration", "isd", "51", layout="transform")
    c["multiverse_ids"] = [226749, 226755]
    catalogue(con, tmp_path, c)
    from pricer.match.catalogue import Catalogue

    cat = Catalogue(con, "mtg")
    assert cat.by_multiverse["226749"] == cat.by_multiverse["226755"]


# ---- database in the app folder, and upgrades

def test_old_schema_is_upgraded_in_place(tmp_path):
    p = tmp_path / "old.db"
    db.connect(p).close()
    c = sqlite3.connect(p)
    c.execute("ALTER TABLE printing DROP COLUMN multiverse_ids")
    c.execute("ALTER TABLE listing DROP COLUMN raw_multiverse_id")
    c.execute("INSERT INTO meta VALUES ('keep', 'me')")
    c.commit()
    c.close()
    con = db.connect(p)
    assert "multiverse_ids" in {r["name"] for r in con.execute("PRAGMA table_info(printing)")}
    assert "raw_multiverse_id" in {r["name"] for r in con.execute("PRAGMA table_info(listing)")}
    assert db.get_meta(con, "keep") == "me"
    con.close()


def test_existing_database_is_copied_into_the_app_folder(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "app" / "data"
    old.mkdir()
    monkeypatch.delenv("PRICER_HOME", raising=False)
    monkeypatch.setattr(util, "legacy_data_dir", lambda: old)
    monkeypatch.setattr(util, "app_dir", lambda: new.parent)
    src = db.connect(old / "pricer.db")
    db.set_meta(src, "decision", "kept")
    src.commit()                                     # left open: its newest rows are still in the WAL file
    (old / "settings.json").write_text('{"scale": 1.5}', encoding="utf-8")
    assert db.default_db_path() == new / "pricer.db"
    con = db.connect()
    assert db.get_meta(con, "decision") == "kept"
    db.set_meta(con, "decision", "newer")
    con.commit()
    con.close()
    assert (new / "settings.json").read_text(encoding="utf-8") == '{"scale": 1.5}'
    assert (old / "pricer.db").exists()              # the original stays as a backup
    con = db.connect(db.default_db_path())
    assert db.get_meta(con, "decision") == "newer"   # copied once, never again
    con.close()
    src.close()


def test_source_checkout_keeps_its_database_in_the_repo(monkeypatch):
    monkeypatch.delenv("PRICER_HOME", raising=False)
    root = util.app_dir()
    assert (root / "pyproject.toml").is_file()
