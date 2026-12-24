"""Card lists: paste one, see each card's lowest sale price and best bid, and make a sale post from it."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from pricer import cardlist
from pricer.gui import theme as th
from pricer.gui.common import APP_TITLE
from pricer.gui.widgets import make_tree, place_over, text_box, wrapping
from pricer.salepost import sale_post
from pricer.search import CONDITION_LABEL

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


class ListTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, 14, 0, 0))
        self.app = app
        notebook.add(self, text="CARD LIST")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=2, uniform="part")    # the list and its table share whatever height there is
        self.rowconfigure(3, weight=3, uniform="part")
        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="nsew")
        top.rowconfigure(0, weight=1)
        top.columnconfigure(0, weight=1, uniform="half")
        top.columnconfigure(1, weight=1, uniform="half")
        self.text = self._text_panel(top, 0, "Paste a card list")
        self.text.configure(undo=True, insertbackground=th.ACCENT)
        self.summary = self._text_panel(top, 1, "Summary")
        self.summary.configure(wrap="word")
        for tag, colour in (("head", th.ACCENT), ("sell", th.UP), ("warn", th.WARN)):
            self.summary.tag_configure(tag, foreground=colour)
        self._write_summary(LIST_HELP)

        bar = ttk.Frame(self, padding=(0, 10, 0, 0))
        bar.grid(row=1, column=0, sticky="ew")
        self.button = ttk.Button(bar, text="PRICE LIST", style="Accent.TButton", command=self.price)
        self.button.pack(side="left")
        ttk.Button(bar, text="Open file", command=self.open_file).pack(side="left", padx=8)
        ttk.Button(bar, text="Clear", style="Ghost.TButton", command=self.clear).pack(side="left")
        self.any_printing = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Ignore set and number", variable=self.any_printing,
                        style="Plain.TCheckbutton").pack(side="left", padx=(12, 0))
        self.outputs = [ttk.Button(bar, text="SALE POST", command=self.sale_post, state="disabled"),
                        ttk.Button(bar, text="SAVE CSV", command=self.save, state="disabled"),
                        ttk.Button(bar, text="COPY TABLE", command=self.copy, state="disabled")]
        for b in self.outputs:
            b.pack(side="right", padx=(8, 0))
        self.info = tk.StringVar(value="Every price is per card, in AUD.")
        wrapping(ttk.Label(self, textvariable=self.info, style="Muted.TLabel")).grid(row=2, column=0, sticky="ew",
                                                                                    pady=(8, 0))
        table = ttk.Frame(self)
        table.grid(row=3, column=0, sticky="nsew")

        cols = ("qty", "card", "set", "num", "finish", "ask", "ask_store", "bid", "bid_store", "share", "note")
        heads = ("QTY", "CARD", "SET", "#", "FINISH", "LOWEST SALE", "STORE", "BEST BID (CASH)", "STORE", "BID / SALE",
                 "NOTE")
        widths = (45, 230, 55, 70, 80, 110, 150, 130, 100, 80, 190)
        self.tree = make_tree(app, table, "list", cols, heads, widths, numeric=("qty", "num", "ask", "bid", "share"))
        self.tree.bind("<Double-1>", self.to_search, add="+")
        self.priced: list = []
        self.post_window: SalePostWindow | None = None
        self.post_lines: list | None = None               # the priced list that window was made from

    def _text_panel(self, parent, column: int, title: str) -> tk.Text:
        outer = ttk.Frame(parent, style="Panel.TFrame", padding=(14, 10, 14, 12))
        outer.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        ttk.Label(outer, text=title.upper(), style="PanelSection.TLabel").pack(anchor="w", pady=(0, 8))
        t = text_box(outer, self.app.f["mono_s"], height=3, width=20, wrap="none")
        sb = ttk.Scrollbar(outer, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        return t

    def _write_summary(self, text: str) -> None:
        t = self.summary
        t.configure(state="normal")
        t.delete("1.0", "end")
        for line in text.split("\n"):
            tag = ("head" if line.startswith(("LOWEST", "WHERE", "MOXFIELD", "FAB", "PRICER"))
                   else "sell" if line.startswith("HIGHEST") else "warn" if line.startswith("NOT ") else "")
            t.insert("end", line + "\n", tag)
        t.configure(state="disabled")

    def open_file(self) -> None:
        p = filedialog.askopenfilename(parent=self.app, title="Open a card list",
                                       filetypes=[("Card lists", "*.txt *.csv *.dek"), ("All files", "*.*")])
        if not p:
            return
        try:
            text = Path(p).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Could not open the file:\n\n{e}", parent=self.app)
            return
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.price()

    def clear(self) -> None:
        self.text.delete("1.0", "end")
        self.tree.delete(*self.tree.get_children())
        self.priced = []
        for b in self.outputs:
            b.configure(state="disabled")
        self._write_summary(LIST_HELP)
        self.info.set("Every price is per card, in AUD.")

    def price(self) -> None:
        text = self.text.get("1.0", "end")
        if not text.strip():
            self.info.set("Paste a list on the left first.")
            return
        self.button.configure(state="disabled")
        self.info.set("Pricing the list ...")
        threading.Thread(target=self._price_job, args=(text, self.any_printing.get()), daemon=True).start()

    def _price_job(self, text: str, any_printing: bool) -> None:
        """On a worker thread: the answer goes back to the window through its queue."""
        try:
            cards = cardlist.parse(text)
            con = self.app.read_con()
            try:
                lines = cardlist.price_list(con, cards, any_printing)
            finally:
                con.close()
            self.app.q.put(("list", (cards.format, lines)))
        except Exception as e:  # shown to the user by the window
            self.app.q.put(("list_error", f"{type(e).__name__}: {e}"))

    def failed(self, problem: str) -> None:
        self.button.configure(state="normal")
        self.info.set("The list was not priced.")
        messagebox.showerror(APP_TITLE, f"Could not price the list:\n\n{problem}", parent=self.app)

    def show(self, fmt: str, lines: list) -> None:
        self.priced = lines
        self.button.configure(state="normal")
        for b in self.outputs:
            b.configure(state="normal" if lines else "disabled")
        self._write_summary(cardlist.summary_text(fmt, lines))
        t = self.tree
        t.delete(*t.get_children())
        for n, x in enumerate(lines):
            k, a, b = x.shown, x.ask, x.bid
            worn = "" if not a or a.condition == "NM" else f"  {CONDITION_LABEL.get(a.condition, a.condition)}"
            ask = f"{a.price:,.2f}{worn}" if a else ""
            tags = ["odd"] if n % 2 else []
            tags += [] if x.skus else ["ask"]
            t.insert("", "end", tags=tags, values=(
                x.item.qty, x.name, k["set_code"].upper() if k else x.item.set.upper(),
                k["collector_number"] if k else x.item.number, k["finish"] if k else "",
                ask, a.store.upper() if a else "", (f"{b.price:,.2f}" + ("" if x.exact else "  ?")) if b else "",
                b.store.upper() if b else "", "" if x.bid_share is None else f"{x.bid_share:.0%}", x.notes()))
        self.info.set(f"{len(lines):,} lines  /  AUD per card  /  near mint unless marked  /  ? = the bid depends on which "
                      "printing you have  /  double-click a card to see every store" if lines else "No cards found in that text.")

    def to_search(self, e) -> None:
        if self.tree.identify_region(e.x, e.y) != "cell":
            return
        x = next((x for x in self.priced if x.skus and x.name == self.tree.set(self.tree.identify_row(e.y), "card")), None)
        if x:
            self.app.search_tab.query.set(x.name)
            self.app.search_tab.set_game({"mtg": "MTG", "fab": "FaB"}[x.skus[0]["game"]])
            self.app.nb.select(0)

    def copy(self) -> None:
        self.app.clipboard_clear()
        self.app.clipboard_append(cardlist.to_text(self.priced, "\t"))
        self.info.set("Copied. Paste it into Excel or Google Sheets, or back into this screen later.")

    def sale_post(self) -> None:
        """Open the sale post of the priced list, or bring it forward if it is open already."""
        w = self.post_window
        if w is not None and w.winfo_exists():
            if self.post_lines is self.priced:
                w.bring_forward()                         # with whatever was changed in it
                return
            w.destroy()
        self.post_window, self.post_lines = SalePostWindow(self.app, sale_post(self.priced)), self.priced

    def save(self) -> None:
        p = filedialog.asksaveasfilename(parent=self.app, title="Save the priced list",
                                         initialdir=str(self.app.ws / "reports"),
                                         initialfile=f"card_list_{time.strftime('%Y-%m-%d_%H%M')}.csv",
                                         defaultextension=".csv", filetypes=[("CSV files", "*.csv")])
        if not p:
            return
        try:
            cardlist.write_csv(self.priced, p)
        except OSError as e:  # usually: the file is open in Excel
            messagebox.showerror(APP_TITLE, f"Could not save the file:\n\n{e}", parent=self.app)
            return
        self.info.set(f"Saved {p}")


class SalePostWindow(tk.Toplevel):
    """The card list as text for Facebook or a forum, to look over, change and copy."""

    def __init__(self, app, post) -> None:
        super().__init__(app)
        self.app = app
        self.title("Sale post")
        place_over(self, app, app.px(760), app.px(640))
        self.configure(bg=th.BG)
        self.transient(app)
        top = ttk.Frame(self, padding=(16, 14, 16, 0))
        top.pack(fill="x")
        ttk.Label(top, text="SALE POST", style="Section.TLabel").pack(anchor="w")
        hint = "Each price is the lowest store sale price. Change anything you like, then copy it."
        wrapping(ttk.Label(top, text=hint, style="Muted.TLabel")).pack(fill="x", pady=(4, 0))
        if post.notes:
            wrapping(ttk.Label(top, text="\n".join(post.notes), foreground=th.WARN)).pack(fill="x", pady=(6, 0))
        bar = ttk.Frame(self, padding=(16, 4, 16, 14))
        bar.pack(side="bottom", fill="x")                 # before the text, so it keeps its place in a small window
        self.copy_button = ttk.Button(bar, text="COPY POST", style="Accent.TButton", command=self.copy)
        self.copy_button.pack(side="left")
        ttk.Button(bar, text="Save as text", command=self.save).pack(side="left", padx=8)
        self.info = tk.StringVar()
        ttk.Label(bar, textvariable=self.info, style="Muted.TLabel").pack(side="left", padx=6)
        box = ttk.Frame(self, style="Panel.TFrame", padding=(10, 8))
        box.pack(fill="both", expand=True, padx=16, pady=8)
        self.t = text_box(box, app.f["ui"], height=3, width=20, wrap="word", undo=True, insertbackground=th.ACCENT)
        sb = ttk.Scrollbar(box, command=self.t.yview)
        self.t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.t.pack(side="left", fill="both", expand=True)
        self.t.insert("1.0", post.text)
        self.t.edit_reset()                               # Ctrl+Z stops at the finished post, not at an empty box
        self.t.focus_set()
        th.dark_title_bar(self)

    def bring_forward(self) -> None:
        self.deiconify()
        self.lift()
        self.t.focus_set()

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
