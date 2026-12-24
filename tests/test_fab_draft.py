"""New FaB sets come from the draft of the next fab-cube release until the finished list has them."""

import json
import urllib.error

import pytest

from pricer.catalog import fabcube
from pricer.match.catalogue import Catalogue
from pricer.match.engine import match_listings
from pricer.match.fab import FabMatcher
from tests.conftest import FAB_CARDS, FAB_SETS


def printing(uid, number="IAR010", foiling="S", **kw):
    return {"unique_id": uid, "id": number, "set_id": number[:3], "edition": "N", "foiling": foiling, "rarity": "M",
            "art_variations": [], **kw}


def new_card(*printings, name="Shadow Throne"):
    return {"unique_id": "c9", "name": name, "pitch": "1", "printings": list(printings)}


def write(folder, name, cards, sets):
    c, s = folder / f"{name}-card.json", folder / f"{name}-set.json"
    c.write_text(json.dumps(cards), encoding="utf-8")
    s.write_text(json.dumps(sets), encoding="utf-8")
    return c, s


IAR = {"id": "IAR", "name": "Usurp the Shadow Throne", "printings": []}


@pytest.fixture
def draft(tmp_path):
    changed = json.loads(json.dumps(FAB_CARDS))
    changed[2]["name"] = "Truce (draft wording)"
    return write(tmp_path, "draft", changed + [new_card(printing("d1"), printing("d2", foiling="R"))],
                 [{**FAB_SETS[0], "name": "Draft name"}, FAB_SETS[1], IAR])


def ids(con):
    return {r[0] for r in con.execute("SELECT printing_id FROM printing WHERE collector_number = 'IAR010'")}


def add_listing(con, title="Shadow Throne (Red) (Rainbow Foil)", number="IAR010"):
    con.execute("INSERT OR IGNORE INTO site (site_id, name) VALUES ('guf', 'Guf')")
    con.execute("INSERT INTO listing (site_id, game, site_key, raw_title, raw_collector_number, raw_finish, first_seen, "
                "last_seen) VALUES ('guf', 'fab', 'k1', ?, ?, 'Rainbow Foil', '2026-12-24', '2026-12-24')", (title, number))


def matched_to(con):
    match_listings(con, rematch=False, retry_open=True)
    return con.execute("SELECT status, sku_id FROM listing_match").fetchone()[:]


def test_draft_only_adds_what_the_finished_list_lacks(con, fab_files, draft):
    r = fabcube.load(con, *fab_files, draft)
    assert r["draft"] == 2 and ids(con) == {"fab:d1", "fab:d2"}
    names = dict(con.execute("SELECT set_code, name FROM card_set WHERE game = 'fab'").fetchall())
    assert names["WTR"] == "Welcome to Rathe" and names["IAR"] == "Usurp the Shadow Throne"
    m = FabMatcher(Catalogue(con, "fab"))
    assert m.match("Truce (Normal)").sku_id == "fab:p3a"            # the finished list's name wins
    assert m.match("Shadow Throne (Red)", raw_collector_number="IAR010").sku_id == "fab:d1"


def test_open_listing_matches_once_the_draft_is_loaded(con, fab_files, draft):
    fabcube.load(con, *fab_files)
    add_listing(con)
    assert matched_to(con) == ("unmatched", None)
    fabcube.load(con, *fab_files, draft)
    assert matched_to(con) == ("matched", "fab:d2")


def test_draft_that_is_gone_keeps_its_cards(con, fab_files, draft):
    fabcube.load(con, *fab_files, draft)
    add_listing(con)
    matched_to(con)
    fabcube.load(con, *fab_files)                                   # no draft this time
    assert ids(con) == {"fab:d1", "fab:d2"} and matched_to(con) == ("matched", "fab:d2")


def test_card_released_under_another_id_replaces_the_draft_one(con, tmp_path, fab_files, draft):
    fabcube.load(con, *fab_files, draft)
    add_listing(con)
    matched_to(con)
    done = write(tmp_path, "done", FAB_CARDS + [new_card(printing("n2", foiling="R"))], FAB_SETS + [IAR])
    fabcube.load(con, *done)
    assert ids(con) == {"fab:d1", "fab:n2"}                         # d1 is not in the finished list yet
    assert matched_to(con) == ("matched", "fab:n2")


def test_card_withdrawn_from_the_draft_goes_unless_a_person_chose_it(con, tmp_path, fab_files, draft):
    fabcube.load(con, *fab_files, draft)
    add_listing(con)
    matched_to(con)
    con.execute("UPDATE listing_match SET reviewed = 1")
    empty = write(tmp_path, "empty", FAB_CARDS, FAB_SETS)
    fabcube.load(con, *fab_files, empty)
    assert ids(con) == {"fab:d2"}
    con.execute("UPDATE listing_match SET reviewed = 0")
    fabcube.load(con, *fab_files, empty)
    assert ids(con) == set() and matched_to(con) == ("unmatched", None)


def test_number_missing_from_the_catalogue_is_not_certain(con, fab_files, draft):
    """Stores sell reprints before the list has them: those must not pass for the older card of that name."""
    fabcube.load(con, *fab_files)
    m = FabMatcher(Catalogue(con, "fab"))
    res = m.match("Truce (Blue)", raw_collector_number="HER172")
    assert res.status == "review" and "HER172" in res.reason
    assert m.match("Truce (Blue)", raw_collector_number="RSO219").sku_id == "fab:p3a"       # a typo of ROS219
    assert m.match("Truce (Blue)", raw_collector_number="RSO219").status == "matched"
    assert m.match("Truce (Red)", raw_collector_number="RSO219").status == "review"
    assert m.match("Truce (Blue)", raw_collector_number="ROS291").status == "matched"
    assert m.match("Truce (Blue)", raw_collector_number="ROS912").status == "review"


def test_first_edition_foil_with_other_text(con, tmp_path):
    card = {"unique_id": "c8", "name": "Teklo Core", "pitch": "3", "printings": [
        printing("t1", "ARC007", "R", edition="F", art_variations=["AT"]), printing("t2", "ARC007", edition="F"),
        printing("t3", "ARC007", "R", edition="U"), printing("t4", "ARC007", edition="U")]}
    fabcube.load(con, *write(tmp_path, "arc", [card], []))
    m = FabMatcher(Catalogue(con, "fab"))
    res = m.match("Teklo Core (1st Edition Rainbow Foil)", raw_collector_number="ARC007")
    assert (res.status, res.sku_id) == ("matched", "fab:t1")
    assert m.match("Teklo Core (Rainbow Foil)", raw_collector_number="ARC007").sku_id == "fab:t3"


def test_half_written_draft_is_ignored(con, tmp_path, fab_files):
    bad = write(tmp_path, "bad", [{"name": "No id", "printings": [{"id": "IAR010"}]}], [IAR])
    assert fabcube.load(con, *fab_files, bad)["draft"] == 0


@pytest.mark.parametrize("answer", ["gone", "not json"])
def test_missing_draft_does_not_stop_the_update(con, tmp_path, monkeypatch, answer):
    def fake(url, dest, accept="*/*"):
        if "/develop/" not in url:
            if answer == "gone":
                raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
            dest.write_text("<html>")
            return dest
        dest.write_text(json.dumps(FAB_CARDS if url.endswith("card.json") else FAB_SETS), encoding="utf-8")
        return dest

    monkeypatch.setattr(fabcube, "download", fake)
    monkeypatch.setattr(fabcube, "data_dir", lambda: tmp_path)
    (tmp_path / "catalogue" / "fab").mkdir(parents=True)
    r = fabcube.update(con)
    assert r["draft"] == 0 and r["printings"] == 8
