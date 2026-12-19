"""Tests for the desktop app (pricer.gui). Skipped where Tk cannot open a window (e.g. headless Linux CI)."""

import queue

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
    assert app.nb.index("end") == 3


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
