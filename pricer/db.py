"""Database connection and small write helpers."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

from pricer.util import data_dir, now_iso

SCHEMA_VERSION = "1"


def default_db_path() -> Path:
    return data_dir() / "pricer.db"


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
    sql = resources.files("pricer").joinpath("schema.sql").read_text(encoding="utf-8")
    con.executescript(sql)
    con.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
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
