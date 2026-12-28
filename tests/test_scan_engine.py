"""The recogniser on made-up cards: the right printing by its small print, a question where that cannot be read, and the same
answers in Python and in the page's own code."""

import json

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("PIL")

from pricer import cli, db  # noqa: E402
from pricer.catalog import fabcube, scryfall  # noqa: E402
from pricer.scan import engine, folder, pack  # noqa: E402
from tests import scan_cards  # noqa: E402
from tests.conftest import card  # noqa: E402

# name, set, number and the number that picks the picture: two pairs share a picture and differ only in their small print
CARDS = [("Amber Falcon", "xaa", "12", 1), ("Broken Compass", "xaa", "87", 2), ("Cinder Path", "xaa", "140", 3), ("Cinder Path", "xbb", "233", 3),
         ("Dusk Warden", "xbb", "7", 4), ("Dusk Warden", "xaa", "201", 4), ("Ember Well", "xbb", "56", 5), ("Frost Lantern", "xbb", "301", 6),
         ("Glass Anvil", "xbb", "310", 9), ("Glass Anvil", "xbb", "310p", 9), ("Ivory Tower", "xaa", "77", 11), ("Ivory Tower", "xaa", "77z", 11),
         ("Jade Idol", "xaa", "361", 12), ("Jade Idol", "xaa", "61", 12)]
NAMES = {(s, n): name for name, s, n, _ in CARDS}
PAGE = [("xaa", "12"), ("xaa", "87"), ("xbb", "233"), ("xaa", "201"), ("xbb", "56"), ("xbb", "301")]
# the same Flesh and Blood card in three pitches: one picture, another number, and a strip in another colour
PITCHES = {"XCC001": 1, "XCC002": 2, "XCC003": 3}
# an old card without a number, once with a black border and once with a white one
BORDERS = {"xaa": (18, 18, 20), "xbb": (236, 234, 228)}
# and one that was printed again in paler colours, with nothing else to tell the two apart
PALER = {"xaa": 0, "xbb": 0.35}
# a special foil: its picture in the list has colours that no photo shows
SPECIAL = ("xaa", "61")
# a picture between two cards: how much of Frost Lantern shows through Ember Well, and what that makes of it
BETWEEN = {0.3: "sure", 0.367: "check", 0.44: "unknown"}


def picture(key, mark="•"):
    art = next(art for _, s, n, art in CARDS if (s, n) == key)
    return scan_cards.draw(art, [f"R {int(key[1]):04}", f"{key[0].upper()} {mark} EN"])


def between(share):
    return scan_cards.Image.blend(scan_cards.draw(5, []), scan_cards.draw(6, []), share)


def shiny(seed):
    """A foil under a lamp: yellow light runs into blue across the card and leaves little of its own colours."""
    im = np.asarray(scan_cards.draw(seed, []))
    far = np.add.outer(np.arange(im.shape[0]) / im.shape[0], np.arange(im.shape[1]) / im.shape[1])[..., None] / 2
    return scan_cards.Image.fromarray((im * 0.3 + (np.array([255, 220, 0]) * (1 - far) + np.array([0, 160, 255]) * far) * 0.7).astype(np.uint8))


def tinted(im, colour, share):
    return scan_cards.Image.blend(im, scan_cards.Image.new("RGB", im.size, colour), share)


def paler(s):
    return tinted(scan_cards.draw(10, [], border=BORDERS["xbb"]), (225, 225, 225), PALER[s])


@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    """A database with the made-up cards, the fingerprints of their pictures and its price file."""
    tmp, (arts, known) = tmp_path_factory.mktemp("scan"), pack.pictures()
    (tmp / "cards.json").write_text("[\n" + ",\n".join(json.dumps(card(n, s, k, set_name=f"Test set {s}")) for n, s, k in
                                                [c[:3] for c in CARDS] + [(name, s, n) for name, n in (("Gull Harbour", "300"), ("Hollow Reed", "400")) for s in BORDERS]) + "\n]\n",
                                    encoding="utf-8")
    con = db.connect(tmp / "test.db")
    scryfall.load_cards(con, tmp / "cards.json")
    (tmp / "fab.json").write_text(json.dumps([
        {"unique_id": f"u{i}", "name": "Granite Oath", "pitch": str(i), "printings": [
            {"unique_id": f"p{i}", "id": n, "set_id": "XCC", "edition": "N", "foiling": "S", "rarity": "C", "art_variations": [],
             "image_url": f"https://example.test/{n}.webp"}]} for n, i in PITCHES.items()]), encoding="utf-8")
    (tmp / "sets.json").write_text(json.dumps([{"id": "XCC", "name": "Test set xcc", "printings": []}]), encoding="utf-8")
    fabcube.load(con, tmp / "fab.json", tmp / "sets.json")
    con.commit()
    fresh = {("mtg", s, n): engine.print_of(np.asarray(scan_cards.draw(art, []))) for _, s, n, art in CARDS}
    fresh |= {("fab", "-", n): engine.print_of(np.asarray(scan_cards.draw(7, [], pitch=c))) for n, c in PITCHES.items()}
    fresh |= {("mtg", s, "300"): engine.print_of(np.asarray(scan_cards.draw(8, [], border=c))) for s, c in BORDERS.items()}
    old = {("mtg", s, "300"): (pack.NO_PICTURE, 0, 0, s, s == "xbb", pack.NO_PICTURE) for s in BORDERS}
    first, again = arts + len(fresh), arts + len(fresh) + 1     # the two share the first one's picture, and the second has its own besides
    fresh |= {("mtg", s, "400"): engine.print_of(np.asarray(paler(s))) for s in PALER}
    old |= {("mtg", s, "400"): (first, 0, 0, s, True, own) for s, own in zip(PALER, (pack.NO_PICTURE, again))}
    fresh["special"] = engine.print_of(np.asarray(tinted(scan_cards.draw(12, []), (90, 60, 200), 0.35)))
    shared, own = (arts + list(fresh).index(k) for k in (("mtg", "xaa", "361"), "special"))
    old[("mtg", *SPECIAL)] = (shared, 1, 0, "xaa", False, own)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pack, "pictures", lambda: (arts, known | old))
        yield tmp / "test.db", fresh, pack.build(con, fresh)[0]
    con.close()


@pytest.fixture(scope="module")
def scanner(shelf):
    return engine.scanner(shelf[2])


def said(scanner, cards):
    found = [(scanner.cat.describe(c.options[0].p), c) for c in cards]
    return [((d["set"], d["number"]), c.state, c.row, c.column) for d, c in found]


def test_a_page_is_read_in_order_with_the_right_printings(scanner):
    found = scanner.scan(scan_cards.photo([picture(k) for k in PAGE], 3))
    assert said(scanner, found) == [(k, "sure", i // 3 + 1, i % 3 + 1) for i, k in enumerate(PAGE)]
    assert all(c.foil < 0 for c in found)                       # the dot of a plain card


def test_a_page_upside_down_and_a_foil_star(scanner):
    found = scanner.scan(scan_cards.photo([picture(k, "★") for k in PAGE], 3)[::-1, ::-1])
    assert said(scanner, found) == [(k, "sure", i // 3 + 1, i % 3 + 1) for i, k in enumerate(PAGE)]
    assert all(c.foil > folder.STAR for c in found)


def test_small_print_that_cannot_be_read_is_a_question_not_a_guess(scanner):
    found = scanner.scan(scan_cards.photo([scan_cards.draw(art, []) for art in (1, 3, 4, 6)], 2))
    assert [(scanner.cat.describe(c.options[0].p)["name"], c.state, len(c.options)) for c in found] == [
        ("Amber Falcon", "sure", 1), ("Cinder Path", "check", 2), ("Dusk Warden", "check", 2), ("Frost Lantern", "sure", 1)]


def test_a_name_that_is_only_just_ahead_is_a_question(scanner):
    found = scanner.scan(scan_cards.photo([between(share) for share in BETWEEN], 3))
    assert [(c.state, scanner.cat.describe(c.options[0].p)["name"]) for c in found] == [(state, "Ember Well") for state in BETWEEN.values()]
    assert engine.MAYBE < found[1].lead < engine.LEAD and len(found[2].options) > 1        # too close to call: several names to choose from


def test_a_foil_whose_shine_hides_its_colours_is_named_by_its_lines(scanner, monkeypatch):
    photo = scan_cards.photo([shiny(5)], 1)
    (found,) = scanner.scan(photo)
    assert (found.state, scanner.cat.describe(found.options[0].p)["name"]) == ("check", "Ember Well")
    assert found.lead > engine.SAFE                             # far enough ahead to be sure, had it been named by its colours too
    monkeypatch.setattr(scanner, "in_odd_light", lambda *_: None)
    assert [c.state for c in scanner.scan(photo)] == ["unknown"]


def test_a_mirrored_photo_is_read_like_any_other(scanner):
    """Some front cameras flip the picture."""
    found = scanner.scan(scan_cards.photo([picture(k) for k in PAGE], 3)[:, ::-1])
    assert said(scanner, found) == [(k, "sure", i // 3 + 1, i % 3 + 1) for i, k in enumerate(PAGE)]


def test_the_colour_of_the_strip_tells_the_pitch(scanner):
    found = scanner.scan(scan_cards.photo([scan_cards.draw(7, [], pitch=c) for c in PITCHES.values()], 3))
    assert [scanner.cat.describe(c.options[0].p)["number"] for c in found] == list(PITCHES)
    assert [c.state for c in found] == ["sure"] * 3                 # although nothing is printed on them


def test_a_white_border_tells_an_old_reprint(scanner):
    found = scanner.scan(scan_cards.photo([scan_cards.draw(8, [], border=c) for c in BORDERS.values()], 2))
    assert said(scanner, found) == [((s, "300"), "sure", 1, i) for i, s in enumerate(BORDERS, 1)]


def test_old_printings_in_other_colours_are_a_question_with_the_likelier_one_first(scanner):
    found = scanner.scan(scan_cards.photo([paler(s) for s in PALER], 2))
    assert [(c.state, [scanner.cat.describe(o.p)["set"] for o in c.options]) for c in found] == [("check", ["xaa", "xbb"]), ("check", ["xbb", "xaa"])]


@pytest.mark.parametrize("size, state", [(1, "sure"), (0.7, "check")])
def test_a_card_of_another_size_than_those_around_it_is_a_question(scanner, size, state):
    """Its outline may hold only a part of a card. Small print that is read settles it."""
    found = scanner.scan(scan_cards.photo([picture(k) for k in PAGE[1:]] + [scan_cards.draw(1, [])], 3, sizes={5: size}))
    assert [c.state for c in found] == ["sure"] * 5 + [state]


def test_the_colours_of_a_special_foil_do_not_count_against_its_number(scanner):
    """Even small print that is hard to read says more than they do."""
    (found,) = scanner.scan(scan_cards.photo([scan_cards.draw(12, [])], 1))
    first, other = found.options
    assert (found.state, scanner.cat.numbers[first.p], scanner.cat.numbers[other.p]) == ("check", SPECIAL[1], "361")
    assert scanner.cat.own[first.p] and first.score > other.score


@pytest.mark.parametrize("reads, first", [((-9, -6), "140"), ((-4, 2), "233")])
def test_blurred_small_print_does_not_overrule_the_picture(scanner, monkeypatch, reads, first):
    cat = scanner.cat
    pair = [next(p for p, n in enumerate(cat.numbers) if (cat.describe(p)["set"], n) == key) for key in (("xaa", "140"), ("xbb", "233"))]
    monkeypatch.setattr(scanner, "top", lambda *_: [0] * 6)
    monkeypatch.setattr(scanner.reader, "compare", lambda *_: {p: engine.Fit(r, 0) for p, r in zip(pair, reads)})
    looks = engine.Way(np.zeros((4, 2)), [(cat.picture(p), like) for p, like in zip(pair, (0.8, 0.75))], int(cat.name[pair[0]]), 0.8, 0.3)
    assert cat.numbers[scanner.printing(None, looks)[0][0].p] == first


def test_a_promo_that_repeats_the_number_is_a_question_only_when_its_price_is_another(scanner, monkeypatch):
    cat, (found,) = scanner.cat, scanner.scan(scan_cards.photo([picture(("xbb", "310"))], 1))
    options = [cat.describe(o.p) for o in found.options]
    assert (found.state, [d["number"] for d in options]) == ("sure", ["310", "310p"])
    for price, asked in ((1500, []), (1501, options)):
        low = np.full_like(cat.low, 1000)
        low[cat.first[found.options[1].p]] = price
        monkeypatch.setattr(cat, "low", low)
        assert [d["number"] for d in folder._twins(cat, found.options, [cat.describe(o.p) for o in found.options], "nonfoil")] == \
            [d["number"] for d in asked]


def test_a_printing_that_also_exists_as_a_numbered_copy_is_always_a_question(scanner):
    """Only a number such as 123/500 on its picture tells it from the normal card, and it is worth far more. No store sells one here."""
    cat, (found,) = scanner.cat, scanner.scan(scan_cards.photo([picture(("xaa", "77"))], 1))
    options = [cat.describe(o.p) for o in found.options]
    assert (found.state, [d["number"] for d in options]) == ("sure", ["77", "77z"])
    assert folder._twins(cat, found.options, options, "nonfoil") == options


@pytest.mark.parametrize("key", [("xbb", "310"), ("xaa", "77")])
def test_a_printing_with_the_same_small_print_is_no_reason_to_read_it_again(scanner, monkeypatch, key):
    """A closer look cannot tell the two apart, and can only blur the star of a foil."""
    closer = []
    monkeypatch.setattr(scanner.reader, "closer", lambda *a: closer.append(a) or [])
    (found,) = scanner.scan(scan_cards.photo([picture(key, "★")], 1))
    assert found.foil > folder.STAR and not closer


def test_nothing_on_an_empty_table(scanner):
    assert scanner.scan(scan_cards.photo([], 2)[:900]) == []


@pytest.mark.parametrize("dense, step", [(8, 1), (4.5, 1), (8, -1)])
def test_the_page_gives_the_same_answers(scanner, shelf, tmp_path, dense, step):
    cards = [picture(k, "★") for k in PAGE] + [scan_cards.draw(7, [n], pitch=c) for n, c in PITCHES.items()]
    cards += [scan_cards.draw(8, [], border=c) for c in BORDERS.values()] + [paler(s) for s in PALER] + [scan_cards.draw(1, []), between(0.35), between(0.36), shiny(5)]
    cards += [picture(("xaa", "77"), "★"), scan_cards.draw(12, [])]
    photo = scan_cards.photo(cards, 3, dense=dense, seed=2, sizes={13: 0.7})[:, ::step].copy()             # -1: mirrored
    browser = scan_cards.in_the_browser(photo, shelf[2], tmp_path)
    if browser is None:
        pytest.skip("Node.js is not installed")
    here = scanner.scan(photo)
    assert any(engine.MAYBE < c.lead < engine.LEAD for c in here)                          # the close call is among them
    assert [(c.state, c.row, c.column, [o.p for o in c.options]) for c in here] == \
        [(c["state"], c["row"], c["column"], [o["p"] for o in c["options"]]) for c in browser]
    for mine, its in zip(here, browser):
        assert mine.foil == pytest.approx(its["foil"], abs=0.05) and mine.lead == pytest.approx(its["lead"], abs=0.005)
        assert [o.score for o in mine.options] == pytest.approx([o["score"] for o in its["options"]], abs=0.05)


def test_a_folder_of_photos_becomes_a_list(shelf, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pack, "build", lambda con, fresh=None, build=pack.build: build(con, shelf[1]))
    for name, keys in (("page 10.png", PAGE[3:]), ("page 2.png", PAGE[:3])):
        scan_cards.Image.fromarray(scan_cards.photo([picture(k) for k in keys], 3)).save(tmp_path / name)
    (tmp_path / "notes.txt").write_text("not a photo")
    out = tmp_path / "list.csv"
    assert cli.main(["--db", str(shelf[0]), "scan", str(tmp_path), "--out", str(out), "--condition", "LP"]) == 0
    rows = out.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0] == "Qty,Game,Name,Set,Number,Finish,Edition,Variant,SKU,Condition,Place"
    assert [tuple(r.split(",")[3:5]) for r in rows[1:]] == [(s.upper(), n) for s, n in PAGE]
    assert '"page 2, row 1, pocket 3"' in rows[3] and '"page 10, row 1, pocket 1"' in rows[4]
    assert "6 cards" in capsys.readouterr().out
    assert cli.main(["--db", str(shelf[0]), "list", str(out)]) == 0
