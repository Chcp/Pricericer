import csv

from pricer.catalog import fabcube, scryfall
from pricer.importers import gameology, goodgames_fab, mtgmate
from pricer.match.engine import apply_review, match_listings
from pricer import report

MTGMATE_HEADER = ["Set", "Set code", "Card", "Finish", "Rarity", "Cash (AUD)", "Store credit (AUD)",
                  "# they'll buy at this price", "Set release date"]
GAMEOLOGY_HEADER = ["Set", "Set code", "Card", "Variant", "Collector #", "Finish", "Rarity", "Cash (AUD)",
                    "Store credit (AUD)", "On hot list", "Gameology sell price (AUD)", "Gameology stock",
                    "Set release date"]


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


def test_full_pipeline(con, tmp_path, scryfall_file, fab_files):
    scryfall.load_cards(con, scryfall_file)
    fabcube.load(con, *fab_files)
    mm = write_csv(tmp_path / "mm.csv", MTGMATE_HEADER, [
        ["Commander: Star Trek", "TRC", "Academy Ruins", "Nonfoil", "Rare", "8.00", "10.00", "4", "2026-11-13"],
        ["Commander: Star Trek", "TRC", "Academy Ruins (Extended Art)", "Nonfoil", "Rare", "6.00", "7.50", "0", "2026-11-13"],
        ["Nowhere", "ZZZ", "Lightning Bolt", "Nonfoil", "Common", "0.20", "0.25", "0", "2026-11-13"],
    ])
    gl = write_csv(tmp_path / "gl.csv", GAMEOLOGY_HEADER, [
        ["Commander: Star Trek", "TRC", "Academy Ruins", "", "250", "Nonfoil", "Rare", "7.00", "8.05", "", "12.95", "3", ""],
        ["Commander: Star Trek", "TRC", "Academy Ruins", "Extended Art", "", "Nonfoil", "Rare", "5.00", "5.75", "", "9.95", "0", ""],
    ])
    r1 = mtgmate.run(con, mm)
    assert r1["rows_new"] == 3
    gameology.run(con, gl)
    counts = match_listings(con)
    assert counts == {"matched": 4, "review": 0, "unmatched": 1, "inventory": 0}

    # Both sites' plain Academy Ruins land on the same SKU, the extended art ones on another.
    skus = con.execute(
        "SELECT l.site_id, l.raw_title, l.raw_variant, m.sku_id FROM listing l JOIN listing_match m USING (listing_id) "
        "WHERE m.status = 'matched' ORDER BY l.site_id, l.listing_id").fetchall()
    by = {(s["site_id"], s["raw_title"], s["raw_variant"]): s["sku_id"] for s in skus}
    assert by[("mtgmate", "Academy Ruins", None)] == by[("gameology", "Academy Ruins", None)]
    assert by[("mtgmate", "Academy Ruins (Extended Art)", None)] == by[("gameology", "Academy Ruins", "Extended Art")]
    assert by[("mtgmate", "Academy Ruins", None)] != by[("gameology", "Academy Ruins", "Extended Art")]

    # Re-importing the same file writes no new observations; a price change writes one.
    n_obs = con.execute("SELECT COUNT(*) FROM observation").fetchone()[0]
    r2 = mtgmate.run(con, mm)
    assert r2["rows_unchanged"] == 3
    assert con.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == n_obs
    write_csv(mm, MTGMATE_HEADER, [
        ["Commander: Star Trek", "TRC", "Academy Ruins", "Nonfoil", "Rare", "9.00", "11.25", "4", "2026-11-13"],
    ])
    r3 = mtgmate.run(con, mm)
    assert r3["rows_changed"] == 1
    assert con.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == n_obs + 2

    # A review decision survives a rematch.
    bolt = con.execute("SELECT listing_id FROM listing WHERE raw_set_code = 'ZZZ'").fetchone()[0]
    sku = by[("mtgmate", "Academy Ruins", None)]
    apply_review(con, bolt, sku, "test")
    match_listings(con)
    row = con.execute("SELECT sku_id, reviewed, method FROM listing_match WHERE listing_id = ?", (bolt,)).fetchone()
    assert (row["sku_id"], row["reviewed"], row["method"]) == (sku, 1, "manual")

    md, queue, n = report.write(con, tmp_path / "reports")
    text = md.read_text(encoding="utf-8")
    assert "Match rate by site" in text and "MTG Mate" in text
    assert queue.exists()


def test_goodgames_fab_and_inventory(con, tmp_path, fab_files):
    fabcube.load(con, *fab_files)
    path = tmp_path / "gg.csv"
    path.write_text(
        "Card,Printing,Set code,Finish,Qty,Good Games listing,Good Games set,NM (A$),LP (A$),MP (A$),HP (A$),Damaged (A$),Good Games stock\n"
        "\"Briar, Warden of Thorns\",Marvel,ROS254,Cold Foil,2,\"Briar, Warden of Thorns (Cold Foil)\",Rosetta,A$254.00,A$203.20,A$152.40,A$101.60,A$50.80,0\n"
        "Truce,Regular,ROS219,Standard,2,Not listed on Good Games,,,,,,,\n"
        ",,,,,,,,,,,,\n"
        "Total,,,,4,,,,,,,,\n",
        encoding="utf-8",
    )
    r = goodgames_fab.run(con, path)
    assert r["rows_seen"] == 1 and r["inventory_rows"] == 2
    assert con.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 5  # NM..DMG
    counts = match_listings(con)
    assert counts["matched"] == 1 and counts["inventory"] == 2
    inv = dict(con.execute("SELECT raw_title, sku_id FROM my_inventory").fetchall())
    assert inv == {"Briar, Warden of Thorns": "fab:p2a", "Truce": "fab:p3a"}
