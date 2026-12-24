"""Tests for the desktop app (pricer.gui). Skipped where Tk cannot open a window (e.g. headless Linux CI)."""

import gc
import queue
import time

import pytest

tk = pytest.importorskip("tkinter")

from tkinter import filedialog, messagebox, ttk  # noqa: E402

from pricer import db, gui, util  # noqa: E402
from pricer.catalog import fabcube  # noqa: E402
from pricer.gui import app as gui_app, common, list_tab, queries, review_tab, scan_tab, theme as th, widgets  # noqa: E402
from pricer.labels import FINISHES  # noqa: E402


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


def _shown(tree):
    """The columns on screen, with the tree's own first column where there is one."""
    return (["#0"] if "tree" in str(tree.cget("show")) else []) + list(tree["columns"])


def _lines(tree, *cols):
    """Each printing and the stores under it: the row's own text, then the columns asked for."""
    return [[(tree.item(i, "text"), *(tree.set(i, c) for c in cols)) for i in (top, *tree.get_children(top))]
            for top in tree.get_children()]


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
    assert app.nb.index("end") == 5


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
    cols = _shown(tree)
    total = sum(tree.column(c, "width") for c in cols)
    edge = sum(tree.column(c, "width") for c in cols[:cols.index(col) + 1])
    tree.xview_moveto(max(0, edge - tree.winfo_width() // 2) / total)      # on a small screen the edge needs scrolling to
    app.update()
    x = edge - round(tree.xview()[0] * total) - 1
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
    assert sum(t.column(c, "width") for c in _shown(t)) >= t.winfo_width() - 10        # fills the window at first
    for col, dx in (("#0", -30), ("#0", 40), ("variant", 20), ("buy_credit", 40)):
        before = app.sizers["results"].widths()
        _drag(app, t, col, dx)
        after = app.sizers["results"].widths()
        assert abs(after[col] - before[col] - dx) <= 6                                # the edge stays where it is dropped
        assert {c: w for c, w in after.items() if c != col} == {c: w for c, w in before.items() if c != col}
    widths = app.sizers["results"].widths()
    app.geometry("1400x800")
    app.update()
    assert app.sizers["results"].widths() == widths                                 # kept when the window changes
    assert common.load_settings()["columns"]["results"] == widths                      # and for the next launch

    again = ttk.Treeview(app, columns=t["columns"], show="tree headings")
    assert widgets.ColumnSizer(again, "results", common.load_settings(), app.f, flex=("#0",)).widths() == widths
    again.destroy()

    app.reset_columns()
    assert "columns" not in common.load_settings()
    assert app.sizers["results"].widths()["buy_credit"] == app.sizers["results"].defaults["buy_credit"]


def test_double_click_fits_column_to_contents(app):
    t = app.search_tab.tree
    row = t.insert("", "end", text="A card", values=("SLD",))
    store = t.insert(row, "end", text="A store with a very long name that does not fit the default column width at all")
    app.sizers["results"].fit("#0")
    assert t.column("#0", "width") >= app.f["mono"].measure(t.item(store, "text"))
    app.sizers["results"].fit("set")
    assert t.column("set", "width") < 100
    t.delete(row)
    app.reset_columns()


def test_bad_saved_widths_are_ignored(app):
    t = ttk.Treeview(app, columns=("card", "set"), show="headings")
    for bad in ([], {"results": 3}, {"results": {"gone": 90, "set": "wide"}}):
        assert widgets.ColumnSizer(t, "results", {"columns": bad}, app.f).custom == {}
    t.destroy()


def test_store_prices_reach_the_price_board(app, monkeypatch):
    """Search shows the store's name, its price, and which one is lowest; Update prices says when stores were read."""
    offers = {"ronin": {"sell": (8.0, None, "AUD")}, "area52": {"sell": (6.0, None, "AUD")}, "guf": {"sell": (5.0, None, "AUD")}}
    row = {"sku_id": "x", "game": "mtg", "name": "Skullclamp", "set": "DST", "number": "140", "tags": "", "finish": "nonfoil",
           "multiverse": "", "sites": offers, "conditions": {"ronin": "NM", "area52": "NM", "guf": "ANY"},
           "site_names": {"ronin": "Ronin Games", "area52": "Area 52", "guf": "Guf"}, "anchors": set()}
    monkeypatch.setattr("pricer.gui.search_tab.search", lambda *a, **k: [row])
    app.search_tab.query.set("skullclamp")
    app.search_tab.run()
    t = app.search_tab.tree
    assert _lines(t, "sell", "sell_at") == [[("Skullclamp", "6.00", "Area 52"), ("Guf", "5.00", "ungraded"),
                                             ("Area 52", "6.00", "lowest"), ("Ronin Games", "8.00", "")]]
    (printing,) = t.get_children()
    assert t.item(printing, "open") and "low" in t.item(t.get_children(printing)[1], "tags")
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
    assert app.list_tab.priced == [] and "Moxfield text" in app.list_tab.summary.get("1.0", "end")


@pytest.mark.parametrize("screen, dpi, need, size", [
    ((1920, 1080), 1.0, 900, (1280, 800)),
    ((2560, 1440), 1.5, 1300, (1920, 1200)),       # the text is 1.5 times as big, so the window is too
    ((2560, 1440), 1.0, 1500, (1500, 800)),        # never narrower than its header
    ((1366, 768), 1.25, 1100, (1346, 658)),        # a small screen: as much as there is, clear of the taskbar
])
def test_opening_size(screen, dpi, need, size):
    w, h, x, y = gui_app.opening_place(*screen, dpi, need)
    assert (w, h) == size
    assert x >= 0 and x + w <= screen[0] and y >= 0 and y + h <= screen[1]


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
    status = app.state_lab.master
    if not status.winfo_viewable():
        pytest.skip("window not mapped")
    app.fresh_var.set("Store prices: Thu 24 Dec (39 stores)  ·  Buylists imported: Thu 24 Dec")
    app.update()
    assert status.winfo_rootx() + status.winfo_reqwidth() <= app.winfo_rootx() + app.winfo_width()
    app.nb.select(0)
    app.search_tab.info.set("A long hint. " * 40)
    app.update()
    hint = app.search_tab.hint
    assert hint.winfo_reqwidth() <= app.winfo_width() and hint.winfo_height() > app.f["ui"].metrics("linespace") * 1.8
    app.refresh_status()
    app.geometry("1280x800")
    app.update()


def test_a_wide_saved_column_does_not_hide_the_prices(app):
    app.geometry(f"{app.px(1280)}x{app.px(800)}")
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
        assert sizer.widths()["card"] < app.px(400)                             # narrowed to what the window has room for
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


@pytest.mark.parametrize("short_by", [50, 400])          # a little too narrow, and far too narrow
def test_a_narrow_window_takes_room_from_the_variant_and_not_the_names(app, monkeypatch, short_by):
    """The card and store names matter more than the variant, which the line under the table shows in full."""
    sizer = app.sizers["results"]
    app.reset_columns()
    # The width is handed to the table, so that the test does not depend on the size of the screen it runs on.
    beyond = {"px": 400}
    monkeypatch.setattr(sizer.t, "winfo_width", lambda: sum(sizer.defaults.values()) + app.px(beyond["px"]))
    sizer.fill()                                                        # a wide window first: the names grow with it
    assert sizer.widths()["#0"] > sizer.defaults["#0"]
    beyond["px"] = -short_by
    sizer.fill()
    widths = sizer.widths()
    assert widths["#0"] == sizer.defaults["#0"]
    assert widths["variant"] <= sizer.defaults["variant"] - app.px(40)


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
    app.geometry(f"{app.px(1280)}x{app.px(800)}")                                       # the size it opens at
    app.nb.select(0)
    app.update()
    app.search_tab.query.set("truce")
    app.search_tab.run()
    t = app.search_tab.tree
    printing = next(i for i in t.get_children() if any("TCGplayer" in t.item(k, "text") for k in t.get_children(i)))
    stores = {t.item(k, "text"): k for k in t.get_children(printing)}
    us = stores["TCGplayer (US market)"]
    assert (t.set(us, "sell"), t.set(us, "sell_at")) == ("53.51", "US$35.67") and "market" in t.item(us, "tags")
    assert t.set(printing, "sell") == "90.00" and t.set(printing, "sell_at") == "Guf"      # never the US reference
    text = app.f["mono"].measure(t.item(us, "text"))
    assert text < t.column("#0", "width") - app.px(20)                                      # the whole name fits
    assert "US$1 = A$1.5000 (2026-12-24)" in app.search_tab.info.get()
    widgets.sort_tree(t, "sell")
    assert [t.item(k, "text") for k in t.get_children(printing)][:2] == ["TCGplayer (US market)", "Guf"]


def _double_click(app, tree, col):
    """Double-click a column's right-hand edge with real mouse events."""
    app.update()
    cols = _shown(tree)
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
    return x >= 0 and x + w.winfo_width() <= w.winfo_screenwidth() and y >= 0 and y + w.winfo_height() <= w.winfo_screenheight()


def test_dialogs_open_over_pricer_and_stay_on_the_screen(app):
    for w in _windows(app, list_tab.SalePostWindow):
        w.destroy()
    screen_w, screen_h = app.winfo_screenwidth(), app.winfo_screenheight()
    width, height = min(1200, screen_w - 24), min(760, screen_h - 108)      # all of it on a screen of any size
    app.geometry(f"{width}x{height}+{(screen_w - width) // 2}+{max(0, (screen_h - height) // 2 - 40)}")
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


def _offer(app, game, site, sku_id, key, prices, url=None):
    from pricer.importers.common import ImportWriter, RawListing

    con = db.connect(app.db_path)
    w = ImportWriter(con, site, game, "test")
    listing = w.write(RawListing(f"shopify:{key}", "x", url=url, prices=prices))
    con.execute("INSERT OR REPLACE INTO listing_match (listing_id, sku_id, status, matched_at) VALUES (?, ?, 'matched', '')",
                (listing, sku_id))
    w.finish()
    con.close()


@pytest.fixture
def briar(app, fab_files):
    """Briar (ROS254) for sale at two stores, one of them also buying, and a buylist bid at a third."""
    from pricer.importers.common import Price

    con = db.connect(app.db_path)
    fabcube.load(con, *fab_files)
    sku = con.execute("SELECT sku_id FROM sku JOIN printing USING (printing_id) WHERE collector_number = 'ROS254'").fetchone()[0]
    con.commit()
    con.close()
    _offer(app, "fab", "ronin", sku, "briar-ronin", [Price("sell", 8.0, 4)], url="https://ronin.example/briar")
    _offer(app, "fab", "area52", sku, "briar-area52", [Price("sell", 6.0, 1)], url="javascript:alert(1)")
    _offer(app, "fab", "gameology", sku, "briar-gameology", [Price("buy_cash", 3.0, 2), Price("buy_credit", 3.45, 2)])
    app.search_tab.query.set("briar")
    app.search_tab.run()
    return app.search_tab.tree


def test_search_shows_the_best_of_each_printing_above_its_stores(app, briar):
    assert _lines(briar, "finish", "sell", "sell_at", "buy_cash", "buy_credit", "bid_at", "share")[0] == [
        ("Briar, Warden of Thorns", "Cold foil", "6.00", "Area 52", "3.00", "3.45", "Gameology", "50%"),
        ("Area 52", "", "6.00", "x1 · lowest", "", "", "", ""),
        ("Ronin Games", "", "8.00", "x4", "", "", "", ""),
        ("Gameology", "", "", "", "3.00  x2", "3.45  x2", "", "")]
    app.search_tab.expand_all(False)
    assert not any(briar.item(i, "open") for i in briar.get_children())
    app.search_tab.expand_all(True)
    assert all(briar.item(i, "open") for i in briar.get_children())


def test_long_results_start_closed(app, monkeypatch):
    def rows(*_a, **_k):
        return [{"sku_id": str(n), "game": "mtg", "name": f"Card {n}", "set": "SET", "number": str(n), "tags": "",
                 "finish": "nonfoil", "multiverse": "", "sites": {"guf": {"sell": (1.0, None, "AUD")}},
                 "conditions": {"guf": "NM"}, "site_names": {"guf": "Guf"}, "anchors": set()} for n in range(11)]

    monkeypatch.setattr("pricer.gui.search_tab.search", rows)
    app.search_tab.query.set("card")
    app.search_tab.run()
    t = app.search_tab.tree
    assert len(t.get_children()) == 11 and not any(t.item(i, "open") for i in t.get_children())


def test_sorting_keeps_the_stores_under_their_printing(app, briar):
    (printing,) = briar.get_children()
    widgets.sort_tree(briar, "#0")
    assert [briar.item(k, "text") for k in briar.get_children(printing)] == ["Area 52", "Gameology", "Ronin Games"]
    assert briar.heading("#0", "text").endswith("\u25b2")
    widgets.sort_tree(briar, "#0")
    assert [briar.item(k, "text") for k in briar.get_children(printing)] == ["Ronin Games", "Gameology", "Area 52"]
    widgets.sort_tree(briar, "sell")
    assert [briar.item(k, "text") for k in briar.get_children(printing)] == ["Area 52", "Ronin Games", "Gameology"]
    assert briar.heading("#0", "text") == "Card / store"


def test_copied_rows_say_which_card_they_are(app, briar):
    (printing,) = briar.get_children()
    briar.selection_set(briar.get_children(printing)[0])
    app.search_tab.copy()
    heading, row = app.clipboard_get().split("\n")
    got = dict(zip(heading.split("\t"), row.split("\t")))
    assert got["Card"] == "Briar, Warden of Thorns" and got["#"] == "ROS254" and got["Finish"] == "Cold foil"
    assert got["Store"] == "Area 52" and got["Sell"] == "6.00" and got["Stock"] == "x1 · lowest"


def test_only_web_addresses_are_opened(app, briar, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    (printing,) = briar.get_children()
    area52, ronin, gameology = briar.get_children(printing)
    for row in (printing, area52, gameology, ronin):
        app.search_tab.open_page(row)
    assert opened == ["https://ronin.example/briar"]
    briar.selection_set(ronin)
    briar.focus(ronin)
    app.update()
    assert "Ronin Games" in app.search_tab.detail.get() and "double-click" in app.search_tab.detail.get()


def test_tabs_and_header_say_what_is_there(app, briar):
    app.refresh_status()
    titles = [app.nb.tab(i, "text") for i in range(app.nb.index("end"))]
    assert titles[:4] == ["Search", "Card list", "Scan", "Update prices"] and titles[4].startswith("Review")
    assert app.fresh_var.get().startswith("Store prices:")


def test_review_screen_names_the_store_and_counts_in_the_tab(app):
    from pricer.importers.common import ImportWriter, Price, RawListing

    con = db.connect(app.db_path)
    w = ImportWriter(con, "gameology", "mtg", "test")
    listing = w.write(RawListing("review-me", "Some Unknown Card", prices=[Price("buy_cash", 1.0, None)]))
    con.execute("INSERT OR REPLACE INTO listing_match (listing_id, sku_id, status, confidence, reason, matched_at) "
                "VALUES (?, NULL, 'review', 0.75, 'why', '')", (listing,))
    w.finish()
    con.close()
    app.review_tab.load()
    app.refresh_status()
    t = app.review_tab.tree
    row = next(i for i in t.get_children() if t.set(i, "title") == "Some Unknown Card")
    assert (t.set(row, "site"), t.set(row, "status"), t.set(row, "conf")) == ("Gameology", "Review", "75%")
    assert app.nb.tab(app.review_tab, "text") == f"Review ({len(t.get_children()):,})"


def test_fab_editions_are_told_apart(app, fab_files):
    """The same number is printed in two editions, at very different prices."""
    from pricer.importers.common import Price

    con = db.connect(app.db_path)
    fabcube.load(con, *fab_files)
    skus = dict(con.execute("SELECT edition, sku_id FROM sku JOIN printing USING (printing_id) "
                            "WHERE collector_number = 'WTR044' AND finish = 'standard'").fetchall())
    con.commit()
    con.close()
    for edition, price in (("alpha", 20.0), ("unlimited", 2.0)):
        _offer(app, "fab", "ronin", skus[edition], f"crush-{edition}", [Price("sell", price, 1)])
    app.search_tab.query.set("spinal crush")
    app.search_tab.run()
    t = app.search_tab.tree
    assert sorted(t.set(i, "variant") for i in t.get_children()) == ["Alpha", "Unlimited"]
    picker = review_tab.SkuPicker(app, "Spinal Crush", "fab", lambda _sku: None)
    assert {picker.t.set(i, "tags") for i in picker.t.get_children()} == {"Alpha", "Unlimited"}
    picker.destroy()


def test_a_suggested_printing_is_named_with_its_edition():
    row = {"sku_id": "x", "suggested_name": "Spinal Crush", "suggested_set": "wtr", "suggested_number": "WTR044",
           "suggested_tags": "", "suggested_edition": "unlimited"}
    assert review_tab._suggestion(row) == "Spinal Crush \u00b7 WTR044 \u00b7 Unlimited"
    row |= {"suggested_name": "Sol Ring", "suggested_set": "cmm", "suggested_number": "217", "suggested_edition": None}
    assert review_tab._suggestion(row) == "Sol Ring \u00b7 CMM #217"


def _beside_a_value(app):
    """What a cell needs beside its text to show it whole: the padding on both sides and 4 px of Tk's own on each."""
    return app.px(12) + 8


def test_a_fitted_column_shows_its_longest_value_whole(app):
    t = app.search_tab.tree
    text = "A VERY LONG SET CODE"
    row = t.insert("", "end", text="A card", values=(text,))
    app.sizers["results"].fit("set")
    assert t.column("set", "width") >= app.f["mono"].measure(text) + _beside_a_value(app)
    t.delete(row)
    app.reset_columns()


def test_the_finish_columns_show_every_finish_whole(app):
    longest = max(FINISHES.values(), key=len)
    for name in ("results", "list"):
        assert app.sizers[name].defaults["finish"] >= app.f["mono_b"].measure(longest) + _beside_a_value(app), name
    # The review screen shows the store's own words.
    assert app.sizers["review"].defaults["finish"] >= app.f["mono"].measure("Rainbow Foil") + _beside_a_value(app)


def test_a_fitted_column_leaves_room_for_the_cell_padding_on_a_4k_screen(app):
    style, was = ttk.Style(app), float(app.tk.call("tk", "scaling"))
    padding = style.configure("Cell", "padding")
    t = app.search_tab.tree
    text = "A VERY LONG SET CODE"
    try:
        app.tk.call("tk", "scaling", 2 * 96 / 72)
        style.configure("Cell", padding=(12, 0))                        # what the window sets up at 200%
        row = t.insert("", "end", text="A card", values=(text,))
        app.sizers["results"].fit("set")
        assert t.column("set", "width") >= app.f["mono"].measure(text) + 24
        t.delete(row)
    finally:
        app.tk.call("tk", "scaling", was)
        style.configure("Cell", padding=padding or (6, 0))
        app.reset_columns()


def test_typed_cards_get_prices_and_go_to_card_list(app, fab_files):
    with db.connect(app.db_path) as con:
        fabcube.load(con, *fab_files)
        con.commit()
    tab = app.scan_tab
    for text in ("wtr044 x2", "44 rf"):                      # a set and number, then the same card in foil by its number alone
        tab.text.set(text)
        tab.look()
        tab.choices.selection_set(str([p.edition for p in tab.found].index("unlimited")))
        tab.add()
    assert tab.text.get() == "" and not tab.found
    rows = [tab.typed.item(r, "values")[:4] for r in tab.typed.get_children()]
    assert rows == [("1", "Spinal Crush", "WTR044", "Rainbow foil"), ("2", "Spinal Crush", "WTR044", "Non-foil")]
    assert tab.total.get().startswith("3 cards") and tab.saved.exists()
    tab.text.set("spinal")                                   # part of a name shows the names, then the printings of the one chosen
    tab.look()
    assert "Spinal Crush" in {p if isinstance(p, str) else p.name for p in tab.found}
    tab.text.set("zzzz")
    tab.look()
    assert "No card found" in tab.help.get()
    tab.to_list()
    assert app.nb.select() == str(app.list_tab)
    assert "Spinal Crush" in app.list_tab.text.get("1.0", "end")
    tab.clear()
    assert not tab.lines and not tab.saved.exists()


def test_the_phone_code_leaves_room_for_the_steps(app, monkeypatch):
    tab = app.scan_tab
    monkeypatch.setattr(tab.server, "allow_phone", lambda on: "http://192.0.2.7:8437/0123456789ab/" if on else None)
    monkeypatch.setattr(tab, "_get_ready", lambda: None)
    app.nb.select(tab)
    app.update()
    tab.toggle_phone()
    app.update()
    panel = tab.phone.master
    assert tab.phone_help.get() == scan_tab.STEPS and not tab.about.winfo_manager()
    assert tab.phone.winfo_y() + tab.phone.winfo_reqheight() <= panel.winfo_height()          # the last step can be read
    assert str(ttk.Style(app).lookup("TEntry", "fieldbackground", ("readonly",))) == th.PANEL_2  # light in Tk's own theme
    tab.toggle_phone()
    assert tab.about.winfo_manager() and not tab.phone.winfo_manager()


def test_a_scanned_batch_opens_in_card_list(app, fab_files, monkeypatch):
    with db.connect(app.db_path) as con:
        fabcube.load(con, *fab_files)
        con.commit()
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    app.scan_tab.open_here()
    assert opened[0].startswith("http://localhost:")
    app.scan_tab.server.price_file()                         # waits for the thread that makes it
    app.scan_tab.server.receive({"cards": [{"game": "fab", "name": "Spinal Crush", "set": "WTR", "number": "WTR044",
                                            "finish": "rainbow", "edition": "unlimited", "variant": "", "qty": 3}]})
    app._drain_queue()
    app.scan_tab.server.stop()
    assert app.nb.select() == str(app.list_tab)
    assert "3 scanned cards" in app.list_tab.info.get() + app.list_tab.source
    assert "rainbow" in app.list_tab.text.get("1.0", "end")
