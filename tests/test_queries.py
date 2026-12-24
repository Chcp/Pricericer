"""What the screens read from the database: how fresh the prices are, and the printings to choose from."""

from pricer.catalog import fabcube
from pricer.gui.queries import freshness, last_store_update, sku_lookup


def run(con, site, kind, finished, rows=5):
    con.execute("INSERT INTO scrape_run (site_id, kind, started_at, finished_at, rows_seen, status) VALUES (?, ?, ?, ?, ?, 'ok')",
                (site, kind, finished, finished, rows))


def test_nothing_collected_yet(con):
    assert freshness(con) == "Store prices: not collected yet  ·  Buylists: not imported yet"
    assert last_store_update(con) == "Not collected yet"


def test_stores_are_counted_without_the_us_reference(con):
    now = con.execute("SELECT strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')").fetchone()[0]
    run(con, "guf", "scrape", now)
    run(con, "ronin", "scrape", now)
    run(con, "tcgplayer", "scrape", now)
    run(con, "gameology", "import", "2020-12-19T03:00:00+00:00")
    text = freshness(con)
    assert "(2 stores)" in text and "Buylists imported: Sat 19 Dec" in text and text.startswith("Store prices: ")
    assert last_store_update(con).endswith("from 2 stores")


def test_the_printings_to_choose_from_say_their_edition(con, fab_files):
    fabcube.load(con, *fab_files)
    assert {r["edition"] for r in sku_lookup(con, "spinal crush", "fab")} == {"alpha", "unlimited"}
