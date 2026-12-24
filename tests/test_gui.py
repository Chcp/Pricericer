"""Tests for the desktop app (pricer.gui). Skipped where Tk cannot open a window (e.g. headless Linux CI)."""

import gc
import queue
import time

import pytest

tk = pytest.importorskip("tkinter")

from tkinter import filedialog, messagebox, ttk  # noqa: E402

from pricer import db, gui, util  # noqa: E402
from pricer.catalog import fabcube  # noqa: E402
from pricer.gui import app as gui_app, common, list_tab, queries, review_tab, theme as th, widgets  # noqa: E402


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """One window for the module: creating many Tk roots in one process is unreliable on Windows."""
    tmp = tmp_path_factory.mktemp("gui")
    mp = pytest.MonkeyPatch()
    mp.setenv("PRICER_HOME", str(tmp / "home"))
    mp.setenv("PRICER_WORKSPACE", str(tmp / "ws"))
    mp.setattr(messagebox, "showinfo", lambda *a, **k: None)
    mp.setattr(messagebox, "showerror", lambda *a, **k: None)
    try:
        a = gui.PricerApp()
    except tk.TclError as e:
        mp.undo()
        pytest.skip(f"no display for Tk: {e}")
    yield a
    a.destroy()
    del a
    gc.collect()  # drop Tk variables here: collected on a later test's worker thread they block it for seconds
    mp.undo()


def test_guess_name():
    assert review_tab.guess_name("Glen Elendra Archmage (Borderless 115)") == "Glen Elendra Archmage"
    assert review_tab.guess_name("Truce [Rainbow Foil] (ROS219)") == "Truce"
    assert review_tab.guess_name("") == ""


def test_workspace_honours_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICER_WORKSPACE", str(tmp_path / "w"))
    ws = common.workspace()
    assert ws == tmp_path / "w"
    assert (ws / "inputs").is_dir() and (ws / "reports").is_dir()


def test_documents_dir_exists():
    assert util.documents_dir().name  # resolves to some folder on every platform


def test_sku_lookup_and_counts(con, fab_files):
    fabcube.load(con, *fab_files)
    con.commit()
    rows = queries.sku_lookup(con, "truce", "fab")
    assert rows and all(r["name"] == "Truce" for r in rows)
    assert queries.sku_lookup(con, "   ") == []
    c = queries.db_counts(con)
    assert c["printings"] > 0 and c["listings"] == 0


def test_read_connection_does_not_need_write_lock(tmp_path):
    path = tmp_path / "x.db"
    writer = db.connect(path)
    writer.execute("BEGIN IMMEDIATE")  # hold the write lock, like a running update
    reader = db.connect(path, init=False)
    reader.execute("PRAGMA busy_timeout = 100")
    assert reader.execute("SELECT COUNT(*) FROM site").fetchone()[0] > 0
    reader.close()
    writer.rollback()
    writer.close()


def test_app_search_empty_db(app):
    app.search_tab.query.set("jace")
    app.search_tab.run()
    assert "No matches" in app.search_tab.info.get()
    assert app.nb.index("end") == 4


def test_rematch_job_finishes(app):
    app._job("rematch", {k: "" for k, *_ in common.SOURCES})
    kinds = []
    while True:
        try:
            kinds.append(app.q.get_nowait()[0])
        except queue.Empty:
            break
    assert "done" in kinds and "error" not in kinds
    assert list((app.ws / "reports").glob("match_report_*.md"))


def test_scale_bar_and_zoom(app):
    base = app.f["mono"].cget("size")
    app.set_ui_scale(1.5)
    assert app.scale == 1.5
    assert app.f["mono"].cget("size") > base
    assert common.load_settings()["scale"] == 1.5          # remembered for next launch
    app.set_ui_scale(9)                                  # clamped to the maximum
    assert app.scale == th.MAX_SCALE
    app.toggle_scale_bar(True)
    assert app.scale_bar.winfo_manager() == "pack" and common.load_settings()["show_scale_bar"] is True
    app.toggle_scale_bar(False)
    assert app.scale_bar.winfo_manager() == ""
    app.set_ui_scale(1.0)
    assert app.f["mono"].cget("size") == base


def _drag(app, tree, col, dx):
    """Drag a column's right-hand edge with real mouse events."""
    app.update()
    cols = tree["columns"]
    total = sum(tree.column(c, "width") for c in cols)
    tree.xview_moveto(1 if col == cols[-1] else 0)  # on a small screen the last column needs scrolling to
    app.update()
    x = sum(tree.column(c, "width") for c in cols[:cols.index(col) + 1]) - round(tree.xview()[0] * total) - 1
    assert tree.identify_region(x, 12) == "separator"
    tree.event_generate("<Motion>", x=x, y=12)
    tree.event_generate("<ButtonPress-1>", x=x, y=12)
    tree.event_generate("<B1-Motion>", x=x + dx, y=12)
    tree.event_generate("<ButtonRelease-1>", x=x + dx, y=12)
    app.update()


def test_columns_can_be_resized_and_are_remembered(app):
    app.geometry("1280x800")
    app.nb.select(0)
    app.update()
    t = app.search_tab.tree
    if not t.winfo_viewable():
        pytest.skip("window not mapped")
    assert sum(t.column(c, "width") for c in t["columns"]) >= t.winfo_width() - 10  # fills the window at first
    for col, dx in (("card", -90), ("card", 60), ("tags", 20), ("buy_credit", 40)):
        before = app.sizers["search"].widths()
        _drag(app, t, col, dx)
        after = app.sizers["search"].widths()
        assert abs(after[col] - before[col] - dx) <= 6                                # the edge stays where it is dropped
        assert {c: w for c, w in after.items() if c != col} == {c: w for c, w in before.items() if c != col}
    widths = app.sizers["search"].widths()
    app.geometry("1400x800")
    app.update()
    assert app.sizers["search"].widths() == widths                                  # kept when the window changes
    assert common.load_settings()["columns"]["search"] == widths                       # and for the next launch

    again = ttk.Treeview(app, columns=t["columns"], show="headings")
    assert widgets.ColumnSizer(again, "search", common.load_settings(), app.f, flex=("card",)).widths() == widths
    again.destroy()

    app.reset_columns()
    assert "columns" not in common.load_settings()
    assert app.sizers["search"].widths()["tags"] == app.sizers["search"].defaults["tags"]


def test_double_click_fits_column_to_contents(app):
    t = app.search_tab.tree
    row = t.insert("", "end", values=("A very long card name that does not fit the default column width at all", "SLD"))
    app.sizers["search"].fit("card")
    assert t.column("card", "width") >= app.f["mono"].measure(t.set(row, "card"))
    app.sizers["search"].fit("set")
    assert t.column("set", "width") < 100
    t.delete(row)
    app.reset_columns()


def test_bad_saved_widths_are_ignored(app):
    t = ttk.Treeview(app, columns=("card", "set"), show="headings")
    for bad in ([], {"search": 3}, {"search": {"gone": 90, "set": "wide"}}):
        assert widgets.ColumnSizer(t, "search", {"columns": bad}, app.f).custom == {}
    t.destroy()


def test_store_prices_reach_the_price_board(app, monkeypatch):
    """The board shows the store's name, its price, and which one is lowest; the feed tab has the store update."""
    offers = {"ronin": {"sell": (8.0, None, "AUD")}, "area52": {"sell": (6.0, None, "AUD")}, "guf": {"sell": (5.0, None, "AUD")}}
    row = {"sku_id": "x", "game": "mtg", "name": "Skullclamp", "set": "DST", "number": "140", "tags": "", "finish": "nonfoil",
           "multiverse": "", "sites": offers, "conditions": {"ronin": "NM", "area52": "NM", "guf": "ANY"},
           "site_names": {"ronin": "Ronin Games", "area52": "Area 52", "guf": "Guf"}, "anchors": set()}
    monkeypatch.setattr("pricer.gui.search_tab.search", lambda *a, **k: [row])
    app.search_tab.query.set("skullclamp")
    app.search_tab.run()
    t = app.search_tab.tree
    assert [(t.set(i, "site"), t.set(i, "sell")) for i in t.get_children()] == \
        [("GUF", "5.00  ungraded"), ("AREA 52", "6.00  LOWEST"), ("RONIN GAMES", "8.00")]
    assert "low" in t.item(t.get_children()[1], "tags")
    assert app.update_tab.stores_info.get() == "Not collected yet"


def test_unattended_update_writes_a_log(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PRICER_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("pricer.cli.cmd_update_stores", lambda args: print("read 36 stores") or 0)
    monkeypatch.setattr("sys.argv", ["Pricer.exe", "--update-stores"])
    assert gui.main() == 0
    assert "read 36 stores" in (tmp_path / "ws" / "reports" / "store_update.log").read_text(encoding="utf-8")


def _pump(app, done, seconds=5):
    end = time.time() + seconds
    while not done() and time.time() < end:
        app._drain_queue()
        app.update()
        time.sleep(0.01)
    assert done()


def test_card_list_screen(app, tmp_path, monkeypatch, fab_files):
    con = db.connect(app.db_path)
    fabcube.load(con, *fab_files)
    con.close()
    app.list_tab.price()
    assert "Paste a list" in app.list_tab.info.get()
    app.list_tab.text.insert("1.0", "3x Truce (blue) (ROS219)\n1x Not A Card (red)")
    app.list_tab.price()
    _pump(app, lambda: app.list_tab.priced)
    t = app.list_tab.tree
    rows = [(t.set(i, "qty"), t.set(i, "card"), t.set(i, "num"), t.set(i, "note")) for i in t.get_children()]
    assert rows == [("3", "Truce", "ROS219", ""), ("1", "1x Not A Card (red)", "", "not recognised")]
    assert "read as a FaB deck list" in app.list_tab.summary.get("1.0", "end")
    app.list_tab.copy()
    assert app.clipboard_get().startswith("Qty\tGame\tName")
    out = tmp_path / "priced.csv"
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: str(out))
    app.list_tab.save()
    assert "Truce" in out.read_text(encoding="utf-8-sig")
    app.list_tab.sale_post()
    w = next(w for w in app.winfo_children() if isinstance(w, list_tab.SalePostWindow))
    w.t.insert("1.0", "Pick up in Perth\n")
    w.copy()
    assert app.clipboard_get().startswith("Pick up in Perth\nFOR SALE: 3 cards") and "Truce (blue)" in app.clipboard_get()
    post = tmp_path / "post.txt"
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: str(post))
    w.save()
    assert post.read_text(encoding="utf-8").startswith("Pick up in Perth")
    w.destroy()
    monkeypatch.setattr("pricer.cardlist.price_list", lambda *a: 1 / 0)
    app.list_tab.price()
    _pump(app, lambda: "not priced" in app.list_tab.info.get())
    assert str(app.list_tab.button["state"]) == "normal"
    app.list_tab.clear()
    assert app.list_tab.priced == [] and "MOXFIELD" in app.list_tab.summary.get("1.0", "end")


@pytest.mark.parametrize("screen, dpi, need, size", [
    ((1920, 1080), 1.0, 900, (1280, 800)),
    ((2560, 1440), 1.5, 1300, (1920, 1200)),       # the text is 1.5 times as big, so the window is too
    ((2560, 1440), 1.0, 1500, (1500, 800)),        # never narrower than its header
    ((1366, 768), 1.25, 1100, (1346, 658)),        # a small screen: as much as there is, clear of the taskbar
])
def test_opening_size(screen, dpi, need, size):
    w, h, x, y = gui_app.opening_place(*screen, dpi, need)
    assert (w, h) == size
    assert 0 <= x and x + w <= screen[0] and 0 <= y and y + h <= screen[1]


def test_sizes_follow_the_display_scaling(app):
    """On a 150% display fonts grow with Windows' setting, and so must what is measured in pixels."""
    was = float(app.tk.call("tk", "scaling"))
    try:
        app.tk.call("tk", "scaling", 1.5 * 96 / 72)
        assert th.display_scale(app) == pytest.approx(1.5, abs=0.02)
        th.set_scale(app, app.f, 1.0)
        assert int(ttk.Style(app).lookup("Treeview", "rowheight")) == 39
    finally:
        app.tk.call("tk", "scaling", was)
        th.set_scale(app, app.f, 1.0)


def test_nothing_important_is_cut_off_in_a_narrow_window(app):
    app.geometry("1000x620")
    app.update()
    clock = app.state_lab.master
    if not clock.winfo_viewable():
        pytest.skip("window not mapped")
    for v, _lab in app.kpi.values():
        v.set("1,000,000,000")
    app.update()
    assert clock.winfo_rootx() + clock.winfo_reqwidth() <= app.winfo_rootx() + app.winfo_width()
    app.nb.select(0)
    app.search_tab.info.set("A long hint. " * 40)
    app.update()
    hint = next(w for w in app.search_tab.tree.master.master.winfo_children() if isinstance(w, ttk.Label))
    assert hint.winfo_reqwidth() <= app.winfo_width() and hint.winfo_height() > app.f["ui"].metrics("linespace") * 1.8
    app.refresh_status()
    app.geometry("1280x800")
    app.update()


def test_a_wide_saved_column_does_not_hide_the_prices(app):
    app.geometry("1280x800")
    app.nb.select(1)
    app.update()
    t, sizer = app.list_tab.tree, app.sizers["list"]
    if not t.winfo_viewable():
        pytest.skip("window not mapped")
    sizer.fill()
    try:
        saved = {**sizer.defaults, "card": 900}
        app.settings["columns"] = {"list": dict(saved)}
        sizer._restore()
        sizer.fill()
        assert sizer.widths()["card"] < 400                                     # narrowed to what the window has room for
        assert sum(sizer.widths().values()) <= max(t.winfo_width(), sum(sizer.defaults.values()))
        app.settings["columns"] = {"list": {**sizer.defaults, "card": 900, "bid": 500}}
        sizer._restore()
        sizer.fill()
        assert sum(sizer.widths().values()) <= max(t.winfo_width(), sum(sizer.defaults.values()))
        assert all(w >= sizer.defaults[c] for c, w in sizer.widths().items())
        _drag(app, t, "qty", 20)                                                # another column is dragged
        kept = common.load_settings()["columns"]["list"]
        assert kept["card"] == 900 and abs(kept["qty"] - saved["qty"] - 20) <= 6    # the user's own width is not lost
    finally:
        app.reset_columns()
        app.nb.select(0)


def test_a_release_without_a_press_saves_no_widths(app):
    """Maximising by a double-click on the title bar ends with a button release over the table."""
    app.geometry("1280x800")
    app.nb.select(0)
    app.update()
    t = app.search_tab.tree
    if not t.winfo_viewable():
        pytest.skip("window not mapped")
    app.reset_columns()
    app.geometry("1500x800")
    app.update()
    t.event_generate("<ButtonRelease-1>", x=300, y=200)
    app.update()
    assert "columns" not in common.load_settings()
    app.geometry("1280x800")
    app.update()


def test_untouched_columns_saved_by_an_older_version_get_the_new_default(app):
    t = ttk.Treeview(app, columns=("card", "set", "num"), show="headings")
    for c, w in (("card", 460), ("set", 110), ("num", 120)):    # the defaults on a 200% display
        t.column(c, width=w)
    saved = {"columns": {"search": {"card": 1451, "set": 55, "num": 90}}}
    sizer = widgets.ColumnSizer(t, "search", saved, app.f, flex=("card",), unscaled={"card": 230, "set": 55, "num": 60})
    assert sizer.widths() == {"card": 1451, "set": 110, "num": 90}
    t.destroy()


def test_price_board_shows_the_us_market_in_both_currencies(app, fab_files):
    from pricer.importers.common import ImportWriter, Price, RawListing
    from pricer.match.engine import match_listings

    con = db.connect(app.db_path)
    fabcube.load(con, *fab_files)
    for site, currency, price in (("guf", "AUD", 90.0), ("tcgplayer", "USD", 35.67)):
        w = ImportWriter(con, site, "fab", "t", currency=currency)
        w.write(RawListing("m", "Truce", raw_collector_number="ROS219", raw_finish="Normal", prices=[Price("sell", price, None)]))
        w.finish()
    match_listings(con, game="fab")
    con.execute("INSERT OR REPLACE INTO fx_rate VALUES ('2026-12-24', 'USD', 1.5, 'test')")
    con.commit()
    con.close()
    app.search_tab.query.set("truce")
    app.search_tab.run()
    t = app.search_tab.tree
    rows = {t.set(i, "site"): (t.set(i, "sell"), t.item(i, "tags")) for i in t.get_children()}
    assert rows["GUF"][0].startswith("90.00")
    assert rows["TCGPLAYER (US MARKET)"][0] == "A$53.51 (US$35.67)" and "market" in rows["TCGPLAYER (US MARKET)"][1]
    assert "US$1 = A$1.5000 (2026-12-24)" in app.search_tab.info.get()
    widgets.sort_tree(t, "sell")
    assert [t.set(i, "site") for i in t.get_children()][:2] == ["TCGPLAYER (US MARKET)", "GUF"]    # 53.51 sorts below 90


def _double_click(app, tree, col):
    """Double-click a column's right-hand edge with real mouse events."""
    app.update()
    cols = tree["columns"]
    total = sum(tree.column(c, "width") for c in cols)
    x = sum(tree.column(c, "width") for c in cols[:cols.index(col) + 1]) - round(tree.xview()[0] * total) - 1
    assert tree.identify_region(x, 12) == "separator"
    tree.event_generate("<Motion>", x=x, y=12)
    for t in (500_000, 500_100):                                      # two presses close together are a double-click
        tree.event_generate("<ButtonPress-1>", x=x, y=12, time=t)
        tree.event_generate("<ButtonRelease-1>", x=x, y=12, time=t + 20)
    app.update()


def test_double_click_fits_a_column_on_the_review_screen(app):
    app.geometry("1280x800")
    app.nb.select(3)
    app.update()
    t = app.review_tab.tree
    if not t.winfo_viewable():
        pytest.skip("window not mapped")
    app.reset_columns()
    row = t.insert("", "end", values=("A VERY LONG STORE NAME THAT THE DEFAULT WIDTH CANNOT HOLD",))
    _double_click(app, t, "site")
    assert t.column("site", "width") >= app.f["mono"].measure(t.set(row, "site"))
    t.delete(row)
    app.reset_columns()
    app.nb.select(0)


def test_percentages_sort_as_numbers(app):
    t = ttk.Treeview(app, columns=("share",), show="headings")
    for v in ("45%", "", "100%", "9%"):
        t.insert("", "end", values=(v,))
    widgets.sort_tree(t, "share")
    assert [t.set(i, "share") for i in t.get_children()] == ["9%", "45%", "100%", ""]
    t.destroy()


def test_a_failing_message_does_not_stop_the_queue(app, monkeypatch):
    again = []
    monkeypatch.setattr(app, "after", lambda ms, func=None, *args: again.append(func))
    app.q.put(("list", None))                                          # cannot be shown: showing it fails
    with pytest.raises(TypeError):
        app._drain_queue()
    assert again == [app._drain_queue]


def _windows(app, cls):
    return [w for w in app.winfo_children() if isinstance(w, cls)]


def _centre(w):
    return w.winfo_rootx() + w.winfo_width() // 2, w.winfo_rooty() + w.winfo_height() // 2


def _on_screen(w):
    x, y = w.winfo_rootx(), w.winfo_rooty()
    return 0 <= x and x + w.winfo_width() <= w.winfo_screenwidth() and 0 <= y and y + w.winfo_height() <= w.winfo_screenheight()


def test_dialogs_open_over_pricer_and_stay_on_the_screen(app):
    for w in _windows(app, list_tab.SalePostWindow):
        w.destroy()
    app.geometry("1200x760+300+200")
    app.nb.select(1)
    app.update()
    if not app.winfo_viewable():
        pytest.skip("window not mapped")
    app.list_tab.priced = []
    app.list_tab.sale_post()
    app.update()
    [post] = _windows(app, list_tab.SalePostWindow)
    assert all(abs(a - b) <= 40 for a, b in zip(_centre(post), _centre(app)))      # over Pricer, not in a screen corner
    post.destroy()
    picker = review_tab.SkuPicker(app, "Truce (ROS219)", "fab", lambda _sku: None)
    app.update()
    assert all(abs(a - b) <= 40 for a, b in zip(_centre(picker), _centre(app)))
    picker.destroy()
    app.geometry("1200x760+1400+900")                                            # Pricer half off the screen
    app.update()
    app.list_tab.priced = []
    app.list_tab.sale_post()
    app.update()
    [post] = _windows(app, list_tab.SalePostWindow)
    assert _on_screen(post)
    post.destroy()
    app.geometry("1280x800+0+0")
    app.nb.select(0)
    app.update()


def test_sale_post_twice_brings_the_same_post_forward(app):
    for w in _windows(app, list_tab.SalePostWindow):
        w.destroy()
    app.list_tab.priced = []
    app.list_tab.sale_post()
    app.update()
    [post] = _windows(app, list_tab.SalePostWindow)
    post.t.insert("1.0", "Pick up in Perth")
    app.list_tab.sale_post()
    app.update()
    assert _windows(app, list_tab.SalePostWindow) == [post] and post.text() == "Pick up in Perth"   # changes are kept
    app.list_tab.priced = list(app.list_tab.priced)                                    # the list was priced again
    app.list_tab.sale_post()
    app.update()
    [fresh] = _windows(app, list_tab.SalePostWindow)
    assert fresh is not post and fresh.text() == ""
    fresh.destroy()
