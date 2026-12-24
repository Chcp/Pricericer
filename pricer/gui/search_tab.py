"""The price board: search a card, see every store's sale price and buylist bids."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from pricer.fx import latest_rate
from pricer.gui import theme as th
from pricer.gui.common import APP_TITLE
from pricer.gui.widgets import make_tree, wrapping
from pricer.search import (aud_rates, best_bid_sites, condition_label, in_aud, lowest_ask_sites, ordered_sites, search,
                           site_label)

SIDES = (("sell", "Sell"), ("buy_cash", "Buy cash"), ("buy_credit", "Buy credit"))
GAMES = {"MTG": "mtg", "FaB": "fab"}

_TAG_WORDS = {"extendedart": "extended art", "fullart": "full art", "surgefoil": "surge foil",
              "galaxyfoil": "galaxy foil", "retro": "retro frame", "textured": "textured foil"}


def pretty_tags(tags: str | None) -> str:
    """'extendedart,showcase' -> 'extended art, showcase'."""
    if not tags:
        return ""
    parts = [p.strip() for p in tags.replace(";", ",").replace("|", ",").replace(" ", ",").split(",") if p.strip()]
    return ", ".join(_TAG_WORDS.get(p, p.replace("_", " ")) for p in parts)


class SearchTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, 14, 0, 0))
        self.app = app
        notebook.add(self, text="PRICE BOARD")
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="\u2315", font=app.f["icon"], foreground=th.ACCENT).pack(side="left", padx=(2, 8))
        self.query = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.query, style="Command.TEntry", font=app.f["mono"])
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.run())
        self.after(200, e.focus_set)
        self.game = tk.StringVar(value="All")
        seg = ttk.Frame(top)
        seg.pack(side="left", padx=(10, 0))
        self.game_buttons = {}
        for g in ("All", "MTG", "FaB"):
            b = ttk.Button(seg, text=g.upper(), width=5, command=lambda g=g: self.set_game(g))
            b.pack(side="left", padx=(0, 2))
            self.game_buttons[g] = b
        self.set_game("All", search=False)
        ttk.Button(top, text="SEARCH", style="Accent.TButton", command=self.run).pack(side="left", padx=(10, 0))

        self.info = tk.StringVar(value="Type a card name or Multiverse ID and press Enter. "
                                       "Cyan = lowest near mint price, green = best cash bid still open.")
        wrapping(ttk.Label(self, textvariable=self.info, style="Muted.TLabel")).pack(fill="x", pady=(10, 0))

        cols = ("card", "set", "num", "finish", "tags", "mv", "site", "sell", "buy_cash", "buy_credit")
        heads = ("CARD", "SET", "#", "FINISH", "VARIANT", "MULTIVERSE", "STORE", "ASK  (SELL)", "BID  (CASH)",
                 "BID  (CREDIT)")
        widths = (230, 55, 60, 80, 140, 105, 185, 190, 120, 120)
        self.tree = make_tree(app, self, "search", cols, heads, widths, numeric=("sell", "buy_cash", "buy_credit", "num"))

    def set_game(self, g: str, search: bool = True) -> None:
        self.game.set(g)
        for name, b in self.game_buttons.items():
            b.configure(style="Accent.TButton" if name == g else "TButton")
        if search and self.query.get().strip():
            self.run()

    def run(self) -> None:
        q = self.query.get().strip()
        if not q:
            return
        try:
            con = self.app.read_con()
            results = search(con, q, game=GAMES.get(self.game.get()), limit=200)
            rates, usd = aud_rates(con), latest_rate(con)
            con.close()
        except (sqlite3.Error, ValueError, TypeError) as e:
            messagebox.showerror(APP_TITLE, f"Search failed: {e}", parent=self.app)
            return
        self._show(results, rates)
        us = ""
        if any(d["anchors"] for d in results):
            us = f"  /  US market at US$1 = A${usd[0]:.4f} ({usd[1]})" if usd else "  /  no exchange rate yet: run an update"
        self.info.set(f"{len(results)} printing(s)  /  AUD  /  near mint unless marked  /  x = stock on sell side, "
                      f"quantity wanted on bid side{us}" if results else "No matches (has an update been run?)")

    def _show(self, results: list[dict], rates: dict) -> None:
        t = self.tree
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
                         values=(d["name"], d["set"], d["number"], d["finish"], pretty_tags(d["tags"]), d["multiverse"],
                                 site_label(d, site).upper(), *cells))
                first = False
            n += 1
