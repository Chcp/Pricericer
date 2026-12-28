"""The scanner's own files, its small web server, the QR code and quick entry. Standard library only."""

import gzip
import http.client
import json
import re
import shutil
import subprocess
import time
import urllib.parse
from pathlib import Path

import pytest

from pricer import cardlist
from pricer.catalog import fabcube, scryfall
from pricer.scan import blob, pack, qr, quick
from pricer.scan.server import HERE, WEB, ScanServer, has_new_addresses

QUICK = json.loads(Path(__file__).with_name("quick_cases.json").read_text(encoding="utf-8"))
NODE = shutil.which("node")


@pytest.fixture
def shop(con, scryfall_file, fab_files):
    """Both catalogues and three stores with prices, one of them a market reference that must not count."""
    scryfall.load_cards(con, scryfall_file)
    fabcube.load(con, *fab_files)
    for site, reference in (("one", 0), ("two", 0), ("usa", 1)):
        con.execute("INSERT INTO site (site_id, name, country, currency, platform, url, gst_included, login_required, is_market_anchor, notes) "
                    "VALUES (?, ?, 'AU', 'AUD', 'shopify', '', 1, 0, ?, '')", (site, site, reference))
    con.execute("INSERT INTO scrape_run (site_id, kind, started_at, finished_at) VALUES ('one', 'sell', '2026-12-20T01:00:00', '2026-12-20T02:00:00')")
    run = con.execute("SELECT MAX(run_id) FROM scrape_run").fetchone()[0]

    def sell(site, sku, price, condition="NM", side="sell", qty=1):
        n = con.execute("INSERT INTO listing (site_id, game, site_key, raw_title, first_seen, last_seen) VALUES (?, ?, ?, 'x', '', '')",
                        (site, sku[:3], f"shopify:{sku}{price}{condition}{side}")).lastrowid
        con.execute("INSERT INTO observation (listing_id, side, condition, language, price, currency, qty, first_seen, last_seen, run_id) "
                    "VALUES (?, ?, ?, 'en', ?, 'AUD', ?, '', '', ?)", (n, side, condition, price, qty, run))
        con.execute("INSERT INTO listing_match (listing_id, sku_id, status, method, confidence, matched_at, matcher_version) "
                    "VALUES (?, ?, 'matched', 'number', 1, '2026-12-20', '4')", (n, sku))

    crush = {(r["edition"], r["finish"]): r["sku_id"] for r in con.execute(
        "SELECT p.edition, k.finish, k.sku_id FROM printing p JOIN sku k USING (printing_id) WHERE p.name = 'Spinal Crush'")}
    plain, foil = crush["unlimited", "standard"], crush["unlimited", "rainbow"]
    sell("one", plain, 12.5)
    sell("one", plain, 3, "LP")                                 # a store with a near mint copy counts with that one
    sell("two", plain, 9.95)
    sell("two", foil, 40, qty=0)                                # sold out
    sell("usa", plain, 1)                                       # a reference, not a store
    sell("one", plain, 5, side="buy_cash")
    sell("two", foil, 60, "MP")
    con.commit()
    return con


def rows(data):
    """The printings of a price file with the prices of each finish."""
    head, col = blob.load(data)
    out, at = {}, 0
    for p, number in enumerate(col["number"]):
        s = head["sets"][col["set"][p]]
        prices = {}
        for i, finish in enumerate(pack.FINISHES):
            if col["finishes"][p] >> i & 1:
                prices[finish] = tuple(col[k][at] for k in ("low", "next", "bid", "stores"))
                at += 1
        out[s["code"], number, head["editions"][col["edition"][p]], head["variants"][col["variant"][p]]] = col["names"][col["name"][p]], prices
    return head, out


def test_columns_survive_the_file():
    from array import array

    head, col = blob.load(blob.dump({"a": "é"}, {"n": array("H", [1, 65535, 3]), "t": ["Lim-Dûl", "", "x"], "f": array("f", [0.5])}))
    assert head["a"] == "é" and list(col["n"]) == [1, 65535, 3] and col["t"] == ["Lim-Dûl", "", "x"] and list(col["f"]) == [0.5]
    with pytest.raises(ValueError):
        blob.load(b"nonsense")


def test_price_file_merges_finishes_and_follows_the_price_rules(shop):
    head, found = rows(pack.build(shop)[0])
    name, prices = found["WTR", "WTR044", "unlimited", ""]
    assert name == "Spinal Crush" and head["prices"] == "2026-12-20"
    assert prices == {"standard": (995, 1250, 500, 2), "rainbow": (6000, 0, 0, 1)}
    assert found["WTR", "WTR044", "alpha", ""][1] == {"standard": (0, 0, 0, 0)}
    assert len(found) == sum(1 for _ in pack._printings(shop))


def test_price_file_knows_the_pitch(shop):
    head, col = blob.load(pack.build(shop)[0])
    colours = {(col["names"][n], head["colours"][c]) for n, c in zip(col["name"], col["top"])}
    assert {("Spinal Crush", "red"), ("Truce", "blue"), ("Briar, Warden of Thorns", ""), ("Cavern of Souls", "")} <= colours


def test_a_new_layout_of_the_price_file_gets_a_new_number(shop):
    """Pricer keeps the file between starts. With the old number the page would be given a file that it cannot read."""
    head, _ = blob.load(pack.build(shop)[0])
    assert (head["version"], " ".join(head["arrays"])) == (
        4, "names number fresh name set art line finishes edition variant rarity top total code low next bid stores owner owned")


def test_price_file_is_made_again_only_when_something_changed(shop, monkeypatch):
    before = pack.stamp(shop)
    assert pack.stamp(shop) == before
    shop.execute("INSERT INTO scrape_run (site_id, kind, started_at, finished_at) VALUES ('two', 'sell', '2026-12-27', '2026-12-27')")
    after = pack.stamp(shop)
    assert after != before and pack.stamp(shop, 3) != after
    monkeypatch.setattr(pack, "_picture_file", lambda: b"the pictures of the next version")          # other fingerprints, other numbers for them
    assert pack.stamp(shop) != after


def test_pictures_file_is_whole():
    arts, known = pack.pictures()
    used = [a for shared, *_, own in known.values() for a in (shared, own)]
    assert len(known) > 100_000 and max(used) == arts - 1 and set(range(arts)) <= set(used)
    owned = [own for *_, own in known.values() if own >= 0]
    assert len(owned) == len(set(owned)) > 2000
    head, col = blob.load((Path(pack.__file__).parent / "data" / "prints.bin").read_bytes())
    assert len(col["prints"]) == arts * 64


def test_printings_share_a_picture_only_if_they_look_the_same():
    """The normal Glorious Gale was once held against the front card of a theme pack with the same art, and stayed nameless."""
    _, known = pack.pictures()
    gale, front, flats, reprint, old_frame = (known["mtg", s, n][0] for s, n in (
        ("ltr", "51"), ("fltr", "2"), ("mh2", "248"), ("mm3", "239"), ("mh2", "437")))
    assert gale != front and flats == reprint != old_frame


def add_new_card(con):
    """A card that came out after this version of Pricer: its picture is known to the catalogue but not to the scanner."""
    con.execute("UPDATE printing SET collector_number = '99999', image_url = 'https://cards.scryfall.io/normal/front/x.jpg' WHERE set_code = 'afr'")
    con.commit()


def test_new_cards_are_asked_for_once(shop, tmp_path):
    add_new_card(shop)
    key = "mtg", "afr", "99999"
    assert pack.build(shop)[1] == {key: "https://cards.scryfall.io/normal/front/x.jpg"}
    pack.add_fresh(tmp_path / "p.tsv", {key: bytes(range(64))})
    assert pack.load_fresh(tmp_path / "p.tsv") == {key: bytes(range(64))}
    data, unseen = pack.build(shop, pack.load_fresh(tmp_path / "p.tsv"))
    head, col = blob.load(data)
    p = col["number"].index("99999")
    assert not unseen and col["art"][p] == pack.pictures()[0] == head["arts"] - 1 and bytes(b & 255 for b in col["fresh"]) == bytes(range(64))


# ---- the server

@pytest.fixture
def server(shop, tmp_path, monkeypatch):
    monkeypatch.setenv("PRICER_HOME", str(tmp_path / "home"))
    got = []
    s = ScanServer(tmp_path / "test.db", lambda text, what: got.append((text, what)))
    s.got = got
    s.base = urllib.parse.urlsplit(s.start())
    yield s
    s.stop()


def ask(server, path, method="GET", body=None, secret=True, **headers):
    c = http.client.HTTPConnection(server.base.hostname, server.base.port, timeout=20)
    c.request(method, (server.base.path if secret else "/") + path, body, headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


def test_page_needs_the_secret_address(server):
    r, body = ask(server, "")
    assert r.status == 200 and b"<title>" in body and r.getheader("Content-Type").startswith("text/html")
    assert "script-src 'self'" in r.getheader("Content-Security-Policy") and r.getheader("X-Content-Type-Options") == "nosniff"
    assert ask(server, "", secret=False)[0].status == 404
    assert ask(server, "api/pack", secret=False)[0].status == 404
    for path in ("../server.py", "..%2fserver.py", "nothing.js", "data/pictures.tsv.gz"):
        assert ask(server, path)[0].status == 404


def test_localhost_answers_at_once(server):
    """Windows looks for "localhost" at ::1 first, and keeps trying for two seconds if nobody is there."""
    start = time.perf_counter()
    assert server.base.hostname == "localhost" and ask(server, "")[0].status == 200
    assert time.perf_counter() - start < 1
    assert tuple(server._servers) == (HERE if has_new_addresses() else HERE[:1])
    assert {s.server_address[1] for s in server._servers.values()} == {server.base.port}
    assert server.phone_seen is None                            # that was this PC, at either address


def test_a_second_pricer_takes_the_next_port(server):
    second = ScanServer(server.db_path, print)
    try:
        assert urllib.parse.urlsplit(second.start()).port not in (server.base.port, 0)
        assert ask(server, "")[0].status == 200
    finally:
        second.stop()


def test_phone_keeps_its_address_when_let_in_again(server, monkeypatch):
    """A browser keeps its saved cards per address, so the port must not move."""
    monkeypatch.setattr("pricer.scan.server.lan_address", lambda: "127.0.0.2")
    first = server.allow_phone(True)
    assert first.startswith("http://127.0.0.2:") and first.endswith(f"/{server.secret}/")
    assert server.allow_phone(False) is None and server.allow_phone(True) == first
    monkeypatch.setattr("pricer.scan.server.lan_address", lambda: None)
    assert server.allow_phone(True) is None                     # offline


def test_every_file_the_page_names_is_served(server):
    named = set()
    for f in WEB.iterdir():
        if f.name.endswith((".html", ".js", ".css")):
            named |= set(re.findall(r"""(?:from |import\(|src=|href=|new Worker\()"\.?/?([\w.-]+\.(?:js|css|svg))\"""", f.read_text(encoding="utf-8")))
    assert {"app.js", "worker.js", "style.css"} <= named
    for name in named | {"kernels.wasm"}:
        assert ask(server, name)[0].status == 200, name
    kinds = {"app.js": "text/javascript", "kernels.wasm": "application/wasm", "style.css": "text/css"}
    assert all(ask(server, n)[0].getheader("Content-Type").startswith(k) for n, k in kinds.items())


def test_price_file_is_served_once_and_kept(server, shop):
    r, body = ask(server, "api/pack")
    assert r.status == 200 and r.getheader("Content-Encoding") == "gzip"
    assert rows(gzip.decompress(body))[1]["WTR", "WTR044", "unlimited", ""][1]["standard"][0] == 995
    again, none = ask(server, "api/pack", If_None_Match="x", **{"If-None-Match": r.getheader("ETag")})
    assert again.status == 304 and none == b""
    later = ScanServer(server.db_path, print)                   # the next start of Pricer finds the file on disk
    later.price_file()
    assert later._pack[1] == body


def test_a_batch_arrives_in_card_list_with_its_skus(server, shop):
    card = {"game": "fab", "name": "Spinal Crush", "set": "WTR", "number": "WTR044", "edition": "unlimited", "variant": "", "finish": "standard",
            "qty": 2, "condition": "LP", "place": "Photo 1, row 1, pocket 1"}
    r, body = ask(server, "api/send", "POST", json.dumps({"mode": "sell", "cards": [card, {**card, "number": "WTR999"}]}), **{"Content-Type": "application/json"})
    assert r.status == 200 and json.loads(body) == {"lost": ["Spinal Crush WTR999"]}
    text, what = server.got[0]
    assert what == "2 scanned cards"
    line, = cardlist.price_list(shop, cardlist.parse(text))
    assert line.item.qty == 2 and line.ask.price == 9.95


def test_only_a_json_list_is_taken(server):
    assert ask(server, "api/send", "POST", "cards=1", **{"Content-Type": "application/x-www-form-urlencoded"})[0].status == 400
    assert ask(server, "api/send", "POST", "{}", **{"Content-Type": "application/json"})[0].status == 400
    assert ask(server, "api/send", "POST", "{}", secret=False, **{"Content-Type": "application/json"})[0].status == 404
    assert not server.got


def test_fingerprints_from_the_page_are_kept(server, shop):
    add_new_card(shop)
    card = "mtg afr 99999"
    assert json.loads(ask(server, "api/unseen")[1]) == [card]
    sent = json.dumps({card: list(range(-32, 32)), "mtg afr 1": [0] * 64})                     # nobody asked for the second one
    ask(server, "api/prints", "POST", sent, **{"Content-Type": "application/json"})
    assert json.loads(ask(server, "api/unseen")[1]) == []
    assert list(pack.load_fresh(server.fresh_path)) == [("mtg", "afr", "99999")]


# ---- the QR code

GOLDEN = """\
#######...#.#.###..#..#######
#.....#.#.#....#.##...#.....#
#.###.#.....#..#....#.#.###.#
#.###.#.###.##..###.#.#.###.#
#.###.#..#...#.....#..#.###.#
#.....#.##.#####.#....#.....#
#######.#.#.#.#.#.#.#.#######
.........###..#..............
#####.####.#.....#####.#.#.#.
##.##.....#.##..####..#.#...#
..#...##..#..#####.....##....
....##.##...##.....#.##.#..#.
..#.####.##.#.########.#.##..
.....#..#......###.#..#.#.#.#
.##..###.#.##..#..#..##...#..
...##..#.###..###.#..#.#...#.
..#...###.##...#....##....#..
#......##...###.#.##.##.###.#
#.########...######...#..##..
#.##.....##.##..#..#.##.#..#.
#.##..###...#.####..#####.###
........#.......#.###...#####
#######.#####..#.#.##.#.###..
#.....#...##..###...#...#..##
#.###.#.#..#...#.##.#######..
#.###.#.###.###.#...##.#...##
#.###.#.#.#..########.#.##.#.
#.....#.#...##.##...##.##..#.
#######.#...#.#..##......##..
"""


def test_qr_code():
    """The same code as the Python library "qrcode" makes for this address."""
    code = qr.matrix("http://192.168.1.20:8437/8Cg3-dwdSj8P/")
    assert ["".join("#" if v else "." for v in row) for row in code] == GOLDEN.splitlines()
    with pytest.raises(ValueError):
        qr.matrix("x" * 200)


# ---- the batch

@pytest.mark.skipif(not NODE, reason="Node.js is not installed")
def test_the_rules_of_a_batch_on_the_page():
    run = subprocess.run([NODE, str(Path(__file__).with_name("scan_batch.mjs")), str(Path(quick.__file__).parent / "web")],
                         capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr


# ---- quick entry

@pytest.mark.parametrize("case", QUICK["cases"], ids=lambda c: c["text"] or "nothing")
def test_quick_entry(case):
    known = {(g, s) for g, sets in QUICK["sets"].items() for s in sets}
    last = case.get("last") and (case["last"]["game"], case["last"]["set"])
    e = quick.parse(case["text"], lambda game, s: (game, s.lower()) in known, last)
    assert {k: v for k, v in vars(e).items() if v or k == "name" and not e.number} == case["is"]


@pytest.mark.skipif(not NODE, reason="Node.js is not installed")
def test_quick_entry_on_the_page_is_the_same():
    code = f"""const {{ parse }} = await import({json.dumps((Path(quick.__file__).parent / "web" / "quick.js").as_uri())});
        const q = {json.dumps(QUICK)}, known = (g, s) => q.sets[g].includes(s.toLowerCase());
        console.log(JSON.stringify(q.cases.map((c) => parse(c.text, known, c.last ?? null))));"""
    run = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [c["is"] for c in QUICK["cases"]]


def test_quick_entry_finds_printings_and_names(shop):
    finder = quick.Finder(shop)
    found, names = finder.look(shop, finder.parse("wtr044 rf x2"))
    assert [(p.edition, sorted(p.skus)) for p in found] == [("alpha", ["standard"]), ("unlimited", ["rainbow", "standard"])] and not names
    assert found[0].title == "Spinal Crush (red)"
    item = found[1].item(finder.parse("wtr044 rf x2"))
    assert (item.qty, item.finish, item.sku) == (2, "rainbow", found[1].skus["rainbow"])
    assert found[0].item(finder.parse("wtr044 rf")).finish == "standard"          # there is no foil of that edition
    assert [p.number for p in finder.look(shop, finder.parse("trk 270"))[0]] == ["270"]
    assert finder.look(shop, finder.parse("270", ("mtg", "trk")))[0][0].name == "Breeding Pool"
    assert finder.look(shop, finder.parse("watery"))[0][0].name == "Watery Grave"
    printings, names = finder.look(shop, finder.parse("c"))
    assert not printings and not names
    assert finder.look(shop, finder.parse("ca"))[1][:2] == ["Cavern of Souls", "Captain Kathryn Janeway"]
