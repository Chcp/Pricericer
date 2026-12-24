"""The updates themselves: the buttons on the Update prices screen, and the weekly run with no window."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import queue
import traceback
from pathlib import Path

from pricer import db
from pricer.gui.common import workspace


class QueueWriter(io.TextIOBase):
    """File-like object that forwards writes to the window's queue, to be shown in the log."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, s: str) -> int:
        if s:
            self.q.put(("log", s))
        return len(s)

    def flush(self) -> None:  # pragma: no cover - nothing buffered
        pass


def store_args(db_path, slow_minutes: float) -> argparse.Namespace:
    return argparse.Namespace(db=str(db_path), store=None, game=None, max_pages=100, no_catalogue=False,
                              slow_minutes=slow_minutes)


def update(kind: str, db_path: Path, reports: Path, files: dict, download: set) -> None:
    """Run one update to the end. Everything it has to say is printed.

    kind: "stores" (sale prices), "rematch" (match and report only), "import" (CSVs, match, report, and the
    catalogues in `download`) or "refresh" (catalogues as well).
    """
    from pricer import cli

    out = str(reports)
    if kind == "stores":
        cli.cmd_update_stores(store_args(db_path, cli.SLOW_MINUTES))
    elif kind == "rematch":
        ns = argparse.Namespace(db=str(db_path), site=None, game=None, new_only=False, out=out)
        cli.cmd_match(ns)
        cli.cmd_report(ns)
    else:
        ns = argparse.Namespace(
            db=str(db_path), out=out, scryfall_file=None, fab_dir=None,
            skip_mtg=kind == "import" and "mtg" not in download,
            skip_fab=kind == "import" and "fab" not in download,
            mtgmate=files["mtgmate"] or None, gameology=files["gameology"] or None, gg_fab=files["gg_fab"] or None,
        )
        cli.cmd_phase1(ns)


def update_stores_unattended() -> int:
    """The weekly task: no window, everything it says goes to reports/store_update.log."""
    from pricer import cli

    with open(workspace() / "reports" / "store_update.log", "w", encoding="utf-8", buffering=1) as log, \
            contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        print(f"Store update started {dt.datetime.now():%Y-%m-%d %H:%M}")
        try:
            code = cli.cmd_update_stores(store_args(db.default_db_path(), cli.SLOW_MINUTES_UNATTENDED))
        except Exception:
            traceback.print_exc()
            code = 1
        print(f"Finished {dt.datetime.now():%Y-%m-%d %H:%M}")
    return code
