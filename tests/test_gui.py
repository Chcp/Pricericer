"""Tests for the desktop app (pricer.gui). Skipped where Tk cannot open a window (e.g. headless Linux CI)."""

import gc
import queue
import time

import pytest

tk = pytest.importorskip("tkinter")

from pricer import db, gui  # noqa: E402
from pricer.catalog import fabcube  # noqa: E402


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """One window for the module: creating many Tk roots in one process is unreliable on Windows."""
    tmp = tmp_path_factory.mktemp("gui")
    mp = pytest.MonkeyPatch()
    mp.setenv("PRICER_HOME", str(tmp / "home"))
    mp.setenv("PRICER_WORKSPACE", str(tmp / "ws"))
    mp.setattr(gui.messagebox, "showinfo", lambda *a, **k: None)
    mp.setattr(gui.messagebox, "showerror", lambda *a, **k: None)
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
    assert gui._guess_name("Glen Elendra Archmage (Borderless 115)") == "Glen Elendra Archmage"
    assert gui._guess_name("Truce [Rainbow Foil] (ROS219)") == "Truce"
    assert gui._guess_name("") == ""


def test_workspace_honours_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICER_WORKSPACE", str(tmp_path / "w"))
    ws = gui.workspace()
    assert ws == tmp_path / "w"
    assert (ws / "inputs").is_dir() and (ws / "reports").is_dir()


def test_documents_dir_exists():
    assert gui.documents_dir().name  # resolves to some folder on every platform


def test_sku_lookup_and_counts(con, fab_files):
    fabcube.load(con, *fab_files)
    con.commit()
    rows = gui.sku_lookup(con, "truce", "fab")
    assert rows and all(r["name"] == "Truce" for r in rows)
    assert gui.sku_lookup(con, "   ") == []
    c = gui.db_counts(con)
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
    app.search_var.set("jace")
    app.do_search()
    assert "No matches" in app.search_info.get()
    assert app.nb.index("end") == 4


def test_rematch_job_finishes(app):
    app._job("rematch", {k: "" for k, *_ in gui.SOURCES})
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
    assert gui.load_settings()["scale"] == 1.5          # remembered for next launch
    app.set_ui_scale(9)                                  # clamped to the maximum
    assert app.scale == gui.th.MAX_SCALE
    app.toggle_scale_bar(True)
    assert app.scale_bar.winfo_manager() == "pack" and gui.load_settings()["show_scale_bar"] is True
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
    t = app.search_tree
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
    assert gui.load_settings()["columns"]["search"] == widths                       # and for the next launch

    again = gui.ttk.Treeview(app, columns=t["columns"], show="headings")
    assert gui.ColumnSizer(again, "search", gui.load_settings(), app.f, flex=("card",)).widths() == widths
    again.destroy()

    app.reset_columns()
    assert "columns" not in gui.load_settings()
    assert app.sizers["search"].widths()["tags"] == app.sizers["search"].defaults["tags"]


def test_double_click_fits_column_to_contents(app):
    t = app.search_tree
    row = t.insert("", "end", values=("A very long card name that does not fit the default column width at all", "SLD"))
    app.sizers["search"].fit("card")
    assert t.column("card", "width") >= app.f["mono"].measure(t.set(row, "card"))
    app.sizers["search"].fit("set")
    assert t.column("set", "width") < 100
    t.delete(row)
    app.reset_columns()


def test_bad_saved_widths_are_ignored(app):
    t = gui.ttk.Treeview(app, columns=("card", "set"), show="headings")
    for bad in ([], {"search": 3}, {"search": {"gone": 90, "set": "wide"}}):
        assert gui.ColumnSizer(t, "search", {"columns": bad}, app.f).custom is False
    t.destroy()


def test_store_prices_reach_the_price_board(app, monkeypatch):
    """The board shows the store's name, its price, and which one is lowest; the feed tab has the store update."""
    offers = {"ronin": {"sell": (8.0, None, "AUD")}, "area52": {"sell": (6.0, None, "AUD")}, "guf": {"sell": (5.0, None, "AUD")}}
    row = {"sku_id": "x", "game": "mtg", "name": "Skullclamp", "set": "DST", "number": "140", "tags": "", "finish": "nonfoil",
           "multiverse": "", "sites": offers, "conditions": {"ronin": "NM", "area52": "NM", "guf": "ANY"},
           "site_names": {"ronin": "Ronin Games", "area52": "Area 52", "guf": "Guf"}}
    monkeypatch.setattr("pricer.search.search", lambda *a, **k: [row])
    app.search_var.set("skullclamp")
    app.do_search()
    t = app.search_tree
    assert [(t.set(i, "site"), t.set(i, "sell")) for i in t.get_children()] == \
        [("GUF", "5.00  ungraded"), ("AREA 52", "6.00  LOWEST"), ("RONIN GAMES", "8.00")]
    assert "low" in t.item(t.get_children()[1], "tags")
    assert app.stores_info.get() == "Not collected yet"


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
    app.price_card_list()
    assert "Paste a list" in app.list_info.get()
    app.list_text.insert("1.0", "3x Truce (blue) (ROS219)\n1x Not A Card (red)")
    app.price_card_list()
    _pump(app, lambda: app.priced)
    t = app.list_tree
    rows = [(t.set(i, "qty"), t.set(i, "card"), t.set(i, "num"), t.set(i, "note")) for i in t.get_children()]
    assert rows == [("3", "Truce", "ROS219", ""), ("1", "1x Not A Card (red)", "", "not recognised")]
    assert "read as a FaB deck list" in app.list_summary.get("1.0", "end")
    app.copy_card_list()
    assert app.clipboard_get().startswith("Qty\tGame\tName")
    out = tmp_path / "priced.csv"
    monkeypatch.setattr(gui.filedialog, "asksaveasfilename", lambda **k: str(out))
    app.save_card_list()
    assert "Truce" in out.read_text(encoding="utf-8-sig")
    monkeypatch.setattr("pricer.cardlist.price_list", lambda *a: 1 / 0)
    app.price_card_list()
    _pump(app, lambda: "not priced" in app.list_info.get())
    assert str(app.list_button["state"]) == "normal"
    app.clear_card_list()
    assert app.priced == [] and "MOXFIELD" in app.list_summary.get("1.0", "end")
