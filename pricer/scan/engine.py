"""The scanner in Python, for whole folders of photos and for tests: `pricer scan PHOTO ... --out list.csv`.

It reads the same files, takes the same steps and gives the same answers as the scan page (web/scanner.js, web/reader.js,
web/vision.js and web/nets.js, which say why each step is there). It needs numpy and Pillow: pip install "pricer[scan]".
Pricer.exe does without it, because the page does the same work in the browser.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from pricer.scan import blob
from pricer.scan.pack import FINISHES, RARITIES

LONGEST = 4096                                                 # more pixels than this read no better and cost memory

# --------------------------------------------------------------------------- pictures (web/vision.js)


def open_photo(path: Path | str) -> np.ndarray:
    """A photo as rows of red, green and blue bytes, the right way up."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((LONGEST, LONGEST), Image.Resampling.BILINEAR)
        return np.asarray(im)


def levels(photo: np.ndarray) -> list[np.ndarray]:
    """The photo and its halves (mean of 2 x 2), until the longest side is 260 or less."""
    out = [photo]
    while max(out[-1].shape[:2]) > 260:
        a = out[-1][:out[-1].shape[0] // 2 * 2, :out[-1].shape[1] // 2 * 2].astype(np.uint16)
        out.append(((a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2] + 2) >> 2).astype(np.uint8))
    return out


def from_unit(q) -> np.ndarray:
    """Homography that takes the unit square to four corners: top left, top right, bottom right, bottom left."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = q
    sx, sy, dx1, dx2, dy1, dy2 = x0 - x1 + x2 - x3, y0 - y1 + y2 - y3, x1 - x2, x3 - x2, y1 - y2, y3 - y2
    d = dx1 * dy2 - dx2 * dy1
    g, h = (sx * dy2 - dx2 * sy) / d, (dx1 * sy - sx * dy1) / d
    return np.array([[x1 - x0 + g * x1, x3 - x0 + h * x3, x0], [y1 - y0 + g * y1, y3 - y0 + h * y3, y0], [g, h, 1.0]])


def through(m: np.ndarray, uv) -> np.ndarray:
    p = np.asarray(uv, float) @ m[:, :2].T + m[:, 2]
    return p[..., :2] / p[..., 2:]


def cut(pics: list[np.ndarray], q, w: int, h: int, part=(0, 0, 1, 1), grey: bool = False) -> np.ndarray:
    """w x h pixels of a slanted card (or a part of it, in shares of the card): red, green and blue planes, or one grey one."""
    m, (u0, v0, u1, v1) = from_unit(q), part
    a, b = through(m, [(u0, (v0 + v1) / 2), (u1, (v0 + v1) / 2)])
    n = min(len(pics) - 1, max(0, math.floor(math.log2(max(math.hypot(*(b - a)) / w, 1)) + 0.5)))
    u, v = u0 + (u1 - u0) * (np.arange(w) + 0.5) / w, (v0 + (v1 - v0) * (np.arange(h) + 0.5) / h)[:, None]
    pic, k = pics[n], 1 / (1 << n)
    z = k / (m[2, 0] * u + m[2, 1] * v + 1)
    x = ((m[0, 0] * u + m[0, 1] * v + m[0, 2]) * z - 0.5).clip(0, pic.shape[1] - 1)
    y = ((m[1, 0] * u + m[1, 1] * v + m[1, 2]) * z - 0.5).clip(0, pic.shape[0] - 1)
    i, j = x.astype(np.int32), y.astype(np.int32)
    r, s = np.minimum(i + 1, pic.shape[1] - 1), np.minimum(j + 1, pic.shape[0] - 1)
    fx, fy = (x - i).astype(np.float32)[..., None], (y - j).astype(np.float32)[..., None]
    out = ((pic[j, i] * (1 - fx) + pic[j, r] * fx) * (1 - fy) + (pic[s, i] * (1 - fx) + pic[s, r] * fx) * fy).astype(np.float32)
    return out @ np.array([0.299, 0.587, 0.114], np.float32) if grey else out.transpose(2, 0, 1)


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Mean over a (2r + 1) square, with the edge pixels repeated beyond the edge."""
    for axis in (0, 1):
        wide = np.pad(a, [(r + 1, r) if i == axis else (0, 0) for i in (0, 1)], "edge").astype(np.float64)
        wide[(slice(None),) * axis + (0,)] = 0
        total = np.cumsum(wide, axis)
        n = a.shape[axis]
        a = (np.take(total, np.arange(n) + 2 * r + 1, axis) - np.take(total, np.arange(n), axis)) / (2 * r + 1)
    return a


def describe_picture(c: np.ndarray) -> np.ndarray:
    """720 numbers that describe an 80 x 112 picture of a card whatever the light: 560 for light and dark, 160 for colour."""
    y = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    mean, square = _box(y, 14), _box(y * y, 14)
    light = ((y - mean) / (np.sqrt(np.maximum(square - mean * mean, 0)) + 8)).clip(-2.5, 2.5)
    lum, red, blue = (a.reshape(8, 14, 10, 8).mean((1, 3)).ravel() for a in (y, c[0] - y, c[2] - y))
    red, blue = red / (lum + 24), blue / (lum + 24)
    colours = (((a - a.mean()) * 4).clip(-2.5, 2.5) for a in (red, blue))
    return np.concatenate([light.reshape(28, 4, 20, 4).mean((1, 3)).ravel(), *colours])


# --------------------------------------------------------------------------- the small recognisers (web/nets.js)


class Nets:
    """Which places in a photo hold a card, where its corners are, and what its small print says."""

    def __init__(self, data: bytes) -> None:
        self.head, columns = blob.load(data)
        self.layers = {name: [self._layer(a, columns) for a in net["layers"]] for name, net in self.head["nets"].items()}

    @staticmethod
    def _layer(layer: dict, columns: dict) -> dict:
        whole = np.frombuffer(columns[layer["w"]], np.int8).reshape(layer["o"], -1).astype(np.float32)
        scale, bias = (np.frombuffer(columns[layer[k]], np.float32) for k in ("k", "b"))
        return {**layer, "weights": whole * scale[:, None], "bias": bias[:, None]}

    def run(self, name: str, x: np.ndarray) -> np.ndarray:
        """x: channels, rows, columns."""
        kept = x
        for layer in self.layers[name]:
            if layer.get("keep"):
                kept = x
            x = (layer["weights"] @ x.reshape(-1, 1) + layer["bias"])[..., None] if layer["t"] == "fc" else self._window(layer, x)
            if layer.get("a"):
                np.maximum(x, 0, out=x)
            if layer.get("r"):
                x += kept
        return x

    @staticmethod
    def _window(layer: dict, x: np.ndarray) -> np.ndarray:
        (p, q), (sy, sx), (dy, dx), kh, kw = (layer[k] for k in "psdhv")
        if p or q:
            x = np.pad(x, ((0, 0), (p, p), (q, q)))
        c, high, wide = x.shape
        h, w = (high - (kh - 1) * dy - 1) // sy + 1, (wide - (kw - 1) * dx - 1) // sx + 1
        places = [x[:, v * dy:v * dy + (h - 1) * sy + 1:sy, u * dx:u * dx + (w - 1) * sx + 1:sx]
                  for v in range(kh) for u in range(kw)]
        if layer["g"]:                                              # every channel by itself
            out = np.zeros((c, h, w), np.float32)
            for i, a in enumerate(places):
                out += a * layer["weights"][:, i, None, None]
            return out + layer["bias"][:, None]
        a = x if len(places) == 1 and (sy, sx) == (1, 1) else np.stack(places, 1)
        return (layer["weights"] @ a.reshape(-1, h * w) + layer["bias"]).reshape(layer["o"], h, w)


# --------------------------------------------------------------------------- the catalogue (web/data.js)


class Catalogue:
    """The price file of pack.build()."""

    def __init__(self, data: bytes) -> None:
        self.head, col = blob.load(data)
        kinds = {"B": np.uint8, "H": np.uint16, "I": np.uint32, "i": np.int32, "b": np.int8}
        num = {k: np.frombuffer(v, kinds[v.format]) for k, v in col.items() if isinstance(v, memoryview)}
        self.names, self.numbers = col["names"], col["number"]
        self.name, self.set, self.line, self.total, self.code, self.edition, self.variant, self.rarity, self.top, \
            self.finishes = (num[k] for k in ("name", "set", "line", "total", "code", "edition", "variant", "rarity", "top",
                                              "finishes"))
        self.low, self.stores, self.fresh = num["low"], num["stores"], num["fresh"]
        self.first = np.concatenate([[0], np.cumsum(np.unpackbits(self.finishes[:, None], axis=1).sum(1, dtype=np.int64))])
        order = np.argsort(num["art"], kind="stable")
        self._order, self._starts = order, np.searchsorted(num["art"][order], np.arange(self.head["arts"] + 1))
        self.art, self.own = num["art"], dict(zip(num["owner"].tolist(), num["owned"].tolist()))      # see web/data.js
        self._owner = {a: p for p, a in self.own.items()}

    def of_art(self, a: int) -> list[int]:
        """The printings that share a picture, or that look like the one printing it shows."""
        if a in self._owner:
            a = self.art[self._owner[a]]
        return self._order[self._starts[a]:self._starts[a + 1]].tolist()

    def picture(self, p: int) -> int:
        """The picture closest to a printing: its own, or the one it shares."""
        return self.own.get(p, int(self.art[p]))

    def sellers(self, p: int) -> int:
        """How many stores sell a printing, in the finish most of them sell."""
        return int(self.stores[self.first[p]:self.first[p + 1]].max(initial=0))

    def small_print(self, p: int) -> tuple[int, str, int]:
        """What the small print of a printing says. A stamped promo or a reprint from The List says the same as the original."""
        return int(self.code[p]), re.sub(r"^.*-", "", re.sub(r"[psz★†]+$", "", self.numbers[p])), int(self.edition[p])

    def describe(self, p: int) -> dict:
        s = self.head["sets"][self.set[p]]
        names = [f for i, f in enumerate(FINISHES) if self.finishes[p] >> i & 1]
        return {"game": s["game"], "name": self.names[self.name[p]], "set": s["code"], "set_name": s["name"],
                "number": self.numbers[p], "edition": self.head["editions"][self.edition[p]],
                "variant": self.head["variants"][self.variant[p]], "finishes": names,
                "low": dict(zip(names, self.low[self.first[p]:self.first[p + 1]].tolist()))}


# --------------------------------------------------------------------------- the small print (web/reader.js)

WIDE, HIGH, DENSE, TALL = 63, 88, 12.3, 2.6
SEEN, TILT, STOP, FAR = 1.2, 0.011, 1.5, 5
PLACES = {1: (0.9509, 0.005, 0.43, 3.2), 2: (0.9555, 0.03, 0.71, 2.4), 3: (0.9375, 0.15, 0.79, 2.4), 4: (0.957, 0.005, 0.71, 2.4)}


@dataclass
class Strip:
    d: np.ndarray                                               # steps x letters: how much less likely each is than the likeliest
    off: float
    sure: float


@dataclass
class Fit:
    score: float
    foil: float


class Reader:
    def __init__(self, nets: Nets) -> None:
        self.nets = nets
        self.letters = {c: i + 1 for i, c in enumerate(nets.head["nets"]["reader"]["chars"])}      # 0 is "no letter here"

    def look(self, pics, q, place, off: float, tilt: float) -> Strip:
        y0, x0, x1, _ = place
        w, y, half = math.floor((x1 - x0) * WIDE * DENSE / 4 + 0.5) * 4, y0 + off / HIGH, TALL / 2 / HIGH
        a = cut(pics, _turned(q, tilt), w, 32, (x0, y - half, x1, y + half), grey=True)
        a = (a - a.mean()) / (a.std() + 4)
        o = self.nets.run("reader", a[None])[:, 0].T
        at, d = o.argmax(1), o - o.max(1, keepdims=True)
        return Strip(d, off, float((1 / np.exp(d).sum(1) - 0.5)[at > 0].sum()))

    def strips(self, pics, q, kind: int) -> list[Strip]:
        n = math.floor(PLACES[kind][3] / 0.9 + 0.5)
        return [self.look(pics, q, PLACES[kind], i * 0.9, 0) for i in range(-n, n + 1)]

    def closer(self, pics, q, kind: int, strips: list[Strip]) -> list[Strip]:
        best = sorted((s for s in strips if s.sure > SEEN), key=lambda s: -s.sure)[:2]
        return [self.look(pics, q, PLACES[kind], s.off + by, tilt)
                for s in best for by, tilt in ((0, -TILT), (0, TILT), (-0.45, 0), (0.45, 0))]

    def best(self, strips: list[Strip], texts: list[str]) -> dict[str, float]:
        """For every text its best fit on any strip, all worked out side by side: 0 if it was read letter for letter."""
        n = np.array([len(t) for t in texts])
        ids = np.zeros((len(texts), n.max()), np.intp)
        for i, t in enumerate(texts):
            ids[i, :len(t)] = [self.letters.get(c, 0) for c in t]
        d = np.stack([s.d for s in strips])                                                         # strips, steps, letters
        letter = d[:, :, ids].transpose(1, 0, 2, 3)                                                 # steps, strips, texts, places
        inside = np.full(letter.shape[1:], -1e9, np.float32)
        after, best, last = inside.copy(), np.full((len(strips), len(texts)), -1e9, np.float32), np.arange(len(texts))
        fresh = np.concatenate([np.ones((len(texts), 1), bool), ids[:, 1:] != ids[:, :-1]], 1)
        for step, none in zip(letter, d[:, :, 0].T):
            from_left = np.maximum(after[..., :-1], np.where(fresh[:, 1:], inside[..., :-1], -1e9))
            now = np.maximum(inside, 0)
            now[..., 1:] = np.maximum(inside[..., 1:], from_left)
            after = np.maximum(inside, after) + none[:, None, None]
            inside = now + step
            np.maximum(best, inside[:, last, n - 1], out=best)
        return dict(zip(texts, (best.max(0) + 0.4 * n).tolist()))

    def compare(self, pics, q, cat: Catalogue, printings: list[int], least: float = 0) -> dict[int, Fit | None]:
        lines = dict.fromkeys(int(cat.line[p]) for p in printings)
        kinds = {kind: self.strips(pics, q, kind) for kind in lines if kind in PLACES}
        if least and not any(s.sure >= least for strips in kinds.values() for s in strips):
            return {}
        first = self.fits(kinds, cat, printings)
        if _settled(cat, first):
            return first
        more = {kind: self.closer(pics, q, kind, strips) for kind, strips in kinds.items()}
        return self.fits({k: s + more[k] for k, s in kinds.items()}, cat, printings) if any(more.values()) else first

    def fits(self, kinds: dict[int, list[Strip]], cat: Catalogue, printings: list[int]) -> dict[int, Fit | None]:
        texts = {p: print_texts(cat, p) for p in printings if cat.line[p] in kinds}
        read = {kind: self.best(strips, sorted({t for p, x in texts.items() if cat.line[p] == kind for t in x.all()}))
                for kind, strips in kinds.items()}
        out, editions = {}, {}
        for p in printings:
            if p not in texts:
                out[p] = None
                continue
            x, known = texts[p], read[int(cat.line[p])]
            number, star, dot = max(known[t] for t in x.number), 0.0, 0.0
            if x.code:
                star, dot = max(known[c + "★"] for c in x.code), max(known[c + "•"] for c in x.code)
            out[p] = Fit(number + max(star, dot) if x.code else number, star - dot)
            if x.mark:
                editions.setdefault(x.number[0], []).append((p, max(known[t] for t in x.mark)))
        for same in editions.values():                # editions share a number: their mark only says which of them it is
            top = max(m for _, m in same)
            for p, m in same:
                out[p].score += m - top
        return out


def _turned(q, tilt: float):
    """The quad turned a little: the left side goes up and the right side down by half of `tilt` card heights."""
    if not tilt:
        return q
    down = (q[3] - q[0] + q[2] - q[1]) / 2
    return q + np.array([[-0.5], [0.5], [0.5], [-0.5]]) * tilt * down


def _settled(cat: Catalogue, fits: dict[int, Fit | None]) -> bool:
    got = sorted(((p, f) for p, f in fits.items() if f), key=lambda a: -a[1].score)
    if not got or got[0][1].score < STOP:
        return False
    rival = next((f for p, f in got if cat.small_print(p) != cat.small_print(got[0][0])), None)
    return rival is None or got[0][1].score - rival.score >= FAR


@dataclass
class Texts:
    number: list[str]
    code: list[str] = field(default_factory=list)
    mark: list[str] = field(default_factory=list)

    def all(self) -> list[str]:
        return [*self.number, *(c + end for c in self.code for end in "★•"), *self.mark]


def print_texts(cat: Catalogue, p: int) -> Texts:
    """Every way a printing's number can be written on the card."""
    full, r, kind = cat.numbers[p].upper(), RARITIES[cat.rarity[p]], cat.line[p]
    n = re.sub(r"^.*\D", "", re.sub(r"\D+$", "", full))
    k = int(n or 0)
    if kind == 4:
        edition, code = cat.head["editions"][cat.edition[p]], full[:3]
        if code in ("WTR", "ARC"):
            first = [f"{full}-{r}"]
            circles = [f"●{r} {full}", f"● {full}", f"○{r} {full}", f"○ {full}"]
            return Texts([full], mark=circles if edition == "unlimited" else first)
        ring = "○" if edition == "unlimited" else "●"
        return Texts([full], mark=[f"{ring}{r} {full}", f"{ring} {full}"] if edition in ("first", "unlimited") else [])
    if kind == 1:
        code = cat.head["codes"][cat.code[p]].upper()
        return Texts([f"{k:03}/", f"{r} {k:04}", f"{k:03} {r}", f"{k:03}"], code=[f"{code} ", code])
    total = cat.total[p]
    return Texts([f" {k}"] if total == 1 else [f" {k}/{total or ''}"])


# --------------------------------------------------------------------------- from a photo to cards (web/scanner.js)

CARD, MAYBE, LEAD, SAFE, SURE, FADED = 3, 0.1, 0.12, 0.15, 0.2, 0.25
ALIKE, PICTURE, PRINT, CLEAR, READ, READ_LEAD, COMMON, UNREAD = 0.3, 12, 1 / 3, 2 / 3, 1.5, 3, 0.1, -6
TOP, OUT = 0.55, -4.5
TELLING, LETTERS, LEGIBLE = {1, 4}, 3, 4 * 88
REPRINT, AGAIN, COVERED, ODD = 0.5, re.compile(r"-|[psz★†]$"), 0.3, 1.2
CORNERS = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)


@dataclass
class Option:
    p: int
    score: float
    foil: float = 0
    read: float = 0
    like: float = 0
    rank: float = 0


@dataclass
class Way:
    """What the picture says, one way up."""
    q: np.ndarray
    near: list[tuple[int, float]]
    name: int
    like: float
    lead: float


@dataclass
class Card:
    q: np.ndarray
    state: str                                                  # "sure", "check" (look at the printing) or "unknown"
    options: list[Option]
    like: float = 0
    lead: float = 0
    outline: float = 0
    foil: float = 0
    row: int = 0
    column: int = 0


@dataclass
class Place:
    q: np.ndarray
    sure: float
    ways: list[Way] = field(default_factory=list)
    read: tuple[np.ndarray, list[Option]] | None = None
    faded: bool = False                                          # named by the lines of its picture, not by the colours

    @property
    def lead(self) -> float:
        return self.ways[0].lead if self.ways else -9

    @property
    def known(self) -> bool:
        return self.sure > CARD and (self.read is not None or self.lead >= LEAD)


def _side(a, b) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _size(q: np.ndarray) -> float:
    return math.sqrt(_side(q[0], q[1]) * _side(q[1], q[2]))


def _apart_only(places: list[Place], share: float) -> list[Place]:
    """Drops every place that sits on a surer one."""
    out: list[Place] = []
    for a in sorted(places, key=lambda a: -a.sure):
        slim = min(_side(a.q[0], a.q[1]), _side(a.q[1], a.q[2]))
        if all(_side(a.q.mean(0), b.q.mean(0)) > share * min(slim, _side(b.q[0], b.q[1]), _side(b.q[1], b.q[2])) for b in out):
            out.append(a)
    return out


def _odd(q, places) -> bool:
    """Whether one of these outlines has quite another size than the four nearest to it: it may hold two cards, or half of one."""
    near = sorted(_size(o) for o in sorted(places, key=lambda o: math.dist(o.mean(0), q.mean(0)))[1:5])
    return len(near) > 3 and not 1 / ODD <= 2 * _size(q) / (near[1] + near[2]) <= ODD


def _covered(q, others) -> float:
    """The share of a place that lies on some of the other ones."""
    if not others:
        return 0
    at = through(from_unit(q), [((i % 5 + 0.5) / 5, (i // 5 + 0.5) / 7) for i in range(35)])
    hit = np.zeros(35, bool)
    for o in others:
        b = np.roll(o, -1, 0) - o
        side = b[:, 0] * (at[:, None, 1] - o[:, 1]) - b[:, 1] * (at[:, None, 0] - o[:, 0])
        c = np.roll(o, -2, 0) - o
        hit |= (side * (b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0]) >= 0).all(1)
    return hit.mean()


def _for_net(rgb: np.ndarray) -> np.ndarray:
    return rgb[::-1] / np.float32(127.5) - 1                    # the nets were taught on blue, green, red


def _whitened(rgb: np.ndarray) -> np.ndarray:
    """Every colour measured against the white of the name bar, whatever the light."""
    flat = np.sort(rgb.reshape(3, -1), 1)
    white = flat[:, int(flat.shape[1] * 0.85)] + 8
    return rgb / white[:, None, None] * 2 - 1


class Scanner:
    def __init__(self, nets: Nets, prints: bytes, catalogue: Catalogue) -> None:
        head, col = blob.load(prints)
        self.nets, self.cat, self.reader, self.scale = nets, catalogue, Reader(nets), head["scale"]
        self.mean = np.frombuffer(col["mean"], np.float32)
        self.project = np.frombuffer(col["project"], np.float32).reshape(720, 64)
        self.prints = np.concatenate([np.frombuffer(col["prints"], np.int8), catalogue.fresh]).reshape(-1, 64).astype(np.float32)

    # ---- finding

    def look(self, pics, x0: float, y0: float, wide: float, n: int) -> list[Place]:
        """Looks for cards in a square of the photo, seen n pixels wide."""
        h, w = pics[0].shape[:2]
        rgb, k = cut(pics, [(x0, y0), (x0 + wide, y0), (x0 + wide, y0 + wide), (x0, y0 + wide)], n, n).copy(), wide / n
        mid = (np.arange(n) + 0.5) * k
        rgb[:, :, x0 + mid > w] = 0
        rgb[:, y0 + mid > h] = 0
        o = self.nets.run("finder", _for_net(rgb))
        sure = 1 / (1 + np.exp(-o[8]))
        out = []
        for r, c in zip(*np.nonzero(sure >= 0.4)):
            q = o[:8, r, c].reshape(4, 2).astype(float) * 64 + ((c + 0.5) * 16, (r + 0.5) * 16)
            out.append(Place(q * k + (x0, y0), float(sure[r, c])))
        return _apart_only(out, 0.45)

    def find(self, pics) -> list[Place]:
        big = max(pics[0].shape[:2])
        return [*self.look(pics, 0, 0, big, 384), *(Place(a.q, a.sure - 0.02) for a in self.look(pics, 0, 0, big, 192))]

    def find_small(self, pics) -> list[Place]:
        """Places in overlapping parts of the photo, for cards too small to see in the whole."""
        h, w = pics[0].shape[:2]
        part = math.floor(max(w, h) * 0.6 + 0.5)
        e, out = part / 64, []

        def starts(n: int) -> list[int]:
            return [0] if n <= part else [0, (n - part) >> 1, n - part] if n > part * 1.5 else [0, n - part]

        for x0 in starts(w):
            for y0 in starts(h):
                for a in self.look(pics, x0, y0, part, 384):
                    (left, top), (right, low) = a.q.min(0), a.q.max(0)
                    if ((x0 == 0 or left > x0 - e) and (x0 + part >= w or right < x0 + part + e)
                            and (y0 == 0 or top > y0 - e) and (y0 + part >= h or low < y0 + part + e)):
                        out.append(Place(a.q, a.sure + 0.1))
        return out

    def middle(self, pics) -> list[Place]:
        """Guesses for one card that fills the photo."""
        h, w = pics[0].shape[:2]
        out = []
        for share in (0.62, 0.78, 0.92):
            for turn in (-0.35, -0.17, 0, 0.17, 0.35):
                b = min(h, w * 88 / 63) * share / 2
                c, s = math.cos(turn), math.sin(turn)
                q = (CORNERS * 2 - 1) * (b * 63 / 88, b) @ np.array([[c, s], [-s, c]]) + (w / 2, h / 2)
                out.append(Place(q, 0))
        return out

    def line_up(self, pics, q) -> Place:
        """Pulls the corners onto the card's own, in three looks that each start from the last."""
        sure = 0.0
        for _ in range(3):
            o = self.nets.run("outline", _for_net(cut(pics, q, 64, 96, (-0.2, -0.2, 1.2, 1.2)))).ravel()
            q, sure = through(from_unit(q), CORNERS + o[:8].reshape(4, 2) * 0.2), float(o[8])
        return Place(q, sure)

    # ---- naming

    def fingerprint(self, c: np.ndarray, colour: float = 1) -> np.ndarray:
        """The 64 numbers a picture is looked up by. colour: how much the colours count."""
        f = describe_picture(c) - self.mean
        f[560:] *= colour
        f = f @ self.project
        return f / np.linalg.norm(f)

    def nearest(self, f: np.ndarray, count: int = 24) -> list[tuple[int, float]]:
        like = self.prints @ (np.round(f * 8192) / 8192).astype(np.float32) / self.scale
        top = np.argpartition(-like, count)[:count] if len(like) > count else np.arange(len(like))
        return [(int(a), float(like[a])) for a in top[np.lexsort((top, -like[top]))]]

    def name(self, pics, q, mirrored: bool = False, colour: float = 1) -> list[Way]:
        """What the picture says, for both ways up, the likelier one first."""
        out, cat = [], self.cat
        for half in (0, 2):
            r = np.roll(q, -half, 0)
            if mirrored:
                r = r[[1, 0, 3, 2]]
            every = self.nearest(self.fingerprint(cut(pics, r, 80, 112), colour))
            near = [(a, like) for a, like in every if cat.of_art(a)]
            if near:
                names = [int(cat.name[cat.of_art(a)[0]]) for a, _ in near]
                other = next((like for n, (_, like) in zip(names, near) if n != names[0]), every[-1][1])
                out.append(Way(r, near, names[0], near[0][1], near[0][1] - other))
        return sorted(out, key=lambda w: -w.like)

    def says(self, pics, a: Place, mirrored: bool = False, colour: float = 1) -> list[Way]:
        """What the picture in an outline says; where that leaves a doubt, further in too: the outline may be the sleeve's."""
        ways = self.name(pics, a.q, mirrored, colour)
        if ways and a.sure > CARD and ways[0].lead < SAFE:
            for rim in (0.02, 0.04):
                inner = self.name(pics, through(from_unit(a.q), CORNERS * (1 - 2 * rim) + rim), mirrored, colour)
                if inner and inner[0].like > ways[0].like:
                    ways = inner
        return ways

    def top(self, pics, q, looks: set[int]) -> list[float]:
        """What the top of the card says against every look its printings have (pack.py)."""
        out, first = [0.0] * 6, 1 if looks & {1, 2, 3} else 4
        if len(looks) > 1:
            net = "pitch" if first == 1 else "border"
            d = self.nets.run(net, _whitened(cut(pics, q, 40, 32, (0, -0.03, 1, 0.15)))).ravel().tolist()
            best = max(v for i, v in enumerate(d, first) if i in looks)
            out[first:first + len(d)] = [min(v - best, 0) * TOP for v in d]
        return out

    def printing(self, pics, m: Way) -> tuple[list[Option], bool, bool]:
        """The printings the picture allows, best first, whether one of them is clear, and whether its small print was read.
        The further off even the best small print is, the less all of it counts. Printings without a number, alike but for the
        colours of their pictures, come in the order of those, but none of them is clear. Where there is a number the colours
        do not count: the picture of a special foil has some that no photo shows."""
        cat, met, looks = self.cat, {}, dict(m.near)
        for a, like in m.near:
            if like >= m.like - ALIKE:
                for p in cat.of_art(a):
                    if cat.name[p] == m.name and p not in met:
                        met[p] = Option(p, PICTURE * like - (REPRINT if AGAIN.search(cat.numbers[p]) else 0), like=like)
        options = list(met.values())

        fits = {}
        if len({cat.small_print(o.p) for o in options}) > 1 or cat.line[options[0].p] == 1 or m.lead < SAFE:
            fits = self.reader.compare(pics, m.q, cat, [o.p for o in options])
        for o in options:
            if o.p in fits:
                f = fits[o.p] or Fit(UNREAD, 0)
                o.foil, o.read = f.foil, f.score
        weight = PRINT / (1 + max(0, -max(o.read for o in options)))
        against = self.top(pics, m.q, {int(cat.top[o.p]) for o in options})
        for o in options:
            o.score += weight * o.read + against[cat.top[o.p]]
        for o in options:
            colours = 0 if cat.line[o.p] else looks.get(cat.picture(o.p), m.near[-1][1]) - o.like
            o.rank = o.score + PICTURE * colours + COMMON * math.log2(1 + cat.sellers(o.p))
        options.sort(key=lambda o: -o.rank)
        top = options[0]

        def out(o: Option) -> bool:                              # by its top, unless its small print says otherwise
            return against[cat.top[o.p]] <= OUT and o.read < top.read + READ_LEAD

        other = max((o.score for o in options if cat.small_print(o.p) != cat.small_print(top.p) and not out(o)), default=None)
        clear = other is None or top.score - other >= CLEAR
        return options, clear and against[cat.top[top.p]] > OUT, top.read >= READ

    def by_number(self, pics, ways: list[Way]) -> tuple[np.ndarray, list[Option]] | None:
        """For a picture spoiled by glare: the look-alike whose small print is there letter for letter, if there is one."""
        cat = self.cat
        for way in ways:
            if way.like < ways[0].like - 0.1:
                continue
            like = {p: a_like for a, a_like in way.near for p in cat.of_art(a) if cat.line[p] in TELLING}
            fits = self.reader.compare(pics, way.q, cat, list(like), LETTERS)
            options = [Option(p, PICTURE * like[p] + f.score, f.foil, f.score) for p, f in fits.items() if f]
            options.sort(key=lambda o: -o.score)
            if not options:
                continue
            best, name = options[0], cat.name[options[0].p]
            other = next((o for o in options if cat.name[o.p] != name), None)
            if best.read >= READ and (other is None or best.score - other.score >= READ_LEAD):
                return way.q, [o for o in options if cat.name[o.p] == name]
        return None

    def settle(self, pics, places: list[Place], mirrored: bool = False) -> list[Place]:
        """The surest outlines among some places, each with what its picture says."""
        out = _apart_only([self.line_up(pics, a.q) for a in places], 0.4)
        for a in out:
            a.ways = self.says(pics, a, mirrored)
        return out

    def again(self, pics, a: Place, mirrored: bool) -> list[Place]:
        """A second try where the picture names no card, or only just."""
        if a.sure <= CARD or a.lead >= SURE:
            return [a]
        tl, tr, br, bl = a.q
        left, right = (tl + bl) / 2, (tr + br) / 2              # two cards on their side, one above the other
        halves = [Place(np.array(q), 0) for q in ([left, tl, tr, right], [bl, left, right, br])]
        pair = [p for p in self.settle(pics, halves, mirrored) if p.known]
        if pair or a.known:
            return pair or [a]
        if _side(tl, bl) >= LEGIBLE and a.ways:
            a.read = self.by_number(pics, a.ways)
        return [a if a.read else self.in_stack(pics, a.q, mirrored) or self.in_odd_light(pics, a, mirrored) or a]

    def in_odd_light(self, pics, a: Place, mirrored: bool) -> Place | None:
        """Under the shine of a foil or a coloured lamp the lines of a picture can still name the card."""
        ways = self.says(pics, a, mirrored, FADED) if a.lead < MAYBE else []
        return Place(a.q, a.sure, ways, faded=True) if ways and ways[0].lead >= LEAD else None

    def in_stack(self, pics, q, mirrored: bool) -> Place | None:
        """In a stack the edge of a card behind is easily taken for the front card's own: look again from further in."""
        a, b, c, d = q
        for r in ([a + (d - a) * 0.12, b + (c - b) * 0.12, c, d], [a, b, c + (b - c) * 0.12, d + (a - d) * 0.12]):
            other = self.line_up(pics, np.array(r))
            other.ways = self.name(pics, other.q, mirrored)
            if other.known:
                return other
        return None

    # ---- all together

    def scan(self, photo: np.ndarray) -> list[Card]:
        """Every card on a photo in reading order."""
        pics, wide, mirrored = levels(photo), max(photo.shape[:2]), False

        def count(places: list[Place]) -> int:
            return sum(a.known for a in places)

        found = self.find(pics)
        sizes = sorted(_side(a.q[0], a.q[1]) for a in found)
        small = bool(sizes) and sizes[len(sizes) >> 1] < wide / 5.5
        if small:
            found = _apart_only([*found, *self.find_small(pics)], 0.4)
        places = self.settle(pics, found)
        if not count(places):
            other = self.settle(pics, [*found, *([] if small else self.find_small(pics)), *self.middle(pics)])
            if count(other) or not places:
                places = other
        real = sum(a.sure > CARD for a in places)
        if real > 2 and real > 2 * count(places):               # a selfie camera flips the picture
            other = [Place(a.q, a.sure, self.says(pics, a, True)) for a in places]
            if count(other) > count(places) + 2:
                places, mirrored = other, True
        places = [b for a in places for b in self.again(pics, a, mirrored)]
        named = [a.q for a in places if a.known]
        named_first = [Place(a.q, 100 + a.sure if a.known else a.sure, [a]) for a in places]
        order = _apart_only(named_first, 0.4)
        cards = []
        for a in (p.ways[0] for p in order):
            if not a.known and _covered(a.q, named) >= COVERED or not a.ways or a.sure <= CARD and a.lead < LEAD:
                continue
            m = a.ways[0]
            card = Card(m.q, "unknown", [], m.like, m.lead, a.sure)
            if a.read:
                card.q, card.options = a.read
                card.state, card.foil = "sure", card.options[0].foil
            elif a.known or a.sure > CARD and a.lead >= MAYBE:
                card.options, clear, read = self.printing(pics, m)
                sure = a.known and clear and (read or m.lead >= SAFE and not a.faded and not _odd(m.q, named))
                card.state, card.foil = "sure" if sure else "check", card.options[0].foil
            else:
                seen: dict[int, Option] = {}
                for art, like in m.near:
                    p = self.cat.of_art(art)[0]
                    if len(seen) < 5:
                        seen.setdefault(int(self.cat.name[p]), Option(p, like))
                card.options = list(seen.values())
            cards.append(card)
        return in_order(cards)


def in_order(cards: list[Card]) -> list[Card]:
    """The way people read a page: rows from the top, each from the left, seen from the way most cards are turned."""
    if not cards:
        return []
    ux, uy = np.sum([(c.q[1] - c.q[0]) / (_side(c.q[0], c.q[1]) or 1) for c in cards], 0)
    n = math.hypot(ux, uy) or 1
    down = np.array([-uy, ux]) / n
    if sum(np.sign((c.q[3] - c.q[0]) @ down) for c in cards) < 0:                 # a mirrored photo: down is on the other side
        down = -down
    tall = sorted(_side(c.q[0], c.q[3]) for c in cards)[len(cards) >> 1]
    spots = [(c, c.q.mean(0) @ (ux, uy) / n, c.q.mean(0) @ down) for c in cards]
    rows: list[tuple[float, list]] = []
    for c, x, y in sorted(spots, key=lambda s: s[2]):
        if rows and y - rows[-1][0] < tall / 2:
            rows[-1][1].append((x, c))
        else:
            rows.append((y, [(x, c)]))
    out = []
    for i, (_, row) in enumerate(rows):
        for j, (_, c) in enumerate(sorted(row, key=lambda a: a[0])):
            c.row, c.column = i + 1, j + 1
            out.append(c)
    return out


@lru_cache(maxsize=1)
def _files() -> tuple[Nets, bytes]:
    data = resources.files("pricer.scan").joinpath("data")
    return Nets(data.joinpath("nets.bin").read_bytes()), data.joinpath("prints.bin").read_bytes()


def scanner(price_file: bytes) -> Scanner:
    """The scanner for a price file as pack.build() makes it."""
    nets, prints = _files()
    return Scanner(nets, prints, Catalogue(price_file))


def print_of(picture: np.ndarray) -> bytes:
    """The fingerprint of a card's picture, as pack.build() takes it for a card newer than Pricer's own list."""
    head, col = blob.load(_files()[1])
    h, w = picture.shape[:2]
    f = (describe_picture(cut(levels(picture), CORNERS * (w, h), 80, 112)) - np.frombuffer(col["mean"], np.float32)) \
        @ np.frombuffer(col["project"], np.float32).reshape(720, 64)
    return np.round(f / np.linalg.norm(f) * head["scale"]).astype(np.int8).tobytes()
