"""Updating the prices: the store update, the buylist CSVs, and the log of what each run did."""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from pricer import schedule
from pricer.gui import theme as th
from pricer.gui.common import APP_TITLE, SOURCES, latest, open_path
from pricer.gui.queries import last_store_update
from pricer.gui.widgets import panel, text_box, wrapping
from pricer.scrape.slow import SLOW_STORES
from pricer.stores import STORES


class UpdateTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, app.px(14), 0, 0))
        self.app = app
        notebook.add(self, text="Update prices")
        stores_button = self._build_store_prices()
        import_button = self._build_files()
        self.run_buttons = [stores_button, import_button, *self._build_database()]
        self._build_log()

    def _build_store_prices(self) -> ttk.Button:
        app, px = self.app, self.app.px
        shops = panel(self, "Store prices", fill="x")
        count = len(STORES) + len(SLOW_STORES)
        ttk.Label(shops, style="Panel.TLabel",
                  text=f"Sale prices from {count} Australian stores, and US market prices for FaB.").pack(anchor="w")
        row = ttk.Frame(shops, style="Bar.TFrame")
        row.pack(fill="x", pady=(px(8), 0))
        button = ttk.Button(row, text="Update store prices", style="Accent.TButton", command=lambda: app.run_job("stores"))
        button.pack(side="left")
        self.weekly_var = tk.BooleanVar(value=schedule.is_on())
        weekly = ttk.Checkbutton(row, text=f"Update every week by itself ({schedule.WHEN})", variable=self.weekly_var,
                                 command=self.toggle_weekly, style="Panel.TCheckbutton")
        weekly.pack(side="left", padx=(px(16), 0))
        if not schedule.supported():
            weekly.configure(state="disabled")
        self.stores_info = tk.StringVar(value=self.last_store_update())
        ttk.Label(row, textvariable=self.stores_info, style="PanelMuted.TLabel").pack(side="right")
        return button

    def _build_files(self) -> ttk.Button:
        app, px = self.app, self.app.px
        files = panel(self, "Buylists and price sheets", fill="x", pady=(px(12), 0))
        self.file_vars: dict[str, tk.StringVar] = {}
        for row, (key, label, default) in enumerate(SOURCES):
            ttk.Label(files, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, px(14)),
                                                                    pady=px(3))
            path = app.ws / "inputs" / default
            v = tk.StringVar(value=str(path) if path.exists() else "")
            self.file_vars[key] = v
            ttk.Entry(files, textvariable=v, font=app.f["mono_s"]).grid(row=row, column=1, sticky="ew", pady=px(3))
            ttk.Button(files, text="Browse\u2026", command=lambda v=v: self.browse(v)).grid(row=row, column=2,
                                                                                           padx=(px(8), px(4)))
            ttk.Button(files, text="Clear", style="PanelGhost.TButton", command=lambda v=v: v.set("")).grid(row=row,
                                                                                                          column=3)
        files.columnconfigure(1, weight=1)
        below = ttk.Frame(files, style="Bar.TFrame")
        below.grid(row=len(SOURCES), column=0, columnspan=4, sticky="ew", pady=(px(8), 0))
        button = ttk.Button(below, text="Import and match", command=lambda: app.run_job("import"))
        button.pack(side="right", padx=(px(12), 0))
        wrapping(ttk.Label(below, style="PanelMuted.TLabel",
                           text=f"Files with these names in {app.ws / 'inputs'} load by themselves, with any _part2, "
                                "_part3 files beside them. An empty box is skipped.")).pack(side="left", fill="x",
                                                                                          expand=True)
        return button

    def _build_database(self) -> list[ttk.Button]:
        app, px = self.app, self.app.px
        data = panel(self, "Database", fill="x", pady=(px(12), 0))
        buttons = [
            ttk.Button(data, text="Re-match and report", command=lambda: app.run_job("rematch")),
            ttk.Button(data, text="Full refresh", command=lambda: app.run_job("refresh")),
        ]
        for b in buttons:
            b.pack(side="right", padx=(px(8), 0))
        self.counts: dict[str, tuple[tk.StringVar, ttk.Label]] = {}
        for key, label in (("printings", "Card printings"), ("listings", "Store listings"), ("rate", "Matched"),
                           ("review", "To review")):
            tile = ttk.Frame(data, style="Bar.TFrame")
            tile.pack(side="left", padx=(0, px(32)))
            v = tk.StringVar(value="--")
            figure = ttk.Label(tile, textvariable=v, style="Metric.TLabel")
            figure.pack(anchor="w")
            ttk.Label(tile, text=label, style="PanelMuted.TLabel").pack(anchor="w")
            self.counts[key] = (v, figure)
        return buttons

    def _build_log(self) -> None:
        app = self.app
        logp = panel(self, "Log", fill="both", expand=True, pady=(app.px(12), 0),
                     tools=(("Latest report", self.open_report),
                            ("Reports folder", lambda: open_path(app.ws / "reports")),
                            ("Inputs folder", lambda: open_path(app.ws / "inputs"))))
        self.log_box = text_box(logp, app.f["mono_s"], height=4, wrap="word", state="disabled",
                                insertbackground=th.ACCENT)
        self.log_box.tag_configure("ts", foreground=th.DIM)
        self.log_box.tag_configure("head", foreground=th.ACCENT)
        self.log_box.tag_configure("err", foreground=th.DOWN)
        sb = ttk.Scrollbar(logp, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_box.pack(fill="both", expand=True)
        self.log(f"Database  {app.db_path}\nFolder    {app.ws}\n")

    def show_counts(self, c: dict) -> None:
        rate = c["matched"] / c["listings"] * 100 if c["listings"] else 0.0
        self.counts["printings"][0].set(f"{c['printings']:,}")
        self.counts["listings"][0].set(f"{c['listings']:,}")
        self.counts["rate"][0].set(f"{rate:.1f}%" if c["listings"] else "--")
        self.counts["rate"][1].configure(style="Good.Metric.TLabel" if rate >= 95 else "Metric.TLabel")
        self.counts["review"][0].set(f"{c['review']:,}")
        self.counts["review"][1].configure(style="Warn.Metric.TLabel" if c["review"] else "Metric.TLabel")

    def files(self) -> dict[str, str]:
        """The CSV chosen for each source, or ''."""
        return {k: v.get().strip() for k, v in self.file_vars.items()}

    def set_busy(self, busy: bool) -> None:
        for b in self.run_buttons:
            b.configure(state="disabled" if busy else "normal")

    def last_store_update(self) -> str:
        con = self.app.read_con()
        text = last_store_update(con)
        con.close()
        return text

    def toggle_weekly(self) -> None:
        """Turn the weekly Windows task on or off, and show what Windows really has afterwards."""
        try:
            (schedule.turn_on if self.weekly_var.get() else schedule.turn_off)()
            self.log(f"Weekly update {'on: ' + schedule.WHEN if self.weekly_var.get() else 'off'}\n", "head")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Windows did not accept the weekly update:\n\n{e}", parent=self.app)
        self.weekly_var.set(schedule.is_on())

    def browse(self, var: tk.StringVar) -> None:
        start = Path(var.get()).parent if var.get() else self.app.ws / "inputs"
        p = filedialog.askopenfilename(parent=self.app, initialdir=str(start), title="Choose a CSV export",
                                       filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if p:
            var.set(p)

    def open_report(self) -> None:
        p = latest(self.app.ws / "reports", "match_report_*.md")
        if p:
            open_path(p)
        else:
            messagebox.showinfo(APP_TITLE, "No report yet. Run an update first.", parent=self.app)

    def log(self, text: str, tag: str | None = None) -> None:
        box = self.log_box
        box.configure(state="normal")
        if tag:
            box.insert("end", time.strftime("%H:%M:%S  "), "ts")
        box.insert("end", text, tag or ())
        box.see("end")
        box.configure(state="disabled")
