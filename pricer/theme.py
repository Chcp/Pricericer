"""Terminal theme for the Pricer desktop app: a dark, dense, trading-desk look built on ttk 'clam'."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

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
    "ui": ("ui", 10, False), "ui_b": ("ui", 10, True), "small": ("ui", 8, True), "title": ("ui", 15, True),
    "icon": ("ui", 16, False), "mono": ("mono", 10, False), "mono_b": ("mono", 10, True),
    "kpi": ("mono", 17, True), "mono_s": ("mono", 9, False),
}
ROW_HEIGHT = 26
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
    root.option_add("*TCombobox*Listbox.background", PANEL_2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_DIM)
    root.option_add("*TCombobox*Listbox.selectForeground", ACCENT)
    root.option_add("*TCombobox*Listbox.font", f["ui"])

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
        s.configure(style, indicatorsize=round(10 * display_scale(root)))
    s.map("Plain.TCheckbutton", background=[("active", BG)])
    s.map("Panel.TCheckbutton", background=[("active", PANEL)], foreground=[("disabled", MUTED)],
          indicatorbackground=[("disabled", PANEL)])
    s.configure("Section.TLabel", background=BG, foreground=MUTED, font=f["small"])
    s.configure("PanelSection.TLabel", background=PANEL, foreground=MUTED, font=f["small"])
    s.configure("Wordmark.TLabel", background=PANEL, foreground=TEXT, font=f["title"])
    s.configure("Sub.TLabel", background=PANEL, foreground=ACCENT, font=f["small"])
    s.configure("KpiLabel.TLabel", background=PANEL, foreground=MUTED, font=f["small"])
    s.configure("KpiValue.TLabel", background=PANEL, foreground=TEXT, font=f["kpi"])
    s.configure("KpiUp.TLabel", background=PANEL, foreground=UP, font=f["kpi"])
    s.configure("KpiWarn.TLabel", background=PANEL, foreground=WARN, font=f["kpi"])
    s.configure("Clock.TLabel", background=PANEL, foreground=MUTED, font=f["mono_b"])
    s.configure("Live.TLabel", background=PANEL, foreground=UP, font=f["small"])
    s.configure("Busy.TLabel", background=PANEL, foreground=WARN, font=f["small"])
    s.configure("Status.TLabel", background=PANEL, foreground=DIM, font=f["mono_s"], padding=(12, 5))

    # Buttons: quiet by default, one filled accent style for the primary action.
    s.configure("TButton", background=RAISED, foreground=TEXT, bordercolor=LINE, lightcolor=RAISED,
                darkcolor=RAISED, padding=(14, 7), font=f["ui"], relief="flat", focusthickness=0)
    s.map("TButton", background=[("disabled", PANEL), ("pressed", LINE), ("active", "#233042")],
          foreground=[("disabled", DIM)], bordercolor=[("focus", ACCENT), ("active", "#33425A")])
    s.configure("Accent.TButton", background=ACCENT, foreground="#04201D", bordercolor=ACCENT,
                lightcolor=ACCENT, darkcolor=ACCENT, font=f["ui_b"])
    s.map("Accent.TButton", background=[("disabled", ACCENT_DIM), ("pressed", "#1FB3A3"), ("active", "#4FE6D5")],
          foreground=[("disabled", "#3E6E69")])
    s.configure("Up.TButton", foreground=UP)
    s.configure("Down.TButton", foreground=DOWN)
    s.configure("Ghost.TButton", background=BG, lightcolor=BG, darkcolor=BG, foreground=MUTED, padding=(10, 6))
    s.map("Ghost.TButton", background=[("active", PANEL_2)], foreground=[("active", TEXT)])

    s.configure("TEntry", fieldbackground=PANEL_2, foreground=TEXT, bordercolor=LINE, lightcolor=PANEL_2,
                darkcolor=PANEL_2, padding=(8, 6), insertcolor=ACCENT)
    s.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])
    s.configure("Command.TEntry", padding=(10, 9), font=f["mono"])
    s.configure("TCombobox", fieldbackground=PANEL_2, background=RAISED, foreground=TEXT, arrowcolor=MUTED,
                bordercolor=LINE, lightcolor=PANEL_2, darkcolor=PANEL_2, padding=(8, 6))
    s.map("TCombobox", fieldbackground=[("readonly", PANEL_2)], foreground=[("readonly", TEXT)],
          bordercolor=[("focus", ACCENT)], arrowcolor=[("active", ACCENT)])

    # Tabs: flat, uppercase, active tab lit in the accent.
    s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    s.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(20, 10), font=f["small"],
                borderwidth=0, lightcolor=BG, darkcolor=BG, bordercolor=BG)
    s.map("TNotebook.Tab", background=[("selected", PANEL), ("active", PANEL_2)],
          foreground=[("selected", ACCENT), ("active", TEXT)],
          lightcolor=[("selected", ACCENT)], bordercolor=[("selected", PANEL)])

    # Tables: dense rows, mono numbers, hairline headings.
    s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=ROW_HEIGHT,
                bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL, font=f["mono"])
    s.map("Treeview", background=[("selected", ACCENT_DIM)], foreground=[("selected", ACCENT)])
    s.configure("Treeview.Heading", background=RAISED, foreground=MUTED, font=f["small"], relief="raised",
                borderwidth=1, bordercolor=GRIP, lightcolor=RAISED, darkcolor=RAISED, padding=(8, 7))
    s.map("Treeview.Heading", background=[("active", "#233042")], foreground=[("active", ACCENT)])

    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=3)
    for orient in ("Vertical", "Horizontal"):
        s.configure(f"{orient}.TScrollbar", background=RAISED, troughcolor=PANEL, bordercolor=PANEL,
                    lightcolor=RAISED, darkcolor=RAISED, arrowcolor=MUTED, gripcount=0)
        s.map(f"{orient}.TScrollbar", background=[("active", "#2A3546")])
    s.configure("TSeparator", background=LINE)

    # Main menu strip and the scaling slider.
    s.configure("Menu.TFrame", background=BG)
    s.configure("Menu.TMenubutton", background=BG, foreground=MUTED, padding=(10, 4), relief="flat",
                borderwidth=0, arrowsize=0, lightcolor=BG, darkcolor=BG, bordercolor=BG, font=f["ui"])
    s.map("Menu.TMenubutton", background=[("active", PANEL_2), ("pressed", PANEL_2)],
          foreground=[("active", TEXT), ("pressed", ACCENT)])
    s.configure("Horizontal.TScale", background=ACCENT, troughcolor=RAISED, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, sliderthickness=14, gripcount=0)
    s.map("Horizontal.TScale", background=[("active", "#4FE6D5")])
    return f


def style_tree(t: ttk.Treeview) -> None:
    """Row tags shared by every table."""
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
