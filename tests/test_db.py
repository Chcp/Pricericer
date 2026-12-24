"""Opening the database: it must not wait for a running update, and older databases are still brought up to date."""

import sqlite3

from pricer import db


def test_opening_the_database_does_not_wait_for_a_running_update(tmp_path):
    """The weekly update holds the write lock for minutes while it matches. Pricer has to open all the same."""
    path = tmp_path / "x.db"
    db.connect(path).close()
    update = sqlite3.connect(path)
    update.execute("BEGIN IMMEDIATE")
    update.execute("INSERT INTO meta VALUES ('busy', '1')")
    try:
        con = db.connect(path)
        assert con.execute("SELECT COUNT(*) FROM site").fetchone()[0] > 0
        con.close()
    finally:
        update.rollback()
        update.close()


def test_an_older_database_gets_the_new_stores_and_the_right_address(tmp_path):
    path = tmp_path / "x.db"
    db.connect(path).close()
    old = sqlite3.connect(path)
    old.execute("DELETE FROM site WHERE site_id = 'ronin'")
    old.execute("UPDATE site SET url = 'https://flukeandbox.com.au' WHERE url = 'https://www.flukeandbox.com'")
    old.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
    old.commit()
    old.close()
    con = db.connect(path)
    assert con.execute("SELECT COUNT(*) FROM site WHERE site_id = 'ronin'").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM site WHERE url = 'https://www.flukeandbox.com'").fetchone()[0] == 1
    assert db.get_meta(con, "schema_version") == db.SCHEMA_VERSION
    con.close()
