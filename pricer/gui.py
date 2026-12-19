"""Pricer desktop app: a Tkinter window over the same pipeline as the command line.

Run with `pricer-gui`, `python -m pricer.gui`, or the packaged Pricer.exe.
Long jobs (catalogue download, import, match) run on a worker thread with their own
database connection; their printed progress is streamed into the log panel.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pricer import __version__ as VERSION
from pricer import db
from pricer.util import norm_name

APP_TITLE = "Pricer"

SOURCES = (
    # (key used by cli.cmd_phase1, label, default file name in inputs/)
    ("mtgmate", "MTG Mate buylist", "mtgmate_buylist.csv"),
    ("gameology", "Gameology buylist", "gameology_buylist.csv"),
    ("gg_fab", "Good Games FaB sell prices", "goodgames_fab_sell.csv"),
)
SIDES = (("sell", "Sell"), ("buy_cash", "Buy cash"), ("buy_credit", "Buy credit"))


# --------------------------------------------------------------------------- paths

def workspace() -> Path:
    """Folder holding inputs/ and reports/.

    Packaged app: Documents\\Pricer (visible and easy to find). From source: the repo folder,
    so Pricer.bat, the CLI and the app share the same inputs and reports.
    """
    env = os.environ.get("PRICER_WORKSPACE")
    if env:
        p = Path(env)
    elif getattr(sys, "frozen", False):
        p = documents_dir() / "Pricer"
    else:
        p = Path(__file__).resolve().parents[1]
    try:
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    except OSError:  # e.g. Controlled Folder Access blocks Documents: fall back to app data
        from pricer.util import data_dir

        p = data_dir()
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def documents_dir() -> Path:
    """The user's real Documents folder (follows OneDrive / redirected Documents on Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                            ("d4", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                path = out.value
                ctypes.windll.ole32.CoTaskMemFree(out)
                if path:
                    return Path(path)
        except Exception:
            pass
    return Path.home() / "Documents"


def open_path(path: Path) -> None:
    path = Path(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - opening the user's own file/folder
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def latest(folder: Path, pattern: str) -> Path | None:
    files = sorted(folder.glob(pattern), key=lambda f: f.stat().st_mtime, reverse=True)
    return files[0] if files else None


# --------------------------------------------------------------------------- data helpers

def sku_lookup(con: sqlite3.Connection, query: str, game: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
    """Catalogue SKUs whose name contains every word of query (for picking a review decision)."""
    terms = norm_name(query).split()
    if not terms:
        return []
    where = " AND ".join("p.name_norm LIKE ?" for _ in terms)
    params: list = [f"%{t}%" for t in terms]
    if game:
        where += " AND p.game = ?"
        params.append(game)
    params.append(limit)
    return con.execute(
        f"""SELECT k.sku_id, p.game, p.name, p.set_code, p.collector_number, p.variant_tags, k.finish
            FROM printing p JOIN sku k ON k.printing_id = p.printing_id
            WHERE {where} ORDER BY p.name, p.set_code, p.collector_number, k.finish LIMIT ?""",
        params,
    ).fetchall()


def db_counts(con: sqlite3.Connection) -> dict:
    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "printings": one("SELECT COUNT(*) FROM printing"),
        "listings": one("SELECT COUNT(*) FROM listing"),
        "matched": one("SELECT COUNT(*) FROM listing_match WHERE status = 'matched'"),
        "review": one("SELECT COUNT(*) FROM listing_match WHERE status IN ('review', 'unmatched') AND reviewed = 0"),
    }


class _QueueWriter(io.TextIOBase):
    """File-like object that forwards writes to the GUI log queue."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, s: str) -> int:
        if s:
            self.q.put(("log", s))
        return len(s)

    def flush(self) -> None:  # pragma: no cover - nothing buffered
        pass


# --------------------------------------------------------------------------- the window

class PricerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_TITLE} {VERSION}")
        self.geometry("1150x720")
        self.minsize(900, 560)
        self.ws = workspace()
        self.db_path = db.default_db_path()
        db.connect(self.db_path).close()  # create/upgrade the schema once; later GUI reads use init=False
        self.q: queue.Queue = queue.Queue()
        self.busy = False

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", rowheight=24)
        style.configure("Status.TLabel", padding=(8, 4))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        self._build_update_tab()
        self._build_search_tab()
        self._build_review_tab()

        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status, style="Status.TLabel", anchor="w").pack(fill="x")
        self.refresh_status()
        self.after(100, self._drain_queue)

    # ----------------------------------------------------------------- Update tab
    def _read_con(self) -> sqlite3.Connection:
        """Connection for GUI reads and review saves: no schema writes, so it never blocks on a running job."""
        return db.connect(self.db_path, init=False)

    def report_callback_exception(self, exc, val, tb) -> None:  # noqa: D401 - Tk hook
        """Show unexpected errors instead of failing silently in the windowed app."""
        messagebox.showerror(APP_TITLE, f"Something went wrong:\n\n{exc.__name__}: {val}", parent=self)

    def _build_update_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=12)
        self.nb.add(f, text="  Update prices  ")

        files = ttk.LabelFrame(f, text="Store exports (CSV)", padding=10)
        files.pack(fill="x")
        self.file_vars: dict[str, tk.StringVar] = {}
        for row, (key, label, default) in enumerate(SOURCES):
            ttk.Label(files, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
            path = self.ws / "inputs" / default
            v = tk.StringVar(value=str(path) if path.exists() else "")
            self.file_vars[key] = v
            ttk.Entry(files, textvariable=v).grid(row=row, column=1, sticky="ew", pady=3)
            ttk.Button(files, text="Browse...", command=lambda v=v: self._browse(v)).grid(row=row, column=2, padx=4)
            ttk.Button(files, text="Clear", command=lambda v=v: v.set("")).grid(row=row, column=3)
        files.columnconfigure(1, weight=1)
        ttk.Label(files, foreground="#555",
                  text=f"Files named as above in {self.ws / 'inputs'} are picked up automatically. Blank = skip.") \
            .grid(row=len(SOURCES), column=0, columnspan=4, sticky="w", pady=(6, 0))

        acts = ttk.Frame(f, padding=(0, 10))
        acts.pack(fill="x")
        self.run_buttons = [
            ttk.Button(acts, text="Full refresh (download catalogues + import + match)",
                       command=lambda: self.run_job("refresh")),
            ttk.Button(acts, text="Import + match only (no downloads)", command=lambda: self.run_job("import")),
            ttk.Button(acts, text="Re-match + report", command=lambda: self.run_job("rematch")),
        ]
        for b in self.run_buttons:
            b.pack(side="left", padx=(0, 6))
        ttk.Button(acts, text="Open latest report", command=self._open_report).pack(side="right")
        ttk.Button(acts, text="Reports folder", command=lambda: open_path(self.ws / "reports")).pack(side="right", padx=6)
        ttk.Button(acts, text="Inputs folder", command=lambda: open_path(self.ws / "inputs")).pack(side="right")

        self.progress = ttk.Progressbar(f, mode="indeterminate")
        self.progress.pack(fill="x")

        logf = ttk.LabelFrame(f, text="Log", padding=4)
        logf.pack(fill="both", expand=True, pady=(8, 0))
        self.log = tk.Text(logf, height=12, wrap="word", font=("Consolas", 10), state="disabled")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self._log(f"Database: {self.db_path}\nWorkspace: {self.ws}\n")

    def _browse(self, var: tk.StringVar) -> None:
        start = Path(var.get()).parent if var.get() else self.ws / "inputs"
        p = filedialog.askopenfilename(parent=self, initialdir=str(start), title="Choose a CSV export",
                                       filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if p:
            var.set(p)

    def _open_report(self) -> None:
        p = latest(self.ws / "reports", "match_report_*.md")
        if p:
            open_path(p)
        else:
            messagebox.showinfo(APP_TITLE, "No report yet. Run an update first.", parent=self)

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    # ----------------------------------------------------------------- jobs (worker thread)
    def run_job(self, kind: str) -> None:
        if self.busy:
            return
        files = {k: v.get().strip() for k, v in self.file_vars.items()}
        missing = [p for p in files.values() if p and not Path(p).is_file()]
        if missing:
            messagebox.showerror(APP_TITLE, "File not found:\n" + "\n".join(missing), parent=self)
            return
        if kind in ("refresh", "import") and not any(files.values()):
            if not messagebox.askyesno(APP_TITLE, "No store CSVs chosen. Continue anyway?", parent=self):
                return
        download = set()
        if kind == "import":
            empty = self._empty_catalogues()
            if empty:
                names = " and ".join({"mtg": "MTG", "fab": "FaB"}[g] for g in empty)
                if not messagebox.askyesno(APP_TITLE, f"The {names} card catalogue has not been downloaded yet, "
                                           "so nothing could be matched.\n\nDownload it now as part of this run?",
                                           parent=self):
                    return
                download = set(empty)
        self._set_busy(True)
        self._log(f"\n=== {kind} started ===\n")
        threading.Thread(target=self._job, args=(kind, files, download), daemon=True).start()

    def _empty_catalogues(self) -> list[str]:
        try:
            con = self._read_con()
            have = {r[0] for r in con.execute("SELECT DISTINCT game FROM printing")}
            con.close()
        except sqlite3.Error:
            return []
        return [g for g in ("mtg", "fab") if g not in have]

    def _job(self, kind: str, files: dict, download: set | None = None) -> None:
        from pricer import cli

        writer = _QueueWriter(self.q)
        try:
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                out = str(self.ws / "reports")
                if kind == "rematch":
                    ns = argparse.Namespace(db=str(self.db_path), site=None, game=None, new_only=False, out=out)
                    cli.cmd_match(ns)
                    cli.cmd_report(ns)
                else:
                    ns = argparse.Namespace(
                        db=str(self.db_path), out=out, scryfall_file=None, fab_dir=None,
                        skip_mtg=kind == "import" and "mtg" not in (download or ()),
                        skip_fab=kind == "import" and "fab" not in (download or ()),
                        mtgmate=files["mtgmate"] or None, gameology=files["gameology"] or None,
                        gg_fab=files["gg_fab"] or None,
                    )
                    cli.cmd_phase1(ns)
            self.q.put(("done", kind))
        except Exception as e:  # report to the user, keep the app alive
            self.q.put(("log", traceback.format_exc()))
            self.q.put(("error", f"{type(e).__name__}: {e}"))

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "done":
                    self._set_busy(False)
                    self._log(f"=== {payload} finished ===\n")
                    self.refresh_status()
                    self.load_review()
                elif kind == "error":
                    self._set_busy(False)
                    self.refresh_status()
                    messagebox.showerror(APP_TITLE, f"The update stopped with an error:\n\n{payload}", parent=self)
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for b in self.run_buttons:
            b.configure(state="disabled" if busy else "normal")
        if busy:
            self.progress.start(12)
            self.status.set("Working... (the first full refresh downloads about 55 MB)")
        else:
            self.progress.stop()

    def refresh_status(self) -> None:
        try:
            con = self._read_con()
            c = db_counts(con)
            con.close()
            self.status.set(f"{c['printings']:,} catalogue printings  |  {c['listings']:,} store listings  |  "
                            f"{c['matched']:,} matched  |  {c['review']:,} to review")
        except Exception as e:  # database locked by a running job etc.
            self.status.set(f"Database: {e}")

    # ----------------------------------------------------------------- Search tab
    def _build_search_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=12)
        self.nb.add(f, text="  Search  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Card name:").pack(side="left")
        self.search_var = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.search_var, width=50)
        e.pack(side="left", padx=6)
        e.bind("<Return>", lambda _e: self.do_search())
        self.game_var = tk.StringVar(value="All")
        ttk.Label(top, text="Game:").pack(side="left", padx=(12, 4))
        ttk.Combobox(top, textvariable=self.game_var, values=["All", "MTG", "FaB"], width=6,
                     state="readonly").pack(side="left")
        ttk.Button(top, text="Search", command=self.do_search).pack(side="left", padx=6)
        self.search_info = tk.StringVar()
        ttk.Label(top, textvariable=self.search_info, foreground="#555").pack(side="left", padx=8)

        cols = ("card", "set", "num", "finish", "tags", "site", "sell", "buy_cash", "buy_credit")
        heads = ("Card", "Set", "#", "Finish", "Variant", "Store", "Sell", "Buy cash", "Buy credit")
        widths = (240, 60, 60, 70, 160, 100, 110, 110, 110)
        self.search_tree = self._tree(f, cols, heads, widths)

    def do_search(self) -> None:
        from pricer.search import search

        q = self.search_var.get().strip()
        if not q:
            return
        game = {"MTG": "mtg", "FaB": "fab"}.get(self.game_var.get())
        try:
            con = self._read_con()
            results = search(con, q, game=game, limit=200)
            con.close()
        except (sqlite3.Error, ValueError, TypeError) as e:
            messagebox.showerror(APP_TITLE, f"Search failed: {e}", parent=self)
            return
        t = self.search_tree
        t.delete(*t.get_children())
        t.tag_configure("cont", foreground="#666")
        for d in results:
            first = True
            for site, sides in sorted(d["sites"].items()):
                cells = []
                for side, _label in SIDES:
                    if side in sides:
                        price, qty, cur = sides[side]
                        extra = "" if qty is None else f" ({qty})"
                        cells.append(("-" if price is None else f"{cur} {price:.2f}") + extra)
                    else:
                        cells.append("")
                t.insert("", "end", tags=() if first else ("cont",),
                         values=(d["name"], d["set"], d["number"], d["finish"], d["tags"] or "", site, *cells))
                first = False
        self.search_info.set(f"{len(results)} printing(s). Numbers in brackets: stock (sell) or how many they buy."
                             if results else "No matches (has an update been run?)")

    # ----------------------------------------------------------------- Review tab
    def _build_review_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=12)
        self.nb.add(f, text="  Review matches  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Store listings the matcher was unsure about. Decisions are kept on every future run.") \
            .pack(side="left")
        ttk.Button(top, text="Reload", command=self.load_review).pack(side="right")

        cols = ("site", "title", "set", "variant", "num", "finish", "status", "conf", "suggestion", "reason")
        heads = ("Store", "Listing", "Set", "Variant", "#", "Finish", "Status", "Conf.", "Suggested printing", "Reason")
        widths = (90, 230, 60, 110, 50, 70, 75, 50, 250, 200)
        self.review_tree = self._tree(f, cols, heads, widths)
        self.review_tree.bind("<Double-1>", lambda e: self.pick_sku()
                              if self.review_tree.identify_region(e.x, e.y) == "cell" else None)

        bar = ttk.Frame(f, padding=(0, 8, 0, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="Accept suggestion", command=self.accept_suggestion).pack(side="left")
        ttk.Button(bar, text="Choose printing...", command=self.pick_sku).pack(side="left", padx=6)
        ttk.Button(bar, text="No match", command=self.mark_none).pack(side="left")
        self.review_info = tk.StringVar()
        ttk.Label(bar, textvariable=self.review_info, foreground="#555").pack(side="left", padx=12)
        self.review_rows: dict[str, sqlite3.Row] = {}
        self.load_review()

    def load_review(self) -> None:
        from pricer.report import review_rows

        try:
            con = self._read_con()
            rows = review_rows(con)
            con.close()
        except sqlite3.Error as e:
            self.review_info.set(f"Could not load: {e}")
            return
        t = self.review_tree
        t.delete(*t.get_children())
        self.review_rows = {}
        for r in rows[:5000]:
            sug = ""
            if r["sku_id"]:
                sug = f"{r['suggested_name']} - {(r['suggested_set'] or '').upper()} #{r['suggested_number']}"
                if r["suggested_tags"]:
                    sug += f" [{r['suggested_tags']}]"
            iid = t.insert("", "end", values=(
                r["site_id"], r["raw_title"], r["raw_set_code"] or r["raw_set"] or "", r["raw_variant"] or "",
                r["raw_collector_number"] or "", r["raw_finish"] or "", r["status"], f"{r['confidence']:.2f}",
                sug, r["reason"] or ""))
            self.review_rows[iid] = r
        more = f" (showing first 5,000 of {len(rows):,})" if len(rows) > 5000 else ""
        self.review_info.set(f"{len(rows):,} to review{more}")

    def _selected_reviews(self) -> list[tuple[str, sqlite3.Row]]:
        sel = self.review_tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select one or more rows first (Ctrl/Shift-click for several).", parent=self)
        return [(iid, self.review_rows[iid]) for iid in sel]

    def _apply(self, decisions: list[tuple[str, int, str | None]], note: str) -> None:
        from pricer.match.engine import apply_review

        if self.busy:
            messagebox.showinfo(APP_TITLE, "Wait for the running update to finish.", parent=self)
            return
        try:
            con = self._read_con()
            for _iid, listing_id, sku in decisions:
                apply_review(con, listing_id, sku, note)
            con.commit()
            con.close()
        except (sqlite3.Error, ValueError) as e:
            messagebox.showerror(APP_TITLE, f"Could not save: {e}", parent=self)
            return
        for iid, _l, _s in decisions:
            if self.review_tree.exists(iid):
                self.review_tree.delete(iid)
            self.review_rows.pop(iid, None)
        self.review_info.set(f"Saved {len(decisions)} decision(s). {len(self.review_rows):,} left in this list.")
        self.refresh_status()

    def accept_suggestion(self) -> None:
        sel = self._selected_reviews()
        decisions = [(iid, r["listing_id"], r["sku_id"]) for iid, r in sel if r["sku_id"]]
        if sel and not decisions:
            messagebox.showinfo(APP_TITLE, "The selected rows have no suggestion. Use Choose printing.", parent=self)
        if decisions:
            self._apply(decisions, "desktop app: accepted")

    def mark_none(self) -> None:
        sel = self._selected_reviews()
        if sel:
            self._apply([(iid, r["listing_id"], None) for iid, r in sel], "desktop app: no match")

    def pick_sku(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_TITLE, "Wait for the running update to finish.", parent=self)
            return
        sel = self._selected_reviews()
        if not sel:
            return
        first = sel[0][1]
        chosen = [(iid, r["listing_id"]) for iid, r in sel]  # captured now; the list may be reloaded meanwhile
        SkuPicker(self, first["raw_title"], first["game"],
                  lambda sku: self._apply([(iid, lid, sku) for iid, lid in chosen], "desktop app: chosen"))

    # ----------------------------------------------------------------- shared
    def _tree(self, parent, cols, heads, widths) -> ttk.Treeview:
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True, pady=(8, 0))
        t = ttk.Treeview(box, columns=cols, show="headings", selectmode="extended")
        for c, h, w in zip(cols, heads, widths):
            t.heading(c, text=h, command=lambda c=c, t=t: _sort_tree(t, c))
            t.column(c, width=w, minwidth=40, stretch=c in ("card", "title", "suggestion", "reason"))
        ys = ttk.Scrollbar(box, orient="vertical", command=t.yview)
        xs = ttk.Scrollbar(box, orient="horizontal", command=t.xview)
        t.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        return t


def _sort_tree(t: ttk.Treeview, col: str) -> None:
    desc = getattr(t, "_sort_desc", {}).get(col, False)
    items = [(t.set(i, col), i) for i in t.get_children("")]

    def key(v):
        s = v[0].replace("AUD", "").strip().split(" ")[0]
        try:
            return (0, float(s), "")
        except ValueError:
            return (1, 0.0, v[0].lower())

    items.sort(key=key, reverse=desc)
    for n, (_v, i) in enumerate(items):
        t.move(i, "", n)
    t._sort_desc = {col: not desc}  # type: ignore[attr-defined]


class SkuPicker(tk.Toplevel):
    """Search the catalogue and choose the printing a listing really is."""

    def __init__(self, app: PricerApp, title: str, game: str, on_pick) -> None:
        super().__init__(app)
        self.app, self.game, self.on_pick = app, game, on_pick
        self.title("Choose printing")
        self.geometry("820x460")
        self.transient(app)
        self.grab_set()
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text=f"Listing: {title}", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        row = ttk.Frame(top)
        row.pack(fill="x", pady=(6, 0))
        self.q = tk.StringVar(value=_guess_name(title))
        e = ttk.Entry(row, textvariable=self.q, width=50)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.search())
        ttk.Button(row, text="Search", command=self.search).pack(side="left", padx=6)
        cols = ("name", "set", "num", "finish", "tags", "sku")
        self.t = ttk.Treeview(self, columns=cols, show="headings", selectmode="browse")
        for c, h, w in zip(cols, ("Card", "Set", "#", "Finish", "Variant", "SKU id"), (220, 60, 60, 70, 180, 200)):
            self.t.heading(c, text=h)
            self.t.column(c, width=w)
        self.t.pack(fill="both", expand=True, padx=10)
        self.t.bind("<Double-1>", lambda _e: self.choose())
        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Use this printing", command=self.choose).pack(side="right")
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        self.search()
        e.focus_set()

    def search(self) -> None:
        con = None
        try:
            con = self.app._read_con()
            rows = sku_lookup(con, self.q.get(), self.game)
        except sqlite3.Error as e:
            messagebox.showerror(APP_TITLE, f"Search failed: {e}", parent=self)
            return
        finally:
            if con is not None:
                con.close()
        self.t.delete(*self.t.get_children())
        for r in rows:
            self.t.insert("", "end", values=(r["name"], (r["set_code"] or "").upper(), r["collector_number"] or "",
                                             r["finish"], r["variant_tags"] or "", r["sku_id"]))

    def choose(self) -> None:
        sel = self.t.selection()
        if not sel:
            return
        sku = self.t.set(sel[0], "sku")
        self.destroy()
        self.on_pick(sku)


def _guess_name(title: str) -> str:
    """Card name part of a store title: drop anything in brackets."""
    out, depth = [], 0
    for ch in title or "":
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return " ".join("".join(out).split())


def main() -> int:
    if sys.platform == "win32":
        with contextlib.suppress(Exception):  # crisp text on high-DPI screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = PricerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
