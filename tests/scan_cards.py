"""Made-up cards and photos of them for the scanner's tests: no real card is drawn, so nothing here belongs to a publisher."""

import json
import math
import random
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pricer.scan import engine

W, H = 744, 1039                                               # 63 x 88 mm at 11.8 pixels per millimetre
MM = W / 63
MARKS = {"•": 0.32, "★": 0.75, "●": 0.9, "○": 0.9}            # the marks printed between the letters, with their size in millimetres
PITCHES = {1: (178, 22, 26), 2: (253, 237, 4), 3: (2, 147, 218)}
WEB = Path(engine.__file__).parent / "web"


def draw(seed: int, lines: list[str], y: float = 0.9395, pitch: int = 0, border=(18, 18, 20)) -> Image.Image:
    """A card with a picture of its own and its small print at the bottom left. pitch: 1 to 3 pips and a strip in their colour."""
    rng = random.Random(seed)
    tint = [rng.randint(60, 235) for _ in range(3)]
    im = Image.new("RGB", (W, H), border)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((34, 34, W - 34, H - 82), 18, tuple(tint))
    if pitch:
        d.rectangle((34, 34, W - 34, 112), (40, 40, 46))
        d.rectangle((120, 44, W - 120, 54), PITCHES[pitch])
        d.rectangle((120, 56, W - 120, 108), (236, 230, 218))
        d.ellipse((W - 136, 40, W - 44, 128), (190, 20, 32))
        for x, y in ((88, 66), (68, 94), (108, 94))[:pitch]:
            d.ellipse((x - 13, y - 13, x + 13, y + 13), (190, 20, 32))
    else:
        d.rounded_rectangle((52, 50, W - 52, 104), 12, (232, 226, 212))
    d.rounded_rectangle((52, 600, W - 52, 650), 12, (232, 226, 212))
    d.rectangle((58, 662, W - 58, H - 100), fill=(240, 236, 224))
    art = Image.new("RGB", (W - 116, 476), tuple(255 - c for c in tint))
    a = ImageDraw.Draw(art)
    for _ in range(26):
        x0, y0, r = rng.randint(-60, W - 120), rng.randint(-60, 470), rng.randint(20, 170)
        colour = tuple(rng.randint(0, 255) for _ in range(3))
        if rng.random() < 0.5:
            a.ellipse((x0, y0, x0 + r, y0 + r * rng.uniform(0.4, 1.4)), fill=colour)
        else:
            a.polygon([(x0 + rng.randint(-r, r), y0 + rng.randint(-r, r)) for _ in range(4)], fill=colour)
    im.paste(art.filter(ImageFilter.GaussianBlur(1.2)), (58, 112))
    text, small = ImageFont.load_default(30), ImageFont.load_default(round(1.95 * MM))
    d.text((160 if pitch else 66, 58), f"Test card {seed}", font=text, fill=(20, 20, 20))
    d.text((66, 606), "Creature", font=text, fill=(20, 20, 20))
    for i in range(5):
        d.text((74, 680 + 44 * i), " ".join("".join(rng.choice("aeinorstlmd") for _ in range(rng.randint(2, 9))) for _ in range(6))[:38], font=text, fill=(30, 30, 30))
    for i, line in enumerate(lines):
        x, mid = 3.1 * MM, H * y + i * 2.55 * MM
        for part in re.split("([•★●○])", line):
            if part in MARKS and part:
                r = MARKS[part] * MM
                at = [(x + r + 0.2 * MM + r * k * math.sin(a), mid + r * k * -math.cos(a))
                      for a, k in ((math.pi * j / 5, 0.45 if part == "★" and j % 2 else 1) for j in range(10))]
                d.polygon(at, None if part == "○" else (235, 235, 235), (235, 235, 235), 3)
                x += 2 * r + 0.4 * MM
            else:
                d.text((x, mid), part, font=small, fill=(235, 235, 235), anchor="lm")
                x += small.getlength(part)
    return im


def photo(cards: list[Image.Image], across: int, dense: float = 8, turn: float = 2.0, seed: int = 1, sizes: dict[int, float] | None = None) -> np.ndarray:
    """The cards laid out in rows on a table, each a little askew. sizes: the cards that are larger or smaller than a real one."""
    rng, gap = random.Random(seed), 9
    rows = math.ceil(len(cards) / across)
    size = round((across * (63 + gap) + gap) * dense), round((rows * (88 + gap) + gap) * dense)
    noise = np.random.default_rng(seed).normal(0, 9, (size[1] // 4, size[0] // 4, 3)) + (134, 108, 84)
    out = Image.fromarray(noise.clip(0, 255).astype(np.uint8)).resize(size, Image.Resampling.BICUBIC)
    for i, im in enumerate(cards):
        k = dense * (sizes or {}).get(i, 1)
        small = im.convert("RGBA").resize((round(63 * k), round(88 * k)), Image.Resampling.LANCZOS)
        small = small.rotate(rng.uniform(-turn, turn), Image.Resampling.BICUBIC, expand=True)
        cx, cy = (gap + 31.5 + (i % across) * (63 + gap)) * dense, (gap + 44 + (i // across) * (88 + gap)) * dense
        out.paste(small, (round(cx - small.width / 2), round(cy - small.height / 2)), small)
    return np.asarray(out)


def in_the_browser(photo: np.ndarray, price_file: bytes, folder: Path) -> list[dict] | None:
    """The page's own recogniser on the same photo, run by Node.js; None where that is not installed."""
    node = shutil.which("node")
    if not node:
        return None
    (folder / "pack.bin").write_bytes(price_file)
    (folder / "photo.rgb").write_bytes(photo.tobytes())
    h, w = photo.shape[:2]
    run = subprocess.run([node, str(Path(__file__).with_name("scan_page.mjs")), str(WEB), str(folder), str(w), str(h)],
                         capture_output=True, encoding="utf-8", timeout=120)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)
