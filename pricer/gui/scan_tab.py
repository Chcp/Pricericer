"""Scan: photograph cards on this PC or with a phone, or type their numbers. Either way the list goes on to Card list."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
import tkinter as tk
import webbrowser
from dataclasses import asdict
from tkinter import ttk

from pricer import cardlist
from pricer.gui.widgets import make_tree, panel, wrapping
from pricer.labels import FINISHES, variant_label
from pricer.scan import qr
from pricer.scan.quick import Finder, Printing
from pricer.scan.server import ScanServer
from pricer.util import data_dir

ABOUT = ("Photograph a binder page, cards on a table or a single card. Every card is named with its printing and lowest price, "
         "and the finished list opens in Card list.")
STEPS = """\
1.  Use the same Wi-Fi as this PC.
2.  Point the phone's camera at the code.
3.  If Windows asks, allow private networks."""
NOT_OPEN = ("Does the page not open there? Then set this Wi-Fi to Private in Windows: Settings, Network and internet, the "
            "network's name.")
NO_NETWORK = "This PC is not on a network now, so a phone cannot reach it."
WAIT = 40                                                             # seconds without a phone before that is said
TYPING = "A set and number, or a name: WTR043, MH3 123. Add f for foil, x2 for two. Then just 124 for the next card of the set."
QUIET = 4                                                             # light squares round a QR code, which readers need
ROOM = 480                                                            # a lower panel gets a smaller code, to show the steps too

SIDE = 320                                                            # the width of the camera panel
CHOICES = (("card", "Card", 230, False), ("set", "Set", 180, False), ("num", "#", 80, True),
           ("kind", "Edition, treatment", 170, False), ("finishes", "Finishes", 150, False))
COLUMNS = (("qty", "Qty", 45, True), ("card", "Card", 245, False), ("num", "Number", 90, False), ("finish", "Finish", 110, False),
           ("low", "Lowest sale", 100, True), ("store", "Store", 120, False), ("next", "Next lowest", 100, True),
           ("bid", "Best bid", 85, True))


class ScanTab(ttk.Frame):
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        super().__init__(notebook, padding=(0, app.px(14), 0, 0))
        self.app = app
        notebook.add(self, text="Scan")
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self.server = ScanServer(app.db_path, lambda text, what: app.q.put(("scan", (text, what))))
        self._build_camera()
        self._build_typing()

    def destroy(self) -> None:
        self.server.stop()
        super().destroy()

    # ----------------------------------------------------------------- with a camera
    def _build_camera(self) -> None:
        px = self.app.px
        side = ttk.Frame(self, width=px(SIDE))
        side.grid(row=0, column=0, sticky="nsew", padx=(0, px(12)))
        side.pack_propagate(False)
        box = panel(side, "With a camera", fill="both", expand=True)
        self.about = wrapping(ttk.Label(box, text=ABOUT, style="Panel.TLabel"))
        self.about.pack(fill="x")
        self.here_button = ttk.Button(box, text="Scan on this PC", style="Accent.TButton", command=self.open_here)
        self.here_button.pack(fill="x", pady=(px(14), 0))
        self.phone_button = ttk.Button(box, text="Let my phone connect", command=self.toggle_phone)
        self.phone_button.pack(fill="x", pady=(px(8), 0))
        self.phone_state = tk.StringVar()
        wrapping(ttk.Label(box, textvariable=self.phone_state, style="Sub.TLabel")).pack(fill="x", pady=(px(10), 0))
        self.phone = ttk.Frame(box, style="Bar.TFrame")
        self.code = tk.Canvas(self.phone, bg="#FFFFFF", highlightthickness=0, borderwidth=0)
        self.code.pack(pady=(px(4), px(8)))
        self.address = tk.StringVar()
        ttk.Entry(self.phone, textvariable=self.address, state="readonly", font=self.app.f["mono_s"],
                  justify="center").pack(fill="x")
        self.phone_help = tk.StringVar()
        wrapping(ttk.Label(self.phone, textvariable=self.phone_help, style="Panel.TLabel")).pack(fill="x", pady=(px(10), 0))

    def open_here(self) -> None:
        address = self.server.start()
        self._get_ready()
        webbrowser.open(address)

    def _get_ready(self) -> None:
        """Makes the price file now, on a thread, so that the page does not have to wait for it."""
        def job() -> None:
            with contextlib.suppress(sqlite3.Error, OSError):                # the page says so if it is still wrong then
                self.server.price_file()
        threading.Thread(target=job, daemon=True).start()

    def toggle_phone(self) -> None:
        on = not self.phone.winfo_manager()
        address = self.server.allow_phone(on)
        if not address:
            self.phone.pack_forget()
            self.about.pack(fill="x", before=self.here_button)
            self.phone_button.configure(text="Let my phone connect")
            self.phone_state.set(NO_NETWORK if on else "")
            return
        self._get_ready()
        self.address.set(address)
        self._draw_code(address)
        self.phone_button.configure(text="Stop letting it connect")
        self.about.pack_forget()                                      # the code and the steps take its place
        self.phone.pack(fill="x")
        self.server.phone_seen, self.waiting_since = None, time.time()
        self._watch()

    def _draw_code(self, address: str) -> None:
        self.update_idletasks()                                       # the panel's height is known only then
        code, size = qr.matrix(address), self.app.px(5 if self.phone.master.winfo_height() >= self.app.px(ROOM) else 4)
        side = (len(code) + 2 * QUIET) * size
        self.code.delete("all")
        self.code.configure(width=side, height=side)
        for y, row in enumerate(code, QUIET):
            for x, dark in enumerate(row, QUIET):
                if dark:
                    self.code.create_rectangle(x * size, y * size, (x + 1) * size, (y + 1) * size, fill="#000000", width=0)

    def _watch(self) -> None:
        """Says when the phone has found its way here."""
        if not self.phone.winfo_manager():
            return
        seen, now = self.server.phone_seen, time.time()
        if seen is None:
            self.phone_state.set("Waiting for the phone")
            self.phone_help.set(STEPS if now - self.waiting_since < WAIT else NOT_OPEN)
        else:
            self.phone_state.set("The phone is connected." if now - seen < 60 else "The phone was here earlier.")
            self.phone_help.set("")
        self.after(1000, self._watch)

    def received(self, text: str, what: str) -> None:
        """A batch from the scan page: on to Card list."""
        self._to_list(text, what)
        self.app.deiconify()
        self.app.lift()

    def _to_list(self, text: str, what: str) -> None:
        self.app.nb.select(self.app.list_tab)
        self.app.list_tab.load(text, what)

    # ----------------------------------------------------------------- by typing
    def _build_typing(self) -> None:
        app, px = self.app, self.app.px
        box = ttk.Frame(self)
        box.grid(row=0, column=1, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(3, weight=1)
        ttk.Label(box, text="By typing", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(px(10), px(8)))
        self.text = tk.StringVar()
        self.entry = ttk.Entry(box, textvariable=self.text, style="Command.TEntry", font=app.f["mono"])
        self.entry.grid(row=1, column=0, sticky="ew")
        self.help = tk.StringVar(value=TYPING)
        wrapping(ttk.Label(box, textvariable=self.help, style="Muted.TLabel")).grid(row=2, column=0, sticky="ew", pady=(px(8), 0))
        tables = ttk.Frame(box)
        tables.grid(row=3, column=0, sticky="nsew")
        self.choices = self._table(tables, "scan_choices", CHOICES, height=6)
        self.typed = self._table(tables, "scan_typed", COLUMNS)
        self.choices.master.pack_forget()
        bar = ttk.Frame(box, padding=(0, px(10), 0, 0))
        bar.grid(row=4, column=0, sticky="ew")
        self.total = tk.StringVar()
        self.buttons = [ttk.Button(bar, text="Open in Card list", style="Accent.TButton", command=self.to_list),
                        ttk.Button(bar, text="Remove", command=self.remove),
                        ttk.Button(bar, text="Clear", style="Ghost.TButton", command=self.clear)]
        for b in self.buttons:
            b.pack(side="left", padx=(0, px(8)))
        ttk.Label(bar, textvariable=self.total, style="Section.TLabel").pack(side="right")

        self.finder: Finder | None = None
        self.last: tuple[str, str] | None = None                          # game and set of the card before
        self.found: list = []                                             # what the choices stand for: printings or names
        self.entered = None                                               # what the text in the box means
        self.lines: dict[str, cardlist.Line] = {}                         # row -> the card with its prices
        self._later: str | None = None
        self.saved = data_dir() / "typed-cards.csv"
        self.text.trace_add("write", lambda *_: self._soon())
        for keys, act in (("<Return>", self.add), ("<KP_Enter>", self.add), ("<Escape>", lambda: self.text.set("")),
                          ("<Down>", lambda: self._move(1)), ("<Up>", lambda: self._move(-1))):
            self.entry.bind(keys, lambda _e, act=act: act() or "break")
        self.choices.bind("<ButtonRelease-1>", lambda e: self.add() if self.choices.identify_row(e.y) else None)
        self.typed.bind("<Delete>", lambda _e: self.remove())
        self.bind("<Map>", self._opened)
        self._restore()

    def _table(self, parent, name: str, columns: tuple, height: int | None = None) -> ttk.Treeview:
        cols, heads, widths, numeric = zip(*columns)
        t = make_tree(self.app, parent, name, cols, heads, widths, numeric=[c for c, n in zip(cols, numeric) if n],
                      flex=("card", "set"))
        if height:
            t.configure(height=height, selectmode="browse")
            t.master.pack_configure(expand=False, fill="x")
        return t

    def _opened(self, _e) -> None:
        self.after_idle(self.entry.focus_set)

    def _soon(self) -> None:
        """Looks the text up once the typing pauses for a moment."""
        if self._later:
            self.after_cancel(self._later)
        self._later = self.after(70, self.look)

    def look(self) -> None:
        if self._later:
            self.after_cancel(self._later)
            self._later = None
        text = self.text.get().strip()
        self.found, self.entered = [], None
        if text:
            with contextlib.closing(self.app.read_con()) as con:
                self.finder = self.finder or Finder(con)
                self.entered = self.finder.parse(text, self.last)
                printings, names = self.finder.look(con, self.entered)
            self.found = printings or names
        self.choices.delete(*self.choices.get_children())
        for i, p in enumerate(self.found):
            row = (p, "", "", "", "")
            if isinstance(p, Printing):
                finishes = ", ".join(dict.fromkeys(FINISHES.get(f, f) for f in p.skus))
                row = (p.title, p.set_name, p.number, variant_label(p.variant, "", p.edition), finishes)
            self.choices.insert("", "end", iid=str(i), values=row, tags=["odd"] if i % 2 else [])
        if self.found:
            self.choices.selection_set("0")
            self.choices.master.pack(fill="x", before=self.typed.master, pady=(self.app.px(10), 0))
        else:
            self.choices.master.pack_forget()
        self.help.set(f"No card found for \u201c{text}\u201d." if text and not self.found and len(text) > 2 else TYPING)

    def _move(self, by: int) -> None:
        if self.found:
            i = max(0, min(len(self.found) - 1, int((self.choices.selection() or ("0",))[0]) + by))
            self.choices.selection_set(str(i))
            self.choices.see(str(i))

    def add(self) -> None:
        """The marked choice joins the list; the marked name is written out so that its printings show."""
        if self._later:
            self.look()                                                   # Enter came before the pause
        if not self.found:
            return
        choice = self.found[int((self.choices.selection() or ("0",))[0])]
        if not isinstance(choice, Printing):
            self.text.set(choice)
            self.entry.icursor("end")
            self.look()
            return
        self.last = (choice.game, choice.set)
        self._insert([choice.item(self.entered)])
        self.text.set("")
        self.look()
        self.entry.focus_set()

    def _insert(self, items: list[cardlist.Item]) -> None:
        with contextlib.closing(self.app.read_con()) as con:
            lines = cardlist.price_list(con, cardlist.CardList(cardlist.TABLE, items))
        for x in lines:
            if x.skus:
                low, following = ([f"{o.price:,.2f}" for o in x.asks[:2]] + ["", ""])[:2]
                k = x.skus[0]
                number = k["collector_number"] if k["game"] == "fab" else f"{k['set_code'].upper()} {k['collector_number']}"
                row = self.typed.insert("", 0, values=(
                    x.item.qty, x.name, number, FINISHES.get(k["finish"], k["finish"]), low, x.ask.store if x.ask else "",
                    following, f"{x.bid.price:,.2f}" if x.bid else ""))
                self.lines[row] = x
        self._changed()

    def _changed(self) -> None:
        cards = sum(x.item.qty for x in self.lines.values())
        total = sum(x.item.qty * x.ask.price for x in self.lines.values() if x.ask)
        self.total.set(f"{cards} {'card' if cards == 1 else 'cards'}   A${total:,.2f}" if cards else "")
        for b in self.buttons:
            b.configure(state="normal" if cards else "disabled")
        for i, row in enumerate(self.typed.get_children()):
            self.typed.item(row, tags=["odd"] if i % 2 else [])
        with contextlib.suppress(OSError):                                 # typed cards outlive a closed window
            if cards:
                self.saved.write_text(self.table(), encoding="utf-8")
            else:
                self.saved.unlink(missing_ok=True)

    def _restore(self) -> None:
        items = []
        with contextlib.suppress(OSError):
            items = [i for i in cardlist.parse(self.saved.read_text(encoding="utf-8")).items if i.sku]
        self._insert(items)

    def table(self) -> str:
        """The typed cards as a Pricer list, in the order they were typed."""
        rows = sorted(self.lines, key=self.typed.index, reverse=True)
        return cardlist.table_text([asdict(self.lines[r].item) for r in rows])

    def to_list(self) -> None:
        self._to_list(self.table(), f"{sum(x.item.qty for x in self.lines.values())} typed cards")

    def remove(self) -> None:
        for row in self.typed.selection() or self.typed.get_children()[:1]:
            self.typed.delete(row)
            del self.lines[row]
        self._changed()
        self.entry.focus_set()

    def clear(self) -> None:
        self.typed.delete(*self.typed.get_children())
        self.lines.clear()
        self._changed()
        self.entry.focus_set()
