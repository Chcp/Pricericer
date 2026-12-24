"""Pricer desktop app: a Tkinter window over the same pipeline as the command line.

Run with `pricer-gui`, `python -m pricer.gui`, or the packaged Pricer.exe.
Long jobs (catalogue download, import, match) run on a worker thread with their own
database connection; their printed progress is streamed into the log panel.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import math
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pricer import __version__ as VERSION
from pricer import db, schedule
from pricer import theme as th
from pricer.scrape.slow import SLOW_STORES
from pricer.stores import STORES
from pricer.util import app_dir, data_dir, documents_dir, norm_name  # noqa: F401 - documents_dir re-exported

APP_TITLE = "Pricer"

SOURCES = (
    # (key used by cli.cmd_phase1, label, default file name in inputs/)
    ("mtgmate", "MTG Mate buylist", "mtgmate_buylist.csv"),
    ("gameology", "Gameology buylist", "gameology_buylist.csv"),
    ("gg_fab", "Good Games FaB sell prices", "goodgames_fab_sell.csv"),
)
LIST_HELP = """\
Paste any of these on the left and press PRICE LIST.

MOXFIELD TEXT  (*F* foil, *E* etched)
1 Sol Ring (CMM) 703 *F*
4 Lightning Bolt

FAB DECK LIST
3x Sink Below (red)

PRICER LIST  (a table with a heading row, from a sheet or CSV)
Qty,Game,Name,Set,Number,Finish,Edition
1,MTG,Sol Ring,CMM,703,foil,
2,FaB,Sink Below,WTR,WTR215,rainbow,unlimited"""

SIDES = (("sell", "Sell"), ("buy_cash", "Buy cash"), ("buy_credit", "Buy credit"))


# --------------------------------------------------------------------------- paths

def workspace() -> Path:
    """Folder holding inputs/, reports/ and data/ (see util.app_dir)."""
    env = os.environ.get("PRICER_WORKSPACE")
    p = Path(env) if env else app_dir()
    try:
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    except OSError:  # e.g. Controlled Folder Access blocks Documents: fall back to app data
        p = data_dir()
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    return p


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


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    with contextlib.suppress(OSError):
        settings_path().write_text(json.dumps(settings, indent=2), encoding="utf-8")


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

def opening_place(screen_w: int, screen_h: int, scale: float, need: int) -> tuple[int, int, int, int]:
    """Width, height, left and top of the window when Pricer opens, in real pixels.

    1280 x 800 is for a display at 100%: at 200% the text is twice as big, so the window has to be too. It is
    never narrower than ``need`` (the header), and never larger than the screen less its frame and the taskbar.
    """
    room_w, room_h = screen_w - round(16 * scale), screen_h - round(88 * scale)
    w = min(room_w, max(need, round(1280 * scale)))
    h = min(room_h, round(800 * scale))
    return w, h, (room_w - w) // 2, (room_h - h) // 2


class PricerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_TITLE}  |  Market Terminal")
        self.ws = workspace()
        self.db_path = db.default_db_path()
        db.connect(self.db_path).close()  # create/upgrade the schema once; later GUI reads use init=False
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.f = th.apply(self)
        self.dpi = th.display_scale(self)
        self.settings = load_settings()
        self.sizers: dict[str, ColumnSizer] = {}
        self.scale = th.set_scale(self, self.f, float(self.settings.get("scale", 1.0)))

        self._build_menu()
        self._build_header()
        self._build_scale_bar()
        self.status = tk.StringVar()  # packed before the tabs so it keeps its place at any scale
        ttk.Label(self, textvariable=self.status, style="Status.TLabel", anchor="w").pack(side="bottom", fill="x",
                                                                                          pady=(10, 0))
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=14, pady=(10, 0))
        self._build_search_tab()
        self._build_list_tab()
        self._build_update_tab()
        self._build_review_tab()

        self.status.set(f"DB  {self.db_path}     WORKSPACE  {self.ws}     v{VERSION}")
        self.refresh_status()
        self._place_window()
        th.dark_title_bar(self)
        if self.settings.get("show_scale_bar"):
            self.toggle_scale_bar(True)
        self._upgrade_notice()
        self.after(100, self._drain_queue)
        self._tick()

    def px(self, n: int) -> int:
        """A size given for a display at 100%, in this display's pixels."""
        return round(n * self.dpi)

    def _place_window(self) -> None:
        self.update_idletasks()  # the header's own width is known only now
        w, h, x, y = opening_place(self.winfo_screenwidth(), self.winfo_screenheight(), self.dpi,
                                   self.header.winfo_reqwidth())
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(w, self.px(1000)), min(h, self.px(620)))

    def _upgrade_notice(self) -> None:
        """After an upgrade from 0.1: say what one Full refresh will put right."""
        con = self._read_con()
        old_mtg = con.execute("SELECT EXISTS (SELECT 1 FROM printing WHERE game = 'mtg') AND NOT EXISTS "
                              "(SELECT 1 FROM printing WHERE multiverse_ids IS NOT NULL)").fetchone()[0]
        con.close()
        if old_mtg:
            self.search_info.set("Run DATA FEED > FULL REFRESH once: it adds Multiverse IDs and MTG Mate's buy quantities.")

    def _read_con(self) -> sqlite3.Connection:
        """Connection for GUI reads and review saves: no schema writes, so it never blocks on a running job."""
        return db.connect(self.db_path, init=False)

    def report_callback_exception(self, exc, val, tb) -> None:  # noqa: D401 - Tk hook
        """Show unexpected errors instead of failing silently in the windowed app."""
        messagebox.showerror(APP_TITLE, f"Something went wrong:\n\n{exc.__name__}: {val}", parent=self)

    # ----------------------------------------------------------------- main menu and scaling bar
    def _build_menu(self) -> None:
        strip = ttk.Frame(self, style="Menu.TFrame", padding=(6, 2))
        strip.pack(fill="x")
        menu_opts = dict(tearoff=0, bg=th.PANEL_2, fg=th.TEXT, activebackground=th.ACCENT_DIM,
                         activeforeground=th.ACCENT, selectcolor=th.ACCENT, bd=0, font=self.f["ui"])

        file_btn = ttk.Menubutton(strip, text="File", style="Menu.TMenubutton")
        fm = tk.Menu(file_btn, **menu_opts)
        fm.add_command(label="Open inputs folder", command=lambda: open_path(self.ws / "inputs"))
        fm.add_command(label="Open reports folder", command=lambda: open_path(self.ws / "reports"))
        fm.add_command(label="Open latest report", command=self._open_report)
        fm.add_separator()
        fm.add_command(label="Exit", command=self.destroy)
        file_btn["menu"] = fm
        file_btn.pack(side="left")

        view_btn = ttk.Menubutton(strip, text="View", style="Menu.TMenubutton")
        vm = tk.Menu(view_btn, **menu_opts)
        self.scale_bar_var = tk.BooleanVar(value=False)
        vm.add_checkbutton(label="Scaling bar", variable=self.scale_bar_var,
                           command=lambda: self.toggle_scale_bar(self.scale_bar_var.get()))
        vm.add_separator()
        vm.add_command(label="Zoom in", accelerator="Ctrl +", command=lambda: self.set_ui_scale(self.scale + 0.1))
        vm.add_command(label="Zoom out", accelerator="Ctrl -", command=lambda: self.set_ui_scale(self.scale - 0.1))
        vm.add_command(label="Actual size (100%)", accelerator="Ctrl 0", command=lambda: self.set_ui_scale(1.0))
        vm.add_separator()
        vm.add_command(label="Reset column widths", command=self.reset_columns)
        view_btn["menu"] = vm
        view_btn.pack(side="left")

        for keys, delta in (("<Control-equal>", 0.1), ("<Control-plus>", 0.1), ("<Control-KP_Add>", 0.1),
                            ("<Control-minus>", -0.1), ("<Control-KP_Subtract>", -0.1)):
            self.bind_all(keys, lambda _e, d=delta: self.set_ui_scale(self.scale + d))
        self.bind_all("<Control-0>", lambda _e: self.set_ui_scale(1.0))

    def _build_scale_bar(self) -> None:
        bar = ttk.Frame(self, style="Bar.TFrame", padding=(18, 6))
        ttk.Label(bar, text="INTERFACE SCALE", style="PanelSection.TLabel").pack(side="left", padx=(0, 12))
        ttk.Button(bar, text="−", width=3, command=lambda: self.set_ui_scale(self.scale - 0.1)).pack(side="left")
        self.scale_var = tk.DoubleVar(value=self.scale * 100)
        sl = ttk.Scale(bar, from_=th.MIN_SCALE * 100, to=th.MAX_SCALE * 100, variable=self.scale_var,
                       orient="horizontal", length=260)
        sl.pack(side="left", padx=8)
        sl.bind("<ButtonRelease-1>", lambda _e: self.set_ui_scale(self.scale_var.get() / 100))
        ttk.Button(bar, text="+", width=3, command=lambda: self.set_ui_scale(self.scale + 0.1)).pack(side="left")
        self.scale_text = tk.StringVar()
        ttk.Label(bar, textvariable=self.scale_text, style="Clock.TLabel", width=6).pack(side="left", padx=(12, 0))
        ttk.Button(bar, text="Reset", style="Ghost.TButton", command=lambda: self.set_ui_scale(1.0)).pack(side="left")
        ttk.Button(bar, text="✕", style="Ghost.TButton", width=3,
                   command=lambda: self.toggle_scale_bar(False)).pack(side="right")
        self.scale_bar = bar
        self.scale_text.set(f"{round(self.scale * 100)}%")

    def toggle_scale_bar(self, show: bool) -> None:
        self.scale_bar_var.set(show)
        if show:
            self.scale_bar.pack(fill="x", after=self.progress)
        else:
            self.scale_bar.pack_forget()
        self.settings["show_scale_bar"] = show
        save_settings(self.settings)

    def set_ui_scale(self, scale: float) -> None:
        """Resize the whole interface (fonts, table rows) and remember it for next time."""
        self.scale = th.set_scale(self, self.f, round(scale * 20) / 20)  # steps of 5%
        self.scale_var.set(self.scale * 100)
        self.scale_text.set(f"{round(self.scale * 100)}%")
        self.settings["scale"] = self.scale
        save_settings(self.settings)

    def reset_columns(self) -> None:
        """Put every table back to its default column widths."""
        self.settings.pop("columns", None)
        save_settings(self.settings)
        for sizer in self.sizers.values():
            sizer.reset()

    # ----------------------------------------------------------------- header: wordmark, KPIs, state, clock
    def _build_header(self) -> None:
        bar = self.header = ttk.Frame(self, style="Bar.TFrame", padding=(18, 12))
        bar.pack(fill="x")
        brand = ttk.Frame(bar, style="Bar.TFrame")
        brand.pack(side="left", padx=(0, 28))
        ttk.Label(brand, text="PRICER", style="Wordmark.TLabel").pack(anchor="w")
        ttk.Label(brand, text="AU CARD MARKET TERMINAL", style="Sub.TLabel").pack(anchor="w")

        # Packed before the figures, so a narrow window cuts off a figure and not the clock.
        right = ttk.Frame(bar, style="Bar.TFrame")
        right.pack(side="right")
        self.clock = tk.StringVar()
        ttk.Label(right, textvariable=self.clock, style="Clock.TLabel").pack(anchor="e")
        self.state_var = tk.StringVar(value="\u25cf  READY")
        self.state_lab = ttk.Label(right, textvariable=self.state_var, style="Live.TLabel")
        self.state_lab.pack(anchor="e", pady=(4, 0))

        self.kpi: dict[str, tuple[tk.StringVar, ttk.Label]] = {}
        for key, label in (("printings", "CATALOGUE"), ("listings", "STORE LISTINGS"),
                           ("rate", "MATCH RATE"), ("review", "REVIEW QUEUE")):
            ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=(0, 18))
            tile = ttk.Frame(bar, style="Bar.TFrame")
            tile.pack(side="left", padx=(0, 22))
            ttk.Label(tile, text=label, style="KpiLabel.TLabel").pack(anchor="w")
            v = tk.StringVar(value="--")
            lab = ttk.Label(tile, textvariable=v, style="KpiValue.TLabel")
            lab.pack(anchor="w")
            self.kpi[key] = (v, lab)

        # Thin activity line under the header: an empty hairline when idle, a moving accent while updating.
        self.progress = ttk.Progressbar(self, mode="determinate", value=0, style="Horizontal.TProgressbar")
        self.progress.pack(fill="x")

    def _tick(self) -> None:
        self.clock.set(time.strftime("%a %d %b  %H:%M:%S").upper())
        self.after(1000, self._tick)

    def refresh_status(self) -> None:
        try:
            con = self._read_con()
            c = db_counts(con)
            con.close()
        except Exception:  # database busy: keep the last figures
            return
        self.kpi["printings"][0].set(f"{c['printings']:,}")
        self.kpi["listings"][0].set(f"{c['listings']:,}")
        rate = c["matched"] / c["listings"] * 100 if c["listings"] else 0.0
        self.kpi["rate"][0].set(f"{rate:.1f}%" if c["listings"] else "--")
        self.kpi["rate"][1].configure(style="KpiUp.TLabel" if rate >= 95 else "KpiValue.TLabel")
        self.kpi["review"][0].set(f"{c['review']:,}")
        self.kpi["review"][1].configure(style="KpiWarn.TLabel" if c["review"] else "KpiValue.TLabel")

    # ----------------------------------------------------------------- Data feed tab
    def _panel(self, parent, title: str, **pack) -> ttk.Frame:
        outer = ttk.Frame(parent, style="Panel.TFrame", padding=(14, 10, 14, 12))
        outer.pack(**pack)
        ttk.Label(outer, text=title.upper(), style="PanelSection.TLabel").pack(anchor="w", pady=(0, 8))
        inner = ttk.Frame(outer, style="Bar.TFrame")
        inner.pack(fill="both", expand=True)
        return inner

    def _build_update_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=(0, 14, 0, 0))
        self.nb.add(f, text="DATA FEED")

        files = self._panel(f, "Store feeds  /  CSV exports", fill="x")
        self.file_vars: dict[str, tk.StringVar] = {}
        for row, (key, label, default) in enumerate(SOURCES):
            ttk.Label(files, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 14), pady=4)
            path = self.ws / "inputs" / default
            v = tk.StringVar(value=str(path) if path.exists() else "")
            self.file_vars[key] = v
            ttk.Entry(files, textvariable=v, font=self.f["mono_s"]).grid(row=row, column=1, sticky="ew", pady=4)
            ttk.Button(files, text="Browse", command=lambda v=v: self._browse(v)).grid(row=row, column=2, padx=(8, 4))
            ttk.Button(files, text="Clear", style="Ghost.TButton", command=lambda v=v: v.set("")).grid(row=row, column=3)
        files.columnconfigure(1, weight=1)
        ttk.Label(files, style="PanelMuted.TLabel",
                  text=f"Files with these names in {self.ws / 'inputs'} load automatically, "
                       "with any _part2, _part3 ... files beside them. Blank feeds are skipped.") \
            .grid(row=len(SOURCES), column=0, columnspan=4, sticky="w", pady=(8, 0))

        shops = self._panel(f, f"Store sale prices  /  {len(STORES) + len(SLOW_STORES)} Australian stores + US market prices for FaB", fill="x", pady=(12, 0))
        stores_btn = ttk.Button(shops, text="\u21bb  UPDATE STORE PRICES", style="Accent.TButton",
                                command=lambda: self.run_job("stores"))
        stores_btn.pack(side="left")
        self.weekly_var = tk.BooleanVar(value=schedule.is_on())
        weekly = ttk.Checkbutton(shops, text=f"Update every week by itself ({schedule.WHEN})", variable=self.weekly_var,
                                 command=self.toggle_weekly, style="Panel.TCheckbutton")
        weekly.pack(side="left", padx=(16, 0))
        if not schedule.supported():
            weekly.configure(state="disabled")
        self.stores_info = tk.StringVar(value=self._last_store_update())
        ttk.Label(shops, textvariable=self.stores_info, style="PanelMuted.TLabel").pack(side="right")

        acts = ttk.Frame(f, padding=(0, 12))
        acts.pack(fill="x")
        self.run_buttons = [
            ttk.Button(acts, text="\u21bb  FULL REFRESH", style="Accent.TButton", command=lambda: self.run_job("refresh")),
            ttk.Button(acts, text="IMPORT + MATCH", command=lambda: self.run_job("import")),
            ttk.Button(acts, text="RE-MATCH + REPORT", command=lambda: self.run_job("rematch")),
        ]
        for b in self.run_buttons:
            b.pack(side="left", padx=(0, 8))
        self.run_buttons.append(stores_btn)
        ttk.Button(acts, text="Latest report", style="Ghost.TButton", command=self._open_report).pack(side="right")
        ttk.Button(acts, text="Reports", style="Ghost.TButton",
                   command=lambda: open_path(self.ws / "reports")).pack(side="right")
        ttk.Button(acts, text="Inputs", style="Ghost.TButton",
                   command=lambda: open_path(self.ws / "inputs")).pack(side="right")

        logp = self._panel(f, "Event log", fill="both", expand=True)
        self.log = tk.Text(logp, height=12, wrap="word", font=self.f["mono_s"], state="disabled",
                           bg=th.PANEL, fg=th.TEXT, insertbackground=th.ACCENT, relief="flat", borderwidth=0,
                           highlightthickness=0, selectbackground=th.ACCENT_DIM, padx=4, pady=2)
        self.log.tag_configure("ts", foreground=th.DIM)
        self.log.tag_configure("head", foreground=th.ACCENT)
        self.log.tag_configure("err", foreground=th.DOWN)
        sb = ttk.Scrollbar(logp, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self._log(f"Database   {self.db_path}\nWorkspace  {self.ws}\n")

    def _last_store_update(self) -> str:
        con = self._read_con()
        last, n = con.execute("SELECT MAX(finished_at), COUNT(DISTINCT site_id) FROM scrape_run WHERE kind = 'scrape' "
                              "AND rows_seen > 0 AND finished_at > datetime('now', '-60 days')").fetchone()
        con.close()
        if not last:
            return "Not collected yet"
        when = dt.datetime.fromisoformat(last).astimezone()
        return f"Last collected {when:%a %d %b %H:%M} from {n} stores"

    def toggle_weekly(self) -> None:
        """Turn the weekly Windows task on or off, and show what Windows really has afterwards."""
        try:
            (schedule.turn_on if self.weekly_var.get() else schedule.turn_off)()
            self._log(f"Weekly update {'on: ' + schedule.WHEN if self.weekly_var.get() else 'off'}\n", "head")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Windows did not accept the weekly update:\n\n{e}", parent=self)
        self.weekly_var.set(schedule.is_on())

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

    def _log(self, text: str, tag: str | None = None) -> None:
        self.log.configure(state="normal")
        if tag:
            self.log.insert("end", time.strftime("%H:%M:%S  "), "ts")
        self.log.insert("end", text, tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    # ----------------------------------------------------------------- jobs (worker thread)
    def run_job(self, kind: str) -> None:
        if self.busy:
            return
        files = {k: v.get().strip() for k, v in self.file_vars.items()} if kind != "stores" else {}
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
                if not messagebox.askyesno(APP_TITLE, f"The {names} card catalogue is missing, or was "
                                           "downloaded before Multiverse IDs were added.\n\nDownload it now as part of this run?",
                                           parent=self):
                    return
                download = set(empty)
        self._set_busy(True)
        self._log(f"{kind.upper()} started\n", "head")
        threading.Thread(target=self._job, args=(kind, files, download), daemon=True).start()

    def _empty_catalogues(self) -> list[str]:
        try:
            con = self._read_con()
            have = {r[0] for r in con.execute("SELECT DISTINCT game FROM printing WHERE game = 'fab' "
                                              "OR multiverse_ids IS NOT NULL")}  # MTG needs its Multiverse IDs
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
                if kind == "stores":
                    cli.cmd_update_stores(_store_args(self.db_path, cli.SLOW_MINUTES))
                elif kind == "rematch":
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
                    self._log(f"{payload.upper()} complete\n", "head")
                    self.refresh_status()
                    self.stores_info.set(self._last_store_update())
                    self.load_review()
                elif kind == "list":
                    self._show_list(*payload)
                elif kind == "list_error":
                    self.list_button.configure(state="normal")
                    self.list_info.set("The list was not priced.")
                    messagebox.showerror(APP_TITLE, f"Could not price the list:\n\n{payload}", parent=self)
                elif kind == "error":
                    self._set_busy(False)
                    self._log(f"FAILED  {payload}\n", "err")
                    self.refresh_status()
                    messagebox.showerror(APP_TITLE, f"The update stopped with an error:\n\n{payload}", parent=self)
        except queue.Empty:
            pass
        finally:
            self.after(100, self._drain_queue)  # even when a message could not be handled

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for b in self.run_buttons:
            b.configure(state="disabled" if busy else "normal")
        if busy:
            self.progress.configure(mode="indeterminate")
            self.progress.start(10)
            self.state_var.set("\u25cf  UPDATING")
            self.state_lab.configure(style="Busy.TLabel")
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self.state_var.set("\u25cf  READY")
            self.state_lab.configure(style="Live.TLabel")

    # ----------------------------------------------------------------- Price board (search)
    def _build_search_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=(0, 14, 0, 0))
        self.nb.add(f, text="PRICE BOARD")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="\u2315", font=self.f["icon"], foreground=th.ACCENT).pack(side="left", padx=(2, 8))
        self.search_var = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.search_var, style="Command.TEntry", font=self.f["mono"])
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.do_search())
        self.after(200, e.focus_set)
        self.game_var = tk.StringVar(value="All")
        seg = ttk.Frame(top)
        seg.pack(side="left", padx=(10, 0))
        self.game_buttons = {}
        for g in ("All", "MTG", "FaB"):
            b = ttk.Button(seg, text=g.upper(), width=5, command=lambda g=g: self._set_game(g))
            b.pack(side="left", padx=(0, 2))
            self.game_buttons[g] = b
        self._set_game("All", search=False)
        ttk.Button(top, text="SEARCH", style="Accent.TButton", command=self.do_search).pack(side="left", padx=(10, 0))

        self.search_info = tk.StringVar(value="Type a card name or Multiverse ID and press Enter. "
                                            "Cyan = lowest near mint price, green = best cash bid still open.")
        _wrapping(ttk.Label(f, textvariable=self.search_info, style="Muted.TLabel")).pack(fill="x", pady=(10, 0))

        cols = ("card", "set", "num", "finish", "tags", "mv", "site", "sell", "buy_cash", "buy_credit")
        heads = ("CARD", "SET", "#", "FINISH", "VARIANT", "MULTIVERSE", "STORE", "ASK  (SELL)", "BID  (CASH)", "BID  (CREDIT)")
        widths = (230, 55, 60, 80, 140, 105, 185, 190, 120, 120)
        self.search_tree = self._tree(f, "search", cols, heads, widths, numeric=("sell", "buy_cash", "buy_credit", "num"))

    def _set_game(self, g: str, search: bool = True) -> None:
        self.game_var.set(g)
        for name, b in self.game_buttons.items():
            b.configure(style="Accent.TButton" if name == g else "TButton")
        if search and self.search_var.get().strip():
            self.do_search()

    def do_search(self) -> None:
        from pricer.fx import latest_rate
        from pricer.search import (aud_rates, best_bid_sites, condition_label, in_aud, lowest_ask_sites, ordered_sites,
                                   search, site_label)

        q = self.search_var.get().strip()
        if not q:
            return
        game = {"MTG": "mtg", "FaB": "fab"}.get(self.game_var.get())
        try:
            con = self._read_con()
            results = search(con, q, game=game, limit=200)
            rates, usd = aud_rates(con), latest_rate(con)
            con.close()
        except (sqlite3.Error, ValueError, TypeError) as e:
            messagebox.showerror(APP_TITLE, f"Search failed: {e}", parent=self)
            return
        t = self.search_tree
        t.delete(*t.get_children())
        n = 0
        for d in results:
            best, low = best_bid_sites(d), lowest_ask_sites(d)
            first = True
            for site in ordered_sites(d):
                sides = d["sites"][site]
                cells = []
                for side, _label in SIDES:
                    if side in sides:
                        price, qty, cur = sides[side]
                        if qty == 0 and side != "sell":
                            cells.append("not buying")
                            continue
                        extra = "" if qty is None else f"  x{qty}"
                        if side == "sell":
                            extra += f"  {condition_label(d, site)}" if condition_label(d, site) else ""
                            extra += "  LOWEST" if site in low else ""
                        shown = "-" if price is None else f"{price:,.2f}" if cur == "AUD" else in_aud(sides[side], rates)
                        cells.append(shown + extra)
                    else:
                        cells.append("")
                tags = ["odd"] if n % 2 else []
                if site in d["anchors"]:
                    tags.append("market")
                elif site in best and len(d["sites"].keys() - d["anchors"]) > 1:
                    tags.append("best")  # the highest cash bid wins over the dimmed repeat-row style
                elif site in low:
                    tags.append("low")
                elif not first:
                    tags.append("cont")
                t.insert("", "end", tags=tags,
                         values=(d["name"], d["set"], d["number"], d["finish"], _pretty_tags(d["tags"]), d["multiverse"],
                                 site_label(d, site).upper(),
                                 *cells))
                first = False
            n += 1
        us = ""
        if any(d["anchors"] for d in results):
            us = f"  /  US market at US$1 = A${usd[0]:.4f} ({usd[1]})" if usd else "  /  no exchange rate yet: run an update"
        self.search_info.set(f"{len(results)} printing(s)  /  AUD  /  near mint unless marked  /  x = stock on sell side, quantity wanted on bid side{us}"
                             if results else "No matches (has an update been run?)")

    # ----------------------------------------------------------------- Card list
    def _build_list_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=(0, 14, 0, 0))
        self.nb.add(f, text="CARD LIST")
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=2, uniform="part")       # the list and its table share whatever height there is
        f.rowconfigure(3, weight=3, uniform="part")
        top = ttk.Frame(f)
        top.grid(row=0, column=0, sticky="nsew")
        top.rowconfigure(0, weight=1)
        top.columnconfigure(0, weight=1, uniform="half")
        top.columnconfigure(1, weight=1, uniform="half")
        self.list_text = self._text_panel(top, 0, "Paste a card list")
        self.list_text.configure(undo=True, insertbackground=th.ACCENT)
        self.list_summary = self._text_panel(top, 1, "Summary")
        self.list_summary.configure(wrap="word")
        for tag, colour in (("head", th.ACCENT), ("sell", th.UP), ("warn", th.WARN)):
            self.list_summary.tag_configure(tag, foreground=colour)
        self._write_summary(LIST_HELP)

        bar = ttk.Frame(f, padding=(0, 10, 0, 0))
        bar.grid(row=1, column=0, sticky="ew")
        self.list_button = ttk.Button(bar, text="PRICE LIST", style="Accent.TButton", command=self.price_card_list)
        self.list_button.pack(side="left")
        ttk.Button(bar, text="Open file", command=self.open_card_list).pack(side="left", padx=8)
        ttk.Button(bar, text="Clear", style="Ghost.TButton", command=self.clear_card_list).pack(side="left")
        self.any_printing = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Ignore set and number", variable=self.any_printing,
                        style="Plain.TCheckbutton").pack(side="left", padx=(12, 0))
        self.list_outputs = [ttk.Button(bar, text="SALE POST", command=self.open_sale_post, state="disabled"),
                             ttk.Button(bar, text="SAVE CSV", command=self.save_card_list, state="disabled"),
                             ttk.Button(bar, text="COPY TABLE", command=self.copy_card_list, state="disabled")]
        for b in self.list_outputs:
            b.pack(side="right", padx=(8, 0))
        self.list_info = tk.StringVar(value="Every price is per card, in AUD.")
        _wrapping(ttk.Label(f, textvariable=self.list_info, style="Muted.TLabel")).grid(row=2, column=0, sticky="ew",
                                                                                       pady=(8, 0))
        table = ttk.Frame(f)
        table.grid(row=3, column=0, sticky="nsew")

        cols = ("qty", "card", "set", "num", "finish", "ask", "ask_store", "bid", "bid_store", "share", "note")
        heads = ("QTY", "CARD", "SET", "#", "FINISH", "LOWEST SALE", "STORE", "BEST BID (CASH)", "STORE", "BID / SALE", "NOTE")
        widths = (45, 230, 55, 70, 80, 110, 150, 130, 100, 80, 190)
        self.list_tree = self._tree(table, "list", cols, heads, widths, numeric=("qty", "num", "ask", "bid", "share"))
        self.list_tree.bind("<Double-1>", self._list_to_board, add="+")
        self.priced: list = []

    def _text_panel(self, parent, column: int, title: str) -> tk.Text:
        outer = ttk.Frame(parent, style="Panel.TFrame", padding=(14, 10, 14, 12))
        outer.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        ttk.Label(outer, text=title.upper(), style="PanelSection.TLabel").pack(anchor="w", pady=(0, 8))
        t = tk.Text(outer, height=3, width=20, wrap="none", font=self.f["mono_s"], bg=th.PANEL, fg=th.TEXT, relief="flat",
                    borderwidth=0, highlightthickness=0, selectbackground=th.ACCENT_DIM, padx=4, pady=2)
        sb = ttk.Scrollbar(outer, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        return t

    def _write_summary(self, text: str) -> None:
        t = self.list_summary
        t.configure(state="normal")
        t.delete("1.0", "end")
        for line in text.split("\n"):
            tag = ("head" if line.startswith(("LOWEST", "WHERE", "MOXFIELD", "FAB", "PRICER")) else "sell" if line.startswith("HIGHEST")
                   else "warn" if line.startswith("NOT ") else "")
            t.insert("end", line + "\n", tag)
        t.configure(state="disabled")

    def open_card_list(self) -> None:
        p = filedialog.askopenfilename(parent=self, title="Open a card list",
                                       filetypes=[("Card lists", "*.txt *.csv *.dek"), ("All files", "*.*")])
        if not p:
            return
        try:
            text = Path(p).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Could not open the file:\n\n{e}", parent=self)
            return
        self.list_text.delete("1.0", "end")
        self.list_text.insert("1.0", text)
        self.price_card_list()

    def clear_card_list(self) -> None:
        self.list_text.delete("1.0", "end")
        self.list_tree.delete(*self.list_tree.get_children())
        self.priced = []
        for b in self.list_outputs:
            b.configure(state="disabled")
        self._write_summary(LIST_HELP)
        self.list_info.set("Every price is per card, in AUD.")

    def price_card_list(self) -> None:
        text = self.list_text.get("1.0", "end")
        if not text.strip():
            self.list_info.set("Paste a list on the left first.")
            return
        self.list_button.configure(state="disabled")
        self.list_info.set("Pricing the list ...")
        threading.Thread(target=self._price_job, args=(text, self.any_printing.get()), daemon=True).start()

    def _price_job(self, text: str, any_printing: bool) -> None:
        from pricer import cardlist

        try:
            cards = cardlist.parse(text)
            con = self._read_con()
            try:
                lines = cardlist.price_list(con, cards, any_printing)
            finally:
                con.close()
            self.q.put(("list", (cards.format, lines)))
        except Exception as e:  # shown to the user by _drain_queue
            self.q.put(("list_error", f"{type(e).__name__}: {e}"))

    def _show_list(self, fmt: str, lines: list) -> None:
        from pricer import cardlist
        from pricer.search import CONDITION_LABEL

        self.priced = lines
        self.list_button.configure(state="normal")
        for b in self.list_outputs:
            b.configure(state="normal" if lines else "disabled")
        self._write_summary(cardlist.summary_text(fmt, lines))
        t = self.list_tree
        t.delete(*t.get_children())
        for n, x in enumerate(lines):
            k, a, b = x.shown, x.ask, x.bid
            ask = f"{a.price:,.2f}" + ("" if a.condition == "NM" else f"  {CONDITION_LABEL.get(a.condition, a.condition)}") if a else ""
            tags = ["odd"] if n % 2 else []
            tags += [] if x.skus else ["ask"]
            t.insert("", "end", tags=tags, values=(
                x.item.qty, x.name, k["set_code"].upper() if k else x.item.set.upper(),
                k["collector_number"] if k else x.item.number, k["finish"] if k else "",
                ask, a.store.upper() if a else "", (f"{b.price:,.2f}" + ("" if x.exact else "  ?")) if b else "",
                b.store.upper() if b else "", "" if x.bid_share is None else f"{x.bid_share:.0%}", x.notes()))
        self.list_info.set(f"{len(lines):,} lines  /  AUD per card  /  near mint unless marked  /  ? = the bid depends on which "
                           "printing you have  /  double-click a card to see every store" if lines else "No cards found in that text.")

    def _list_to_board(self, e) -> None:
        if self.list_tree.identify_region(e.x, e.y) != "cell":
            return
        x = next((x for x in self.priced if x.skus and x.name == self.list_tree.set(self.list_tree.identify_row(e.y), "card")), None)
        if x:
            self.search_var.set(x.name)
            self._set_game({"mtg": "MTG", "fab": "FaB"}[x.skus[0]["game"]])
            self.nb.select(0)

    def copy_card_list(self) -> None:
        from pricer.cardlist import to_text

        self.clipboard_clear()
        self.clipboard_append(to_text(self.priced, "\t"))
        self.list_info.set("Copied. Paste it into Excel or Google Sheets, or back into this screen later.")

    def open_sale_post(self) -> None:
        from pricer.salepost import sale_post

        SalePostWindow(self, sale_post(self.priced))

    def save_card_list(self) -> None:
        from pricer.cardlist import write_csv

        p = filedialog.asksaveasfilename(parent=self, title="Save the priced list", initialdir=str(self.ws / "reports"),
                                         initialfile=f"card_list_{time.strftime('%Y-%m-%d_%H%M')}.csv", defaultextension=".csv",
                                         filetypes=[("CSV files", "*.csv")])
        if not p:
            return
        try:
            write_csv(self.priced, p)
        except OSError as e:  # usually: the file is open in Excel
            messagebox.showerror(APP_TITLE, f"Could not save the file:\n\n{e}", parent=self)
            return
        self.list_info.set(f"Saved {p}")

    # ----------------------------------------------------------------- Reconcile (review)
    def _build_review_tab(self) -> None:
        f = ttk.Frame(self.nb, padding=(0, 14, 0, 0))
        self.nb.add(f, text="RECONCILE")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Listings the matcher was unsure about. Decisions persist across every future run.",
                  style="Muted.TLabel").pack(side="left")
        ttk.Button(top, text="Reload", style="Ghost.TButton", command=self.load_review).pack(side="right")

        cols = ("site", "title", "set", "variant", "num", "finish", "status", "conf", "suggestion", "reason")
        heads = ("STORE", "LISTING", "SET", "VARIANT", "#", "FINISH", "STATUS", "CONF", "SUGGESTED PRINTING", "REASON")
        widths = (90, 240, 60, 110, 50, 70, 80, 60, 260, 200)
        self.review_tree = self._tree(f, "review", cols, heads, widths, numeric=("conf", "num"))
        self.review_tree.bind("<Double-1>", lambda e: self.pick_sku()
                              if self.review_tree.identify_region(e.x, e.y) == "cell" else None, add="+")

        bar = ttk.Frame(f, padding=(0, 10, 0, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="\u2713  ACCEPT", style="Accent.TButton", command=self.accept_suggestion).pack(side="left")
        ttk.Button(bar, text="CHOOSE PRINTING", command=self.pick_sku).pack(side="left", padx=8)
        ttk.Button(bar, text="\u2715  NO MATCH", style="Down.TButton", command=self.mark_none).pack(side="left")
        self.review_info = tk.StringVar()
        ttk.Label(bar, textvariable=self.review_info, style="Muted.TLabel").pack(side="left", padx=14)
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
        for n, r in enumerate(rows[:5000]):
            sug = ""
            if r["sku_id"]:
                sug = f"{r['suggested_name']} - {(r['suggested_set'] or '').upper()} #{r['suggested_number']}"
                if r["suggested_tags"]:
                    sug += f" [{r['suggested_tags']}]"
            tags = ["odd"] if n % 2 else []
            tags.append("ask" if r["status"] == "unmatched" else "warn")
            iid = t.insert("", "end", tags=tags, values=(
                (r["site_id"] or "").upper(), r["raw_title"], r["raw_set_code"] or r["raw_set"] or "",
                r["raw_variant"] or "", r["raw_collector_number"] or "", r["raw_finish"] or "",
                (r["status"] or "").upper(), f"{r['confidence']:.2f}", sug, r["reason"] or ""))
            self.review_rows[iid] = r
        more = f" (showing first 5,000 of {len(rows):,})" if len(rows) > 5000 else ""
        self.review_info.set(f"{len(rows):,} in queue{more}  /  double-click a row to choose its printing")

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
        self.review_info.set(f"Saved {len(decisions)} decision(s)  /  {len(self.review_rows):,} left in queue")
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
    def _tree(self, parent, name, cols, heads, widths, numeric=()) -> ttk.Treeview:
        box = ttk.Frame(parent, style="Panel.TFrame", padding=1)
        box.pack(fill="both", expand=True, pady=(10, 0))
        t = ttk.Treeview(box, columns=cols, show="headings", selectmode="extended")
        for c, h, w in zip(cols, heads, widths):
            anchor = "e" if c in numeric else "w"
            t.heading(c, text=h, anchor=anchor, command=lambda c=c, t=t: _sort_tree(t, c))
            t.column(c, width=self.px(w), minwidth=ColumnSizer.MIN, anchor=anchor, stretch=False)
        th.style_tree(t)
        self.sizers[name] = ColumnSizer(t, name, self.settings, self.f,
                                        flex=("card", "title", "suggestion", "reason", "note"),
                                        unscaled=dict(zip(cols, widths)))
        ys = ttk.Scrollbar(box, orient="vertical", command=t.yview)
        xs = ttk.Scrollbar(box, orient="horizontal", command=t.xview)
        t.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        return t


def _wrapping(label: ttk.Label) -> ttk.Label:
    """A label that goes on to a second line instead of running out of the window."""
    label.bind("<Configure>", lambda e: label.configure(wraplength=max(e.width, 100)))
    return label


class ColumnSizer:
    """Column widths the user can drag, or double-click to fit, and that are remembered between launches.

    Tk's own stretch columns re-fill the table as soon as a drag ends, which puts a dragged column straight
    back. So no column uses stretch: the flex columns fill the window here until the first drag, and after
    that the widths belong to the user. Widths set in a large window can push the prices out of a smaller one,
    so there the columns give way, the flex columns first and none below its default width, and get their own
    width back when there is room again. The horizontal scrollbar covers whatever is still wider than the window.
    """

    MIN, MAX = 40, 2000

    def __init__(self, t: ttk.Treeview, name: str, settings: dict, fonts: dict, flex=(),
                 unscaled: dict[str, int] | None = None) -> None:
        self.t, self.name, self.settings, self.fonts = t, name, settings, fonts
        self.unscaled = unscaled or {}
        self.defaults = self.widths()
        self.flex = [c for c in t["columns"] if c in flex]
        self.custom: dict[str, int] = {}  # the user's own widths, once they have set any
        self._restore()
        self._before: dict[str, int] | None = None  # the widths when the mouse button went down on this table
        t.bind("<Configure>", lambda _e: self.fill(), add="+")
        t.bind("<ButtonPress-1>", self._press, add="+")
        t.bind("<ButtonRelease-1>", lambda _e: t.after_idle(self._dropped), add="+")
        t.bind("<Double-1>", self._double, add="+")

    def widths(self) -> dict[str, int]:
        return {c: int(self.t.column(c, "width")) for c in self.t["columns"]}

    def _set(self, widths: dict[str, int]) -> None:
        for c, w in widths.items():
            self.t.column(c, width=w)

    def _restore(self) -> None:
        saved = self.settings.get("columns")
        saved = saved.get(self.name) if isinstance(saved, dict) else None
        if not isinstance(saved, dict):
            return
        ok = {c: max(self.MIN, min(self.MAX, w)) for c, w in saved.items()
              if c in self.defaults and type(w) is int}  # ignores columns a later version renamed
        # Up to 0.5.1 the columns the user left alone were saved too, too narrow for a display above 100%.
        ok = {c: self.defaults[c] if w == self.unscaled.get(c) else w for c, w in ok.items()}
        self._set(ok)
        self.custom = {**self.widths(), **ok} if ok else {}

    def fill(self) -> None:
        """Share the window's width out between the flex columns."""
        room = self.t.winfo_width() - 4  # borders
        if not self.flex or room < 50:
            return
        if self.custom:
            self._set(self._squeezed(room))
            return
        base = sum(self.defaults[c] for c in self.flex)
        spare = room - sum(self.defaults.values())
        self._set({c: max(self.defaults[c] * 3 // 5, self.defaults[c] + spare * self.defaults[c] // base)
                   for c in self.flex})

    def _squeezed(self, room: int) -> dict[str, int]:
        """The user's widths, narrowed as far as the window needs: the flex columns first, then the others."""
        out = dict(self.custom)
        for cols in (self.flex, [c for c in out if c not in self.flex]):
            give = {c: max(0, out[c] - self.defaults[c]) for c in cols}
            over = min(max(0, sum(out.values()) - room), sum(give.values()))
            for c, g in give.items():
                if g:
                    out[c] -= min(g, math.ceil(over * g / sum(give.values())))
        return out

    def _press(self, _e) -> None:
        self._before = self.widths()

    def _dropped(self) -> None:
        # A release can come without a press here: the double-click on the title bar that maximises the window.
        before, self._before = self._before, None
        if before is not None and self.t.winfo_exists() and self.widths() != before:
            self._remember(before)

    def _double(self, e):
        if self.t.identify_region(e.x, e.y) != "separator":
            return None
        self.fit(self.t.column(self.t.identify_column(e.x), "id"))
        return "break"

    def fit(self, col: str) -> None:
        """Make a column just wide enough for its heading and its longest value."""
        before = self.widths()
        longest = max((self.t.set(i, col) for i in self.t.get_children("")), key=len, default="")
        need = max(self.fonts["mono"].measure(longest) + 16,
                   self.fonts["small"].measure(self.t.heading(col, "text")) + 24)
        self.t.column(col, width=max(self.MIN, min(self.MAX, need)))
        self._remember(before)

    def _remember(self, before: dict[str, int]) -> None:
        """Keep the widths that changed. The others may only be squeezed, so they stay as the user set them."""
        now = self.widths()
        self.custom = {**now, **{c: w for c, w in self.custom.items() if now[c] == before[c]}}
        if not isinstance(self.settings.get("columns"), dict):
            self.settings["columns"] = {}
        self.settings["columns"][self.name] = dict(self.custom)
        save_settings(self.settings)

    def reset(self) -> None:
        self.custom = {}
        self._set(self.defaults)
        self.fill()


def _sort_tree(t: ttk.Treeview, col: str) -> None:
    desc = getattr(t, "_sort_desc", {}).get(col, False)
    items = [(t.set(i, col), i) for i in t.get_children("")]

    def key(v):
        s = v[0].replace("AUD", "").replace("A$", "").replace("US$", "").replace(",", "").replace("%", "").strip().split(" ")[0]
        try:
            return (0, float(s), "")
        except ValueError:
            return (1, 0.0, v[0].lower())

    items.sort(key=key, reverse=desc)
    if any(key(v)[0] == 0 for v in items):  # blanks and "not buying" stay below the prices either way
        items.sort(key=lambda v: key(v)[0])
    for n, (_v, i) in enumerate(items):
        t.move(i, "", n)
        tags = [x for x in t.item(i, "tags") if x != "odd"]
        t.item(i, tags=tags + (["odd"] if n % 2 else []))
    t._sort_desc = {col: not desc}  # type: ignore[attr-defined]


class SalePostWindow(tk.Toplevel):
    """The card list as text for Facebook or a forum, to look over, change and copy."""

    def __init__(self, app: PricerApp, post) -> None:
        super().__init__(app)
        self.app = app
        self.title("Sale post")
        self.geometry(f"{app.px(760)}x{app.px(640)}")
        self.configure(bg=th.BG)
        self.transient(app)
        top = ttk.Frame(self, padding=(16, 14, 16, 0))
        top.pack(fill="x")
        ttk.Label(top, text="SALE POST", style="Section.TLabel").pack(anchor="w")
        hint = "Each price is the lowest store sale price. Change anything you like, then copy it."
        _wrapping(ttk.Label(top, text=hint, style="Muted.TLabel")).pack(fill="x", pady=(4, 0))
        if post.notes:
            _wrapping(ttk.Label(top, text="\n".join(post.notes), foreground=th.WARN)).pack(fill="x", pady=(6, 0))
        bar = ttk.Frame(self, padding=(16, 4, 16, 14))
        bar.pack(side="bottom", fill="x")                 # before the text, so it keeps its place in a small window
        self.copy_button = ttk.Button(bar, text="COPY POST", style="Accent.TButton", command=self.copy)
        self.copy_button.pack(side="left")
        ttk.Button(bar, text="Save as text", command=self.save).pack(side="left", padx=8)
        self.info = tk.StringVar()
        ttk.Label(bar, textvariable=self.info, style="Muted.TLabel").pack(side="left", padx=6)
        box = ttk.Frame(self, style="Panel.TFrame", padding=(10, 8))
        box.pack(fill="both", expand=True, padx=16, pady=8)
        self.t = tk.Text(box, height=3, width=20, wrap="word", undo=True, font=app.f["ui"], bg=th.PANEL, fg=th.TEXT,
                         insertbackground=th.ACCENT, relief="flat", borderwidth=0, highlightthickness=0,
                         selectbackground=th.ACCENT_DIM, padx=4, pady=2)
        sb = ttk.Scrollbar(box, command=self.t.yview)
        self.t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.t.pack(side="left", fill="both", expand=True)
        self.t.insert("1.0", post.text)
        self.t.edit_reset()                               # Ctrl+Z stops at the finished post, not at an empty box
        self.t.focus_set()
        th.dark_title_bar(self)

    def text(self) -> str:
        return self.t.get("1.0", "end").strip()

    def copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.text())
        self.info.set("Copied. Paste it into your post.")

    def save(self) -> None:
        p = filedialog.asksaveasfilename(parent=self, title="Save the sale post", initialdir=str(self.app.ws / "reports"),
                                         initialfile=f"sale_post_{time.strftime('%Y-%m-%d_%H%M')}.txt",
                                         defaultextension=".txt", filetypes=[("Text files", "*.txt")])
        if not p:
            return
        try:
            Path(p).write_text(self.text() + "\n", encoding="utf-8")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Could not save the file:\n\n{e}", parent=self)
            return
        self.info.set(f"Saved {Path(p).name}")


class SkuPicker(tk.Toplevel):
    """Search the catalogue and choose the printing a listing really is."""

    def __init__(self, app: PricerApp, title: str, game: str, on_pick) -> None:
        super().__init__(app)
        self.app, self.game, self.on_pick = app, game, on_pick
        self.title("Choose printing")
        self.geometry(f"{app.px(900)}x{app.px(500)}")
        self.configure(bg=th.BG)
        self.transient(app)
        top = ttk.Frame(self, padding=(16, 14, 16, 6))
        top.pack(fill="x")
        ttk.Label(top, text="LISTING", style="Section.TLabel").pack(anchor="w")
        ttk.Label(top, text=title, font=app.f["ui_b"]).pack(anchor="w", pady=(2, 8))
        row = ttk.Frame(top)
        row.pack(fill="x")
        self.q = tk.StringVar(value=_guess_name(title))
        e = ttk.Entry(row, textvariable=self.q, style="Command.TEntry", font=app.f["mono"])
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.search())
        ttk.Button(row, text="SEARCH", style="Accent.TButton", command=self.search).pack(side="left", padx=(8, 0))
        box = ttk.Frame(self, style="Panel.TFrame", padding=1)
        box.pack(fill="both", expand=True, padx=16, pady=8)
        cols = ("name", "set", "num", "finish", "tags", "sku")
        self.t = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse")
        for c, h, w in zip(cols, ("CARD", "SET", "#", "FINISH", "VARIANT", "SKU"), (220, 60, 60, 80, 190, 240)):
            self.t.heading(c, text=h, anchor="w")
            self.t.column(c, width=app.px(w))
        th.style_tree(self.t)
        self.t.pack(fill="both", expand=True)
        self.t.bind("<Double-1>", lambda _e: self.choose())
        bar = ttk.Frame(self, padding=(16, 4, 16, 14))
        bar.pack(fill="x")
        ttk.Button(bar, text="USE THIS PRINTING", style="Accent.TButton", command=self.choose).pack(side="right")
        ttk.Button(bar, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(side="right", padx=8)
        th.dark_title_bar(self)
        self.grab_set()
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
        for n, r in enumerate(rows):
            self.t.insert("", "end", tags=["odd"] if n % 2 else [],
                          values=(r["name"], (r["set_code"] or "").upper(), r["collector_number"] or "",
                                  r["finish"], r["variant_tags"] or "", r["sku_id"]))

    def choose(self) -> None:
        sel = self.t.selection()
        if not sel:
            return
        sku = self.t.set(sel[0], "sku")
        self.destroy()
        self.on_pick(sku)


_TAG_WORDS = {"extendedart": "extended art", "fullart": "full art", "surgefoil": "surge foil",
              "galaxyfoil": "galaxy foil", "retro": "retro frame", "textured": "textured foil"}


def _pretty_tags(tags: str | None) -> str:
    """'extendedart,showcase' -> 'extended art, showcase'."""
    if not tags:
        return ""
    parts = [p.strip() for p in tags.replace(";", ",").replace("|", ",").replace(" ", ",").split(",") if p.strip()]
    return ", ".join(_TAG_WORDS.get(p, p.replace("_", " ")) for p in parts)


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


def _store_args(db_path, slow_minutes: float) -> argparse.Namespace:
    return argparse.Namespace(db=str(db_path), store=None, game=None, max_pages=100, no_catalogue=False,
                              slow_minutes=slow_minutes)


def update_stores_unattended() -> int:
    """The weekly task: no window, everything it says goes to reports/store_update.log."""
    from pricer import cli

    with open(workspace() / "reports" / "store_update.log", "w", encoding="utf-8", buffering=1) as log, \
            contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        print(f"Store update started {dt.datetime.now():%Y-%m-%d %H:%M}")
        try:
            code = cli.cmd_update_stores(_store_args(db.default_db_path(), cli.SLOW_MINUTES_UNATTENDED))
        except Exception:
            traceback.print_exc()
            code = 1
        print(f"Finished {dt.datetime.now():%Y-%m-%d %H:%M}")
    return code


def main() -> int:
    if schedule.FLAG in sys.argv[1:]:
        return update_stores_unattended()
    if sys.platform == "win32":
        with contextlib.suppress(Exception):  # crisp text on high-DPI screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = PricerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
