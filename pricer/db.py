"""Database connection and small write helpers."""

from __future__ import annotations

import os
import shutil
import sqlite3
from importlib import resources
from pathlib import Path

from pricer import util
from pricer.util import now_iso

SCHEMA_VERSION = "2"

# Columns added after version 1, for databases that already exist.
ADDED_COLUMNS = (("printing", "multiverse_ids", "TEXT"), ("listing", "raw_multiverse_id", "TEXT"))


def default_db_path() -> Path:
    """data/pricer.db in the app folder. The first call copies a database from the old app-data folder."""
    path = util.data_dir() / "pricer.db"
    if not path.exists() and not os.environ.get("PRICER_HOME"):
        _copy_legacy(util.legacy_data_dir(), path)
    return path


def _copy_legacy(old: Path, path: Path) -> None:
    src_path = old / "pricer.db"
    if old.resolve() == path.parent.resolve() or not src_path.is_file():
        return
    tmp = path.with_suffix(".copying")
    tmp.unlink(missing_ok=True)
    src, dst = sqlite3.connect(src_path), sqlite3.connect(tmp)
    try:
        src.backup(dst)  # includes rows still in the write-ahead log, which a plain file copy would lose
    finally:
        dst.close()
        src.close()
    tmp.replace(path)
    if (old / "settings.json").is_file() and not (path.parent / "settings.json").exists():
        shutil.copy2(old / "settings.json", path.parent / "settings.json")


def connect(path: str | Path | None = None, init: bool = True) -> sqlite3.Connection:
    """Open the database. init=False skips schema setup, which writes, so a reader never
    waits for the write lock while another connection (e.g. a running update) holds it."""
    path = Path(path) if path else default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if init:
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        init_schema(con)
    return con


def init_schema(con: sqlite3.Connection) -> None:
    """Create whatever is missing. Nothing is written to a database that is up to date, so opening it never waits
    for an update that is holding the write lock."""
    sql = resources.files("pricer").joinpath("schema.sql").read_text(encoding="utf-8")
    con.executescript(sql)
    for table, column, kind in ADDED_COLUMNS:
        if column not in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    if get_meta(con, "schema_version") != SCHEMA_VERSION:
        set_meta(con, "schema_version", SCHEMA_VERSION)
    from pricer.sites import seed_sites

    seed_sites(con)
    con.commit()


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def get_meta(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def start_run(con: sqlite3.Connection, kind: str, site_id: str | None, source: str | None) -> int:
    cur = con.execute(
        "INSERT INTO scrape_run (site_id, kind, source, started_at) VALUES (?, ?, ?, ?)",
        (site_id, kind, source, now_iso()),
    )
    return cur.lastrowid


def finish_run(con: sqlite3.Connection, run_id: int, status: str = "ok", **counts) -> None:
    cols = ", ".join(f"{k} = ?" for k in counts)
    params = list(counts.values())
    sql = f"UPDATE scrape_run SET finished_at = ?, status = ?{', ' + cols if cols else ''} WHERE run_id = ?"
    con.execute(sql, [now_iso(), status, *params, run_id])
