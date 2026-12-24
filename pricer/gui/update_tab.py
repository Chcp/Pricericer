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
from pricer.gui.widgets import panel, text_box
from pricer.scrape.slow import SLOW_STORES
from pricer.stores import STORES


class UpdateTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, 14, 0, 0))
        self.app = app
        notebook.add(self, text="DATA FEED")

        files = panel(self, "Store feeds  /  CSV exports", fill="x")
        self.file_vars: dict[str, tk.StringVar] = {}
        for row, (key, label, default) in enumerate(SOURCES):
            ttk.Label(files, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 14), pady=4)
            path = app.ws / "inputs" / default
            v = tk.StringVar(value=str(path) if path.exists() else "")
            self.file_vars[key] = v
            ttk.Entry(files, textvariable=v, font=app.f["mono_s"]).grid(row=row, column=1, sticky="ew", pady=4)
            ttk.Button(files, text="Browse", command=lambda v=v: self.browse(v)).grid(row=row, column=2, padx=(8, 4))
            ttk.Button(files, text="Clear", style="Ghost.TButton", command=lambda v=v: v.set("")).grid(row=row, column=3)
        files.columnconfigure(1, weight=1)
        ttk.Label(files, style="PanelMuted.TLabel",
                  text=f"Files with these names in {app.ws / 'inputs'} load automatically, "
                       "with any _part2, _part3 ... files beside them. Blank feeds are skipped.") \
            .grid(row=len(SOURCES), column=0, columnspan=4, sticky="w", pady=(8, 0))

        count = len(STORES) + len(SLOW_STORES)
        shops = panel(self, f"Store sale prices  /  {count} Australian stores + US market prices for FaB",
                      fill="x", pady=(12, 0))
        stores_btn = ttk.Button(shops, text="\u21bb  UPDATE STORE PRICES", style="Accent.TButton",
                                command=lambda: app.run_job("stores"))
        stores_btn.pack(side="left")
        self.weekly_var = tk.BooleanVar(value=schedule.is_on())
        weekly = ttk.Checkbutton(shops, text=f"Update every week by itself ({schedule.WHEN})", variable=self.weekly_var,
                                 command=self.toggle_weekly, style="Panel.TCheckbutton")
        weekly.pack(side="left", padx=(16, 0))
        if not schedule.supported():
            weekly.configure(state="disabled")
        self.stores_info = tk.StringVar(value=self.last_store_update())
        ttk.Label(shops, textvariable=self.stores_info, style="PanelMuted.TLabel").pack(side="right")

        acts = ttk.Frame(self, padding=(0, 12))
        acts.pack(fill="x")
        self.run_buttons = [
            ttk.Button(acts, text="\u21bb  FULL REFRESH", style="Accent.TButton", command=lambda: app.run_job("refresh")),
            ttk.Button(acts, text="IMPORT + MATCH", command=lambda: app.run_job("import")),
            ttk.Button(acts, text="RE-MATCH + REPORT", command=lambda: app.run_job("rematch")),
        ]
        for b in self.run_buttons:
            b.pack(side="left", padx=(0, 8))
        self.run_buttons.append(stores_btn)
        ttk.Button(acts, text="Latest report", style="Ghost.TButton", command=self.open_report).pack(side="right")
        ttk.Button(acts, text="Reports", style="Ghost.TButton",
                   command=lambda: open_path(app.ws / "reports")).pack(side="right")
        ttk.Button(acts, text="Inputs", style="Ghost.TButton",
                   command=lambda: open_path(app.ws / "inputs")).pack(side="right")

        logp = panel(self, "Event log", fill="both", expand=True)
        self.log_box = text_box(logp, app.f["mono_s"], height=12, wrap="word", state="disabled",
                                insertbackground=th.ACCENT)
        self.log_box.tag_configure("ts", foreground=th.DIM)
        self.log_box.tag_configure("head", foreground=th.ACCENT)
        self.log_box.tag_configure("err", foreground=th.DOWN)
        sb = ttk.Scrollbar(logp, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_box.pack(fill="both", expand=True)
        self.log(f"Database   {app.db_path}\nWorkspace  {app.ws}\n")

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
