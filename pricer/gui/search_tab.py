"""Search: each printing of a card with its cheapest sale price and best bid, and every store's prices under it."""

from __future__ import annotations

import datetime as dt
import sqlite3
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from pricer.fx import latest_rate
from pricer.gui import theme as th
from pricer.gui.common import APP_TITLE
from pricer.gui.widgets import make_tree, unsorted, wrapping
from pricer.labels import FINISHES, variant_label
from pricer.search import (
    aud_rates,
    best_bid_sites,
    condition_label,
    headline,
    is_live_bid,
    lowest_ask_sites,
    native_price,
    ordered_sites,
    search,
    site_label,
)

GAMES = {"MTG": "mtg", "FaB": "fab"}
MOST = 200                   # printings shown for one search
OPEN_UP_TO = 10              # with more printings than this, each starts as one line

COLUMNS = (  # id, heading, width at 100%, numbers
    ("set", "Set", 50, False), ("num", "#", 70, True), ("finish", "Finish", 130, False), ("variant", "Variant", 150, False),
    ("sell", "Sell", 85, True), ("sell_at", "Store / stock", 160, False), ("buy_cash", "Buy cash", 85, True),
    ("buy_credit", "Buy credit", 90, True), ("bid_at", "Best bid at", 100, False), ("share", "Bid / sale", 75, True),
)
COPY_HEADINGS = ("Card", "Set", "#", "Finish", "Variant", "Multiverse", "Store", "Sell", "Stock", "Buy cash",
                 "Buy credit", "Best bid at")


class SearchTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, app.px(14), 0, 0))
        self.app = app
        notebook.add(self, text="Search")
        self._build_search_bar()
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(app.px(8), 0))
        for text, state in (("Collapse all", False), ("Expand all", True)):
            ttk.Button(row, text=text, style="Ghost.TButton",
                       command=lambda state=state: self.expand_all(state)).pack(side="right")
        self.info = tk.StringVar(value="Type a card name or a Multiverse ID and press Enter.")
        self.hint = wrapping(ttk.Label(row, textvariable=self.info, style="Muted.TLabel"))
        self.hint.pack(side="left", fill="x", expand=True)

        self.detail = tk.StringVar()          # about the row picked; packed first, so it keeps its place
        wrapping(ttk.Label(self, textvariable=self.detail, style="Muted.TLabel")).pack(side="bottom", fill="x",
                                                                                      pady=(app.px(6), 0))
        cols, heads, widths, numeric = zip(*COLUMNS)
        self.tree = make_tree(app, self, "results", cols, heads, widths, numeric=[c for c, n in zip(cols, numeric) if n],
                              tree=("Card / store", 220), flex=("#0", "variant"))
        self.rows: dict[str, tuple[dict, str | None]] = {}        # row -> (printing, store; None = the printing itself)
        self.menu = tk.Menu(self, **th.menu_options(app.f))
        self.menu.add_command(label="Open store page", command=lambda: self.open_page(self.tree.focus()))
        self.menu.add_command(label="Copy", accelerator="Ctrl+C", command=self.copy)
        self.tree.bind("<<TreeviewSelect>>", self._describe, add="+")
        self.tree.bind("<Double-1>", self._double, add="+")
        self.tree.bind("<Button-3>", self._popup)
        self.tree.bind("<Control-c>", self.copy)

    def _build_search_bar(self) -> None:
        app = self.app
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="\u2315", font=app.f["icon"], foreground=th.ACCENT).pack(side="left", padx=(app.px(2), app.px(8)))
        self.query = tk.StringVar()
        self.entry = ttk.Entry(top, textvariable=self.query, style="Command.TEntry", font=app.f["mono"])
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.run())
        self.entry.bind("<Escape>", lambda _e: self.query.set(""))
        self.after(200, self.entry.focus_set)
        self.game = tk.StringVar(value="All")
        seg = ttk.Frame(top)
        seg.pack(side="left", padx=(app.px(10), 0))
        self.game_buttons = {}
        for g in ("All", "MTG", "FaB"):
            b = ttk.Button(seg, text=g, width=5, command=lambda g=g: self.set_game(g))
            b.pack(side="left", padx=(0, app.px(2)))
            self.game_buttons[g] = b
        self.set_game("All", search=False)
        ttk.Button(top, text="Search", style="Accent.TButton", command=self.run).pack(side="left", padx=(app.px(10), 0))

    def focus_entry(self) -> None:
        self.app.nb.select(self)
        self.entry.focus_set()
        self.entry.select_range(0, "end")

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
            results = search(con, q, game=GAMES.get(self.game.get()), limit=MOST + 1)
            rates, usd = aud_rates(con), latest_rate(con)
            nothing_yet = not results and con.execute("SELECT 1 FROM listing LIMIT 1").fetchone() is None
            con.close()
        except (sqlite3.Error, ValueError, TypeError) as e:
            messagebox.showerror(APP_TITLE, f"Search failed: {e}", parent=self.app)
            return
        self._show(results[:MOST], rates)
        self.info.set(_summary(q, results, usd, nothing_yet))

    def _show(self, results: list[dict], rates: dict) -> None:
        t = self.tree
        t.delete(*t.get_children())
        unsorted(t)
        self.rows = {}
        self.detail.set("")
        opened = len(results) <= OPEN_UP_TO
        for n, d in enumerate(results):
            odd = ["odd"] if n % 2 else []
            top = t.insert("", "end", text=d["name"], open=opened, tags=["group", *odd], values=_printing(d, rates))
            self.rows[top] = (d, None)
            best, low = best_bid_sites(d), lowest_ask_sites(d)
            compared = len(d["sites"].keys() - d["anchors"]) > 1
            for site in ordered_sites(d):
                tag = ("market" if site in d["anchors"] else "best" if site in best and compared
                       else "low" if site in low else "cont")
                row = t.insert(top, "end", text=site_label(d, site), tags=[tag, *odd], values=_store(d, site, rates, site in low))
                self.rows[row] = (d, site)

    def expand_all(self, opened: bool) -> None:
        for top in self.tree.get_children():
            self.tree.item(top, open=opened)

    # ----------------------------------------------------------------- the picked row
    def _describe(self, _e=None) -> None:
        iid = self.tree.focus()
        if iid not in self.rows:
            self.detail.set("")
            return
        d, site = self.rows[iid]
        if site is None:
            parts = [d["name"], f"{d.get('set_name') or d['set']} #{d['number']}", FINISHES.get(d["finish"], d["finish"]),
                     variant_label(d["tags"], d["finish"], d.get("edition")),
                     f"Multiverse {d['multiverse']}" if d["multiverse"] else ""]
        else:
            seen = d.get("seen", {}).get(site)
            parts = [site_label(d, site), f"price last seen {_day(seen)}" if seen else "",
                     "double-click to open the store's page" if self._url(iid) else ""]
        self.detail.set("  \u00b7  ".join(p for p in parts if p))

    def _url(self, iid: str) -> str | None:
        d, site = self.rows.get(iid, (None, None))
        url = d.get("urls", {}).get(site) if site else None
        return url if url and url.startswith(("https://", "http://")) else None

    def open_page(self, iid: str) -> None:
        """Show the store's own page for a row, in the web browser."""
        if url := self._url(iid):
            webbrowser.open(url)

    def _double(self, e) -> None:
        if self.tree.identify_region(e.x, e.y) in ("cell", "tree"):
            self.open_page(self.tree.identify_row(e.y))

    def _popup(self, e) -> None:
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.menu.entryconfigure("Open store page", state="normal" if self._url(iid) else "disabled")
        self.menu.tk_popup(e.x_root, e.y_root)

    def copy(self, _e=None) -> str:
        """The picked rows as a table to paste into a sheet, each saying which card it is."""
        lines = []
        for iid in self.tree.selection():
            d, site = self.rows[iid]
            row = self.tree.set(iid)
            card = [d["name"], *(self.tree.set(self.tree.parent(iid) or iid, c) for c in ("set", "num", "finish", "variant")),
                    d["multiverse"]]
            if site is None:
                ask = headline(d)[0]
                store = [d["site_names"][ask] if ask else "", row["sell"], condition_label(d, ask) if ask else ""]
            else:
                store = [site_label(d, site), row["sell"], row["sell_at"]]
            lines.append([*card, *store, row["buy_cash"], row["buy_credit"], row["bid_at"]])
        if lines:
            self.app.clipboard_clear()
            self.app.clipboard_append("\n".join("\t".join(map(str, line)) for line in [COPY_HEADINGS, *lines]))
        return "break"


def _summary(q: str, results: list[dict], usd: tuple | None, nothing_yet: bool) -> str:
    """The line above the results."""
    if not results:
        if nothing_yet:
            return f"No matches for \u201c{q}\u201d: no prices have been collected yet. Go to Update prices."
        return f"No matches for \u201c{q}\u201d. Check the spelling, or use fewer words."
    if len(results) > MOST:
        count = f"The first {MOST} printings: add words to narrow the search"
    else:
        count = f"{len(results)} printing{'' if len(results) == 1 else 's'}"
    text = f"{count}  \u00b7  AUD, near mint unless marked  \u00b7  x = copies in stock, or wanted by a buyer"
    if any(d["anchors"] for d in results[:MOST]):
        rate = f"US market at US$1 = A${usd[0]:.4f} ({usd[1]})" if usd else "no exchange rate yet: run an update"
        text += f"  \u00b7  {rate}"
    return text


def _aud(offer: tuple, rates: dict) -> str:
    """An offer's price in AUD; '' if there is no rate for its money yet."""
    price, _qty, currency = offer
    if price is None:
        return "-"
    if currency == "AUD":
        return f"{price:,.2f}"
    return f"{price * rates[currency]:,.2f}" if currency in rates else ""


def _bid(offer: tuple | None, rates: dict) -> str:
    if not offer:
        return ""
    qty = offer[1]
    if qty == 0:
        return "not buying"
    return _aud(offer, rates) + ("" if qty is None else f"  x{qty}")


def _printing(d: dict, rates: dict) -> tuple:
    """The line for a printing: its cheapest sale price and its best cash bid, and how close those two are."""
    ask, bid = headline(d)
    sell = sell_at = cash = credit = bid_at = share = ""
    if ask:
        sell = _aud(d["sites"][ask]["sell"], rates)
        worn = condition_label(d, ask)
        sell_at = d["site_names"][ask] + (f" \u00b7 {worn}" if worn else "")
    if bid:
        cash = _aud(d["sites"][bid]["buy_cash"], rates)
        offered = d["sites"][bid].get("buy_credit")
        credit = _aud(offered, rates) if offered and is_live_bid(offered) else ""
        bid_at = d["site_names"][bid]
        if ask:
            share = f"{d['sites'][bid]['buy_cash'][0] / d['sites'][ask]['sell'][0]:.0%}"
    return (d["set"], d["number"] or "", FINISHES.get(d["finish"], d["finish"]),
            variant_label(d["tags"], d["finish"], d.get("edition")), sell, sell_at, cash, credit, bid_at, share)


def _store(d: dict, site: str, rates: dict, lowest: bool) -> tuple:
    """The line for one store: its price with stock and condition, and what it pays."""
    sides = d["sites"][site]
    sell, notes = "", []
    if "sell" in sides:
        offer = sides["sell"]
        sell = _aud(offer, rates)
        if offer[2] != "AUD" and offer[0] is not None:
            notes.append(native_price(offer))
        if offer[1] is not None:
            notes.append(f"x{offer[1]}")
        if worn := condition_label(d, site):
            notes.append(worn)
        if lowest:
            notes.append("lowest")
    return ("", "", "", "", sell, " \u00b7 ".join(notes), _bid(sides.get("buy_cash"), rates),
            _bid(sides.get("buy_credit"), rates), "", "")


def _day(iso: str) -> str:
    return f"{dt.date.fromisoformat(iso[:10]):%d %b}".lstrip("0")
