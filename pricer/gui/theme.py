"""Terminal theme for the Pricer desktop app: a dark, dense, trading-desk look built on ttk 'clam'."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

# Palette: layered near-blacks, one cool accent, market green / red for bids and asks.
BG = "#0A0D12"        # window
PANEL = "#10151C"     # panels, table body
PANEL_2 = "#151B24"   # alternate rows, inputs
RAISED = "#1B2330"    # headings, buttons
LINE = "#232D3B"      # hairlines and borders
GRIP = "#3A475B"      # heading dividers: the edges to drag when resizing a column
TEXT = "#D8DEE9"
MUTED = "#7A8699"
DIM = "#4C5668"
ACCENT = "#2BD9C5"    # cyan: focus, active tab, primary action
ACCENT_DIM = "#123B3A"
UP = "#1FD17B"        # bids / best price
DOWN = "#F2545B"      # asks / errors
WARN = "#F5B83D"


# Font roles at 100% scale: (family kind, size in points, bold). Sizes are scaled by set_scale().
FONT_SPECS = {
    "ui": ("ui", 10, False), "ui_b": ("ui", 10, True), "small": ("ui", 9, True), "title": ("ui", 15, True),
    "icon": ("ui", 16, False), "tab": ("ui", 11, True), "mono": ("mono", 10, False), "mono_b": ("mono", 10, True),
    "metric": ("mono", 14, True), "mono_s": ("mono", 9, False),
}
ROW_HEIGHT = 26
CELL_PAD = 6                  # room left and right of a value in a table, at 100%
MIN_SCALE, MAX_SCALE = 0.75, 2.0


def fonts(root: tk.Misc) -> dict[str, tkfont.Font]:
    """Named fonts, so resizing one updates every widget that uses it."""
    families = set(tkfont.families(root))
    ui = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "Arial") if f in families), "TkDefaultFont")
    mono = next((f for f in ("Cascadia Mono", "JetBrains Mono", "Consolas", "Menlo", "Courier New") if f in families),
                "TkFixedFont")
    fam = {"ui": ui, "mono": mono}
    return {name: tkfont.Font(root, family=fam[kind], size=size, weight="bold" if bold else "normal")
            for name, (kind, size, bold) in FONT_SPECS.items()}


def display_scale(root: tk.Misc) -> float:
    """The display's own scaling (Windows' 125%, 150%, ...). Fonts follow it by themselves; pixel sizes do not."""
    return max(1.0, root.winfo_fpixels("1i") / 96)


def set_scale(root: tk.Misc, f: dict[str, tkfont.Font], scale: float) -> float:
    """Resize every themed font and the table row height. Returns the scale actually applied."""
    scale = max(MIN_SCALE, min(MAX_SCALE, round(scale, 2)))
    for name, (_kind, size, _bold) in FONT_SPECS.items():
        f[name].configure(size=max(6, round(size * scale)))
    s = ttk.Style(root)
    s.configure("Treeview", rowheight=round(ROW_HEIGHT * scale * display_scale(root)))
    return scale


def apply(root: tk.Tk) -> dict[str, tkfont.Font]:
    f = fonts(root)
    root.configure(bg=BG)
    k = display_scale(root)

    def px(*sizes: int) -> tuple[int, ...]:
        """Paddings are in pixels, so they have to follow the display's scaling. Fonts do that by themselves."""
        return tuple(round(n * k) for n in sizes)

    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL_2, bordercolor=LINE,
                lightcolor=LINE, darkcolor=LINE, troughcolor=PANEL, focuscolor=ACCENT,
                selectbackground=ACCENT_DIM, selectforeground=TEXT, font=f["ui"], insertcolor=ACCENT)

    s.configure("TFrame", background=BG)
    s.configure("Panel.TFrame", background=PANEL, bordercolor=LINE, relief="solid", borderwidth=1)
    s.configure("Bar.TFrame", background=PANEL)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
    s.configure("Muted.TLabel", background=BG, foreground=MUTED)
    s.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED)
    s.configure("Panel.TCheckbutton", background=PANEL, foreground=TEXT, focuscolor=PANEL,
                indicatorbackground=PANEL_2, indicatorforeground=ACCENT)
    s.configure("Plain.TCheckbutton", background=BG, foreground=TEXT, focuscolor=BG,
                indicatorbackground=PANEL_2, indicatorforeground=ACCENT)
    for style in ("Panel.TCheckbutton", "Plain.TCheckbutton"):
        s.configure(style, indicatorsize=px(10)[0], indicatormargin=px(1, 1, 7, 1))
    s.map("Plain.TCheckbutton", background=[("active", BG)])
    s.map("Panel.TCheckbutton", background=[("active", PANEL)], foreground=[("disabled", MUTED)],
          indicatorbackground=[("disabled", PANEL)])
    s.configure("Section.TLabel", background=BG, foreground=TEXT, font=f["ui_b"])
    s.configure("PanelSection.TLabel", background=PANEL, foreground=TEXT, font=f["ui_b"])
    s.configure("Wordmark.TLabel", background=PANEL, foreground=TEXT, font=f["title"])
    s.configure("Sub.TLabel", background=PANEL, foreground=MUTED, font=f["ui"])
    s.configure("Live.TLabel", background=PANEL, foreground=UP, font=f["ui_b"])
    s.configure("Busy.TLabel", background=PANEL, foreground=WARN, font=f["ui_b"])
    s.configure("Value.TLabel", background=PANEL, foreground=MUTED, font=f["mono_b"])
    s.configure("Metric.TLabel", background=PANEL, foreground=TEXT, font=f["metric"])
    s.configure("Good.Metric.TLabel", foreground=UP)
    s.configure("Warn.Metric.TLabel", foreground=WARN)
    s.configure("Status.TLabel", background=PANEL, foreground=DIM, font=f["mono_s"], padding=px(12, 5))

    # Buttons: quiet by default, one filled accent style for the primary action.
    s.configure("TButton", background=RAISED, foreground=TEXT, bordercolor=LINE, lightcolor=RAISED,
                darkcolor=RAISED, padding=px(14, 6), font=f["ui"], relief="flat", focusthickness=0)
    s.map("TButton", background=[("disabled", PANEL), ("pressed", LINE), ("active", "#233042")],
          foreground=[("disabled", DIM)], bordercolor=[("focus", ACCENT), ("active", "#33425A")])
    s.configure("Accent.TButton", background=ACCENT, foreground="#04201D", bordercolor=ACCENT,
                lightcolor=ACCENT, darkcolor=ACCENT, font=f["ui_b"])
    s.map("Accent.TButton", background=[("disabled", ACCENT_DIM), ("pressed", "#1FB3A3"), ("active", "#4FE6D5")],
          foreground=[("disabled", "#3E6E69")])
    s.configure("Down.TButton", foreground=DOWN)
    s.configure("Ghost.TButton", background=BG, lightcolor=BG, darkcolor=BG, foreground=MUTED, padding=px(10, 5))
    s.map("Ghost.TButton", background=[("active", PANEL_2)], foreground=[("active", TEXT)])
    s.configure("PanelGhost.TButton", background=PANEL, bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                foreground=MUTED, padding=px(8, 2))
    s.map("PanelGhost.TButton", background=[("active", RAISED)], foreground=[("active", TEXT)])

    s.configure("TEntry", fieldbackground=PANEL_2, foreground=TEXT, bordercolor=LINE, lightcolor=PANEL_2,
                darkcolor=PANEL_2, padding=px(8, 5), insertcolor=ACCENT)
    s.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)],
          fieldbackground=[("readonly", PANEL_2), ("disabled", PANEL_2)])        # newer versions of Tk make these light
    s.configure("Command.TEntry", padding=px(10, 8), font=f["mono"])

    # Tabs: flat, the open one lit in the accent. All one size, so they do not jump when one is picked.
    s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0), bordercolor=BG, lightcolor=BG,
                darkcolor=BG)
    s.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=px(18, 8), font=f["tab"],
                borderwidth=0, lightcolor=BG, darkcolor=BG, bordercolor=BG)
    s.map("TNotebook.Tab", background=[("selected", PANEL), ("active", PANEL_2)],
          foreground=[("selected", ACCENT), ("active", TEXT)], padding=[("selected", px(18, 8))],
          expand=[("selected", (0, 0, 0, 0))],
          lightcolor=[("selected", ACCENT)], bordercolor=[("selected", PANEL)])

    # Tables: dense rows, mono numbers, hairline headings.
    s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=ROW_HEIGHT,
                bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL, font=f["mono"], indent=px(20)[0])
    s.configure("Item", indicatorsize=px(11)[0], indicatormargins=px(2, 2, 6, 2))
    s.configure("Cell", padding=px(CELL_PAD, 0))
    s.map("Treeview", background=[("selected", ACCENT_DIM)], foreground=[("selected", ACCENT)])
    s.configure("Treeview.Heading", background=RAISED, foreground=MUTED, font=f["small"], relief="raised",
                borderwidth=1, bordercolor=GRIP, lightcolor=RAISED, darkcolor=RAISED, padding=px(8, 6))
    s.map("Treeview.Heading", background=[("active", "#233042")], foreground=[("active", ACCENT)])

    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=px(3)[0])
    for orient in ("Vertical", "Horizontal"):
        s.configure(f"{orient}.TScrollbar", background=RAISED, troughcolor=PANEL, bordercolor=PANEL,
                    lightcolor=RAISED, darkcolor=RAISED, arrowcolor=MUTED, gripcount=0, arrowsize=px(12)[0])
        s.map(f"{orient}.TScrollbar", background=[("active", "#2A3546")])
    s.configure("TSeparator", background=LINE)

    # Main menu strip and the scaling slider.
    s.configure("Menu.TFrame", background=BG)
    s.configure("Menu.TMenubutton", background=BG, foreground=MUTED, padding=px(10, 4), relief="flat", width=0,
                borderwidth=0, arrowsize=0, lightcolor=BG, darkcolor=BG, bordercolor=BG, font=f["ui"])
    s.map("Menu.TMenubutton", background=[("active", PANEL_2), ("pressed", PANEL_2)],
          foreground=[("active", TEXT), ("pressed", ACCENT)])
    s.configure("Horizontal.TScale", background=ACCENT, troughcolor=RAISED, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, sliderthickness=px(14)[0], gripcount=0)
    s.map("Horizontal.TScale", background=[("active", "#4FE6D5")])
    return f


def menu_options(f: dict[str, tkfont.Font]) -> dict:
    """The colours of a drop-down or right-click menu."""
    return dict(tearoff=0, bg=PANEL_2, fg=TEXT, activebackground=ACCENT_DIM, activeforeground=ACCENT,
                selectcolor=ACCENT, bd=0, font=f["ui"])


def style_tree(t: ttk.Treeview, bold: tkfont.Font | None = None) -> None:
    """Row tags shared by every table."""
    if bold is not None:
        t.tag_configure("group", font=bold)                  # a row that has rows under it
    t.tag_configure("odd", background=PANEL_2)
    t.tag_configure("cont", foreground=MUTED)
    t.tag_configure("best", foreground=UP)
    t.tag_configure("low", foreground=ACCENT)
    t.tag_configure("market", foreground=WARN)
    t.tag_configure("ask", foreground=DOWN)
    t.tag_configure("warn", foreground=WARN)


def dark_title_bar(win: tk.Misc) -> None:
    """Ask Windows 10/11 for a dark title bar to match the window."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass
