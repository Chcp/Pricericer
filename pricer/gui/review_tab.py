"""Listings the matcher was unsure about, and the window for choosing the printing one really is."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from pricer.gui import theme as th
from pricer.gui.common import APP_TITLE
from pricer.gui.queries import sku_lookup
from pricer.gui.widgets import make_tree, place_over
from pricer.match.engine import apply_review
from pricer.report import review_rows

MOST_ROWS = 5000


def guess_name(title: str) -> str:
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


class ReviewTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, 14, 0, 0))
        self.app = app
        notebook.add(self, text="RECONCILE")
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Listings the matcher was unsure about. Decisions persist across every future run.",
                  style="Muted.TLabel").pack(side="left")
        ttk.Button(top, text="Reload", style="Ghost.TButton", command=self.load).pack(side="right")

        cols = ("site", "title", "set", "variant", "num", "finish", "status", "conf", "suggestion", "reason")
        heads = ("STORE", "LISTING", "SET", "VARIANT", "#", "FINISH", "STATUS", "CONF", "SUGGESTED PRINTING", "REASON")
        widths = (90, 240, 60, 110, 50, 70, 80, 60, 260, 200)
        self.tree = make_tree(app, self, "review", cols, heads, widths, numeric=("conf", "num"))
        self.tree.bind("<Double-1>",
                       lambda e: self.pick() if self.tree.identify_region(e.x, e.y) == "cell" else None, add="+")

        bar = ttk.Frame(self, padding=(0, 10, 0, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="\u2713  ACCEPT", style="Accent.TButton", command=self.accept).pack(side="left")
        ttk.Button(bar, text="CHOOSE PRINTING", command=self.pick).pack(side="left", padx=8)
        ttk.Button(bar, text="\u2715  NO MATCH", style="Down.TButton", command=self.mark_none).pack(side="left")
        self.info = tk.StringVar()
        ttk.Label(bar, textvariable=self.info, style="Muted.TLabel").pack(side="left", padx=14)
        self.rows: dict[str, sqlite3.Row] = {}
        self.load()

    def load(self) -> None:
        try:
            con = self.app.read_con()
            rows = review_rows(con)
            con.close()
        except sqlite3.Error as e:
            self.info.set(f"Could not load: {e}")
            return
        t = self.tree
        t.delete(*t.get_children())
        self.rows = {}
        for n, r in enumerate(rows[:MOST_ROWS]):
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
            self.rows[iid] = r
        more = f" (showing first {MOST_ROWS:,} of {len(rows):,})" if len(rows) > MOST_ROWS else ""
        self.info.set(f"{len(rows):,} in queue{more}  /  double-click a row to choose its printing")

    def _selected(self) -> list[tuple[str, sqlite3.Row]]:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select one or more rows first (Ctrl/Shift-click for several).", parent=self.app)
        return [(iid, self.rows[iid]) for iid in sel]

    def _busy(self) -> bool:
        if self.app.busy:
            messagebox.showinfo(APP_TITLE, "Wait for the running update to finish.", parent=self.app)
        return self.app.busy

    def _apply(self, decisions: list[tuple[str, int, str | None]], note: str) -> None:
        if self._busy():
            return
        try:
            con = self.app.read_con()
            for _iid, listing_id, sku in decisions:
                apply_review(con, listing_id, sku, note)
            con.commit()
            con.close()
        except (sqlite3.Error, ValueError) as e:
            messagebox.showerror(APP_TITLE, f"Could not save: {e}", parent=self.app)
            return
        for iid, _l, _s in decisions:
            if self.tree.exists(iid):
                self.tree.delete(iid)
            self.rows.pop(iid, None)
        self.info.set(f"Saved {len(decisions)} decision(s)  /  {len(self.rows):,} left in queue")
        self.app.refresh_status()

    def accept(self) -> None:
        sel = self._selected()
        decisions = [(iid, r["listing_id"], r["sku_id"]) for iid, r in sel if r["sku_id"]]
        if sel and not decisions:
            messagebox.showinfo(APP_TITLE, "The selected rows have no suggestion. Use Choose printing.", parent=self.app)
        if decisions:
            self._apply(decisions, "desktop app: accepted")

    def mark_none(self) -> None:
        sel = self._selected()
        if sel:
            self._apply([(iid, r["listing_id"], None) for iid, r in sel], "desktop app: no match")

    def pick(self) -> None:
        if self._busy():
            return
        sel = self._selected()
        if not sel:
            return
        first = sel[0][1]
        chosen = [(iid, r["listing_id"]) for iid, r in sel]  # captured now; the list may be reloaded meanwhile
        SkuPicker(self.app, first["raw_title"], first["game"],
                  lambda sku: self._apply([(iid, lid, sku) for iid, lid in chosen], "desktop app: chosen"))


class SkuPicker(tk.Toplevel):
    """Search the catalogue and choose the printing a listing really is."""

    def __init__(self, app, title: str, game: str, on_pick) -> None:
        super().__init__(app)
        self.app, self.game, self.on_pick = app, game, on_pick
        self.title("Choose printing")
        place_over(self, app, app.px(900), app.px(500))
        self.configure(bg=th.BG)
        self.transient(app)
        top = ttk.Frame(self, padding=(16, 14, 16, 6))
        top.pack(fill="x")
        ttk.Label(top, text="LISTING", style="Section.TLabel").pack(anchor="w")
        ttk.Label(top, text=title, font=app.f["ui_b"]).pack(anchor="w", pady=(2, 8))
        row = ttk.Frame(top)
        row.pack(fill="x")
        self.q = tk.StringVar(value=guess_name(title))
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
            con = self.app.read_con()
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
