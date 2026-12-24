"""Tables, panels and the other widgets more than one screen uses."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from pricer.gui import theme as th
from pricer.gui.common import save_settings


def wrapping(label: ttk.Label) -> ttk.Label:
    """A label that goes on to a second line instead of running out of the window."""
    label.bind("<Configure>", lambda e: label.configure(wraplength=max(e.width, 100)))
    return label


def place_over(window: tk.Toplevel, parent: tk.Misc, width: int, height: int) -> None:
    """Size a window and open it over the middle of another one, all of it on the screen."""
    parent.update_idletasks()
    scale = th.display_scale(parent)
    room_w, room_h = parent.winfo_screenwidth() - round(16 * scale), parent.winfo_screenheight() - round(88 * scale)
    width, height = min(width, room_w), min(height, room_h)
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    window.geometry(f"{width}x{height}+{max(0, min(x, room_w - width))}+{max(0, min(y, room_h - height))}")


def panel(parent, title: str, tools=(), **pack) -> ttk.Frame:
    """A titled box. Returns the frame to put things in.

    tools: (text, command) of the small buttons at the right of the title.
    """
    k = th.display_scale(parent)
    outer = ttk.Frame(parent, style="Panel.TFrame", padding=[round(n * k) for n in (14, 10, 14, 12)])
    outer.pack(**pack)
    head = ttk.Frame(outer, style="Bar.TFrame")
    head.pack(fill="x", pady=(0, round(8 * k)))
    ttk.Label(head, text=title, style="PanelSection.TLabel").pack(side="left")
    for text, command in reversed(tools):
        ttk.Button(head, text=text, style="PanelGhost.TButton", command=command).pack(side="right")
    inner = ttk.Frame(outer, style="Bar.TFrame")
    inner.pack(fill="both", expand=True)
    return inner


def text_box(parent, font, **options) -> tk.Text:
    """A flat dark text box."""
    return tk.Text(parent, font=font, bg=th.PANEL, fg=th.TEXT, relief="flat", borderwidth=0, highlightthickness=0,
                   selectbackground=th.ACCENT_DIM, padx=4, pady=2, **options)


FLEX = ("card", "title", "suggestion", "reason", "note")        # the columns that take up the room there is to spare


def columns_of(t: ttk.Treeview) -> list[str]:
    """The columns on screen. "#0" is the tree's own, where each row has its text and its children."""
    return (["#0"] if "tree" in str(t.cget("show")) else []) + list(t["columns"])


def make_tree(app, parent, name: str, cols, heads, widths, numeric=(), tree: tuple[str, int] | None = None,
              flex=FLEX) -> ttk.Treeview:
    """A table with scroll bars, sortable headings and columns whose widths are remembered.

    tree: the heading and width of a first column, for a table whose rows have rows under them.
    """
    box = ttk.Frame(parent, style="Panel.TFrame", padding=1)
    box.pack(fill="both", expand=True, pady=(app.px(10), 0))
    t = ttk.Treeview(box, columns=cols, show="tree headings" if tree else "headings", selectmode="extended")
    titles = dict(zip(cols, heads))
    defaults = dict(zip(cols, widths))
    if tree:
        titles["#0"], defaults["#0"] = tree
    for c in columns_of(t):
        anchor = "e" if c in numeric else "w"
        t.heading(c, text=titles[c], anchor=anchor, command=lambda c=c, t=t: sort_tree(t, c))
        t.column(c, width=app.px(defaults[c]), minwidth=ColumnSizer.MIN, anchor=anchor, stretch=False)
    t._titles, t._numeric = titles, set(numeric)  # type: ignore[attr-defined]
    th.style_tree(t, app.f["mono_b"])
    app.sizers[name] = ColumnSizer(t, name, app.settings, app.f, flex=flex, unscaled=defaults)
    ys = ttk.Scrollbar(box, orient="vertical", command=t.yview)
    xs = ttk.Scrollbar(box, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    t.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    xs.grid(row=1, column=0, sticky="ew")
    box.rowconfigure(0, weight=1)
    box.columnconfigure(0, weight=1)
    return t


class ColumnSizer:
    """Column widths the user can drag, or double-click to fit, and that are remembered between launches.

    Tk's own stretch columns re-fill the table as soon as a drag ends, which puts a dragged column straight
    back. So no column uses stretch: the flex columns fill the window here until the first drag, and after
    that the widths belong to the user. In a window too narrow for the defaults, the last flex column gives
    way first, down to three fifths of its width, then the one before it. Widths set in a large window can
    push the prices out of a smaller one, so there the columns give way, the flex columns first and none
    below its default width, and get their own width back when there is room again. The horizontal
    scrollbar covers whatever is still wider than the window.
    """

    MIN, MAX = 40, 2000

    def __init__(self, t: ttk.Treeview, name: str, settings: dict, fonts: dict, flex=(),
                 unscaled: dict[str, int] | None = None) -> None:
        self.t, self.name, self.settings, self.fonts = t, name, settings, fonts
        self.columns = columns_of(t)
        self.unscaled = unscaled or {}
        self.defaults = self.widths()
        self.flex = [c for c in self.columns if c in flex]
        self.custom: dict[str, int] = {}  # the user's own widths, once they have set any
        self._restore()
        self._before: dict[str, int] | None = None  # the widths when the mouse button went down on this table
        t.bind("<Configure>", lambda _e: self.fill(), add="+")
        t.bind("<ButtonPress-1>", self._press, add="+")
        t.bind("<ButtonRelease-1>", lambda _e: t.after_idle(self._dropped), add="+")
        t.bind("<Double-1>", self._double, add="+")

    def widths(self) -> dict[str, int]:
        return {c: int(self.t.column(c, "width")) for c in self.columns}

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
        if spare >= 0:
            self._set({c: self.defaults[c] + spare * self.defaults[c] // base for c in self.flex})
            return
        widths = {c: self.defaults[c] for c in self.flex}
        for c in reversed([c for c in self.flex if c != "#0"]):    # too narrow: the last columns give way first,
            give = min(-spare, self.defaults[c] - self.defaults[c] * 3 // 5)      # the names of a tree never
            widths[c] -= give
            spare += give
        self._set(widths)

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
        col = self.t.identify_column(e.x)
        self.fit(col if col == "#0" else self.t.column(col, "id"))
        return "break"

    def fit(self, col: str) -> None:
        """Make a column just wide enough for its heading and its longest value."""
        before = self.widths()
        k = th.display_scale(self.t)                          # the padding round a value and a heading follows it
        beside = 2 * round(th.CELL_PAD * k) + 8               # our padding on both sides, and 4 px of Tk's own on each
        need = max(self._longest(col) + beside, self.fonts["small"].measure(self.t.heading(col, "text")) + round(24 * k))
        self.t.column(col, width=max(self.MIN, min(self.MAX, need)))
        self._remember(before)

    def _longest(self, col: str) -> int:
        """The widest thing in a column, in pixels. In "#0" a row's children are set in from it."""
        indent = int(ttk.Style(self.t).lookup("Treeview", "indent") or 20)
        widest = 0
        for top in self.t.get_children(""):
            for depth, i in [(1, top), *((2, kid) for kid in self.t.get_children(top))]:
                if col == "#0":
                    font = self.fonts["mono_b" if depth == 1 else "mono"]
                    widest = max(widest, depth * indent + font.measure(self.t.item(i, "text")))
                else:
                    widest = max(widest, self.fonts["mono"].measure(self.t.set(i, col)))
        return widest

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


def unsorted(t: ttk.Treeview) -> None:
    """The rows were replaced: take the arrow off the heading."""
    t._sort_desc = {}  # type: ignore[attr-defined]
    for c, title in getattr(t, "_titles", {}).items():
        t.heading(c, text=title)


def _sort_key(value: str):
    """Prices and other numbers in order first, then words."""
    s = value.replace("AUD", "").replace("A$", "").replace("US$", "").replace(",", "").replace("%", "")
    try:
        return (0, float(s.strip().split(" ")[0]), "")
    except ValueError:
        return (1, 0.0, value.lower())


def sort_tree(t: ttk.Treeview, col: str) -> None:
    """Sort by a column, and the other way round the next time. Rows stay under their parent, sorted there too."""
    desc = getattr(t, "_sort_desc", {}).get(col, False)

    def value(i: str) -> str:
        return t.item(i, "text") if col == "#0" else t.set(i, col)

    def ordered(rows) -> list:
        out = sorted(rows, key=lambda i: _sort_key(value(i)), reverse=desc)
        if any(_sort_key(value(i))[0] == 0 for i in out):   # blanks and "not buying" stay below the prices either way
            out.sort(key=lambda i: _sort_key(value(i))[0])
        return out

    for n, top in enumerate(ordered(t.get_children(""))):
        t.move(top, "", n)
        kids = t.get_children(top)
        if col == "#0" or col in getattr(t, "_numeric", ()):     # stores by name or price; else as they were
            kids = ordered(kids)
            for m, kid in enumerate(kids):
                t.move(kid, top, m)
        for row in (top, *kids):
            tags = [x for x in t.item(row, "tags") if x != "odd"]
            t.item(row, tags=tags + (["odd"] if n % 2 else []))
    t._sort_desc = {col: not desc}  # type: ignore[attr-defined]
    for c, title in getattr(t, "_titles", {}).items():
        t.heading(c, text=f"{title}  {'▼' if desc else '▲'}" if c == col else title)
