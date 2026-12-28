"""The window: menu, header, the five screens, the status bar, and what background jobs report back."""

from __future__ import annotations

import contextlib
import queue
import sqlite3
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import messagebox, ttk

from pricer import __version__ as VERSION, db, schedule
from pricer.gui import jobs, theme as th
from pricer.gui.common import APP_TITLE, load_settings, open_path, save_settings, workspace
from pricer.gui.list_tab import ListTab
from pricer.gui.queries import db_counts, freshness
from pricer.gui.review_tab import ReviewTab
from pricer.gui.scan_tab import ScanTab
from pricer.gui.search_tab import SearchTab
from pricer.gui.update_tab import UpdateTab
from pricer.gui.widgets import ColumnSizer

JOB_NAMES = {"stores": "Store price update", "refresh": "Full refresh", "import": "Import and match",
             "rematch": "Re-match and report"}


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
        self.title(APP_TITLE)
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
                                                                                          pady=(self.px(10), 0))
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=self.px(14), pady=(self.px(10), 0))
        self.search_tab = SearchTab(self, self.nb)
        self.list_tab = ListTab(self, self.nb)
        self.scan_tab = ScanTab(self, self.nb)
        self.update_tab = UpdateTab(self, self.nb)
        self.review_tab = ReviewTab(self, self.nb)
        self._bind_shortcuts()

        self.status.set(f"Database  {self.db_path}     Folder  {self.ws}     Pricer {VERSION}")
        self.refresh_status()
        self._place_window()
        th.dark_title_bar(self)
        if self.settings.get("show_scale_bar"):
            self.toggle_scale_bar(True)
        self.after(100, self._drain_queue)

    def px(self, n: int) -> int:
        """A size given for a display at 100%, in this display's pixels."""
        return round(n * self.dpi)

    def _place_window(self) -> None:
        self.update_idletasks()  # the header's own width is known only now
        w, h, x, y = opening_place(self.winfo_screenwidth(), self.winfo_screenheight(), self.dpi,
                                   self.header.winfo_reqwidth())
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(w, self.px(1000)), min(h, self.px(620)))

    def read_con(self) -> sqlite3.Connection:
        """Connection for GUI reads and review saves: no schema writes, so it never blocks on a running job."""
        return db.connect(self.db_path, init=False)

    def report_callback_exception(self, exc, val, tb) -> None:  # noqa: D401 - Tk hook
        """Show unexpected errors instead of failing silently in the windowed app."""
        messagebox.showerror(APP_TITLE, f"Something went wrong:\n\n{exc.__name__}: {val}", parent=self)

    # ----------------------------------------------------------------- main menu and scaling bar
    def _build_menu(self) -> None:
        strip = ttk.Frame(self, style="Menu.TFrame", padding=(self.px(6), self.px(2)))
        strip.pack(fill="x")
        menu_opts = th.menu_options(self.f)

        file_btn = ttk.Menubutton(strip, text="File", style="Menu.TMenubutton")
        fm = tk.Menu(file_btn, **menu_opts)
        fm.add_command(label="Open inputs folder", command=lambda: open_path(self.ws / "inputs"))
        fm.add_command(label="Open reports folder", command=lambda: open_path(self.ws / "reports"))
        fm.add_command(label="Open latest report", command=lambda: self.update_tab.open_report())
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
        bar = ttk.Frame(self, style="Bar.TFrame", padding=(self.px(18), self.px(6)))
        ttk.Label(bar, text="Interface scale", style="PanelSection.TLabel").pack(side="left", padx=(0, self.px(12)))
        ttk.Button(bar, text="\u2212", width=3, command=lambda: self.set_ui_scale(self.scale - 0.1)).pack(side="left")
        self.scale_var = tk.DoubleVar(value=self.scale * 100)
        sl = ttk.Scale(bar, from_=th.MIN_SCALE * 100, to=th.MAX_SCALE * 100, variable=self.scale_var,
                       orient="horizontal", length=self.px(260))
        sl.pack(side="left", padx=self.px(8))
        sl.bind("<ButtonRelease-1>", lambda _e: self.set_ui_scale(self.scale_var.get() / 100))
        ttk.Button(bar, text="+", width=3, command=lambda: self.set_ui_scale(self.scale + 0.1)).pack(side="left")
        self.scale_text = tk.StringVar()
        ttk.Label(bar, textvariable=self.scale_text, style="Value.TLabel", width=6).pack(side="left",
                                                                                         padx=(self.px(12), 0))
        ttk.Button(bar, text="Reset", style="Ghost.TButton", command=lambda: self.set_ui_scale(1.0)).pack(side="left")
        ttk.Button(bar, text="\u2715", style="Ghost.TButton", width=3,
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

    def _bind_shortcuts(self) -> None:
        """Keys for the main window; a dialog's own keys are left alone."""
        for key in ("<Control-f>", "<Control-F>"):
            self.bind(key, lambda _e: self.search_tab.focus_entry())
        for n in range(5):
            self.bind(f"<Control-Key-{n + 1}>", lambda _e, n=n: self.nb.select(n))

    # ----------------------------------------------------------------- header: name, state, how fresh the prices are
    def _build_header(self) -> None:
        bar = self.header = ttk.Frame(self, style="Bar.TFrame", padding=(self.px(18), self.px(10)))
        bar.pack(fill="x")
        # Packed first, so a narrow window cuts off the subtitle and not the state.
        right = ttk.Frame(bar, style="Bar.TFrame")
        right.pack(side="right", anchor="n")
        self.state_var = tk.StringVar(value="\u25cf Ready")
        self.state_lab = ttk.Label(right, textvariable=self.state_var, style="Live.TLabel")
        self.state_lab.pack(anchor="e")
        self.fresh_var = tk.StringVar()
        ttk.Label(right, textvariable=self.fresh_var, style="Sub.TLabel").pack(anchor="e", pady=(self.px(4), 0))
        brand = ttk.Frame(bar, style="Bar.TFrame")
        brand.pack(side="left", padx=(0, self.px(28)))
        ttk.Label(brand, text="PRICER", style="Wordmark.TLabel").pack(anchor="w")
        ttk.Label(brand, text="Australian MTG and FaB card prices", style="Sub.TLabel").pack(anchor="w")

        # Thin activity line under the header: an empty hairline when idle, a moving accent while updating.
        self.progress = ttk.Progressbar(self, mode="determinate", value=0, style="Horizontal.TProgressbar")
        self.progress.pack(fill="x")

    def refresh_status(self) -> None:
        try:
            con = self.read_con()
            counts, line = db_counts(con), freshness(con)
            con.close()
        except Exception:  # database busy: keep the last figures
            return
        self.fresh_var.set(line)
        self.update_tab.show_counts(counts)
        review = counts["review"]
        self.nb.tab(self.review_tab, text=f"Review ({review:,})" if review else "Review")

    # ----------------------------------------------------------------- jobs (worker thread)
    def run_job(self, kind: str) -> None:
        if self.busy:
            return
        files = self.update_tab.files() if kind != "stores" else {}
        missing = [p for p in files.values() if p and not Path(p).is_file()]
        if missing:
            messagebox.showerror(APP_TITLE, "File not found:\n" + "\n".join(missing), parent=self)
            return
        if (kind in ("refresh", "import") and not any(files.values())
                and not messagebox.askyesno(APP_TITLE, "No store CSVs chosen. Continue anyway?", parent=self)):
            return
        download = set()
        if kind == "import":
            empty = self._empty_catalogues()
            if empty:
                names = " and ".join({"mtg": "MTG", "fab": "FaB"}[g] for g in empty)
                if not messagebox.askyesno(APP_TITLE, f"The {names} card catalogue is missing.\n\n"
                                                      "Download it now as part of this run?", parent=self):
                    return
                download = set(empty)
        self._set_busy(True)
        self.update_tab.log(f"{JOB_NAMES[kind]} started\n", "head")
        threading.Thread(target=self._job, args=(kind, files, download), daemon=True).start()

    def _empty_catalogues(self) -> list[str]:
        try:
            con = self.read_con()
            have = {r[0] for r in con.execute("SELECT DISTINCT game FROM printing")}
            con.close()
        except sqlite3.Error:
            return []
        return [g for g in ("mtg", "fab") if g not in have]

    def _job(self, kind: str, files: dict, download: set | None = None) -> None:
        writer = jobs.QueueWriter(self.q)
        try:
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                jobs.update(kind, self.db_path, self.ws / "reports", files, download or set())
            self.q.put(("done", kind))
        except Exception as e:  # report to the user, keep the app alive
            self.q.put(("log", traceback.format_exc()))
            self.q.put(("error", f"{type(e).__name__}: {e}"))

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.update_tab.log(payload)
                elif kind == "done":
                    self._set_busy(False)
                    self.update_tab.log(f"{JOB_NAMES[payload]} complete\n", "head")
                    self.refresh_status()
                    self.update_tab.stores_info.set(self.update_tab.last_store_update())
                    self.review_tab.load()
                elif kind == "list":
                    self.list_tab.show(*payload)
                elif kind == "list_error":
                    self.list_tab.failed(payload)
                elif kind == "scan":
                    self.scan_tab.received(*payload)
                elif kind == "error":
                    self._set_busy(False)
                    self.update_tab.log(f"FAILED  {payload}\n", "err")
                    self.refresh_status()
                    messagebox.showerror(APP_TITLE, f"The update stopped with an error:\n\n{payload}", parent=self)
        except queue.Empty:
            pass
        finally:
            self.after(100, self._drain_queue)  # even when a message could not be handled

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.update_tab.set_busy(busy)
        if busy:
            self.progress.configure(mode="indeterminate")
            self.progress.start(10)
            self.state_var.set("\u25cf Updating\u2026")
            self.state_lab.configure(style="Busy.TLabel")
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self.state_var.set("\u25cf Ready")
            self.state_lab.configure(style="Live.TLabel")


def main() -> int:
    if schedule.FLAG in sys.argv[1:]:
        return jobs.update_stores_unattended()
    if sys.platform == "win32":
        with contextlib.suppress(Exception):  # crisp text on high-DPI screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = PricerApp()
    app.mainloop()
    return 0
