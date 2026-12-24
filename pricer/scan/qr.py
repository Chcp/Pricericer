"""A QR code for the scan page's address, so the phone does not have to type it. Standard library only.

Just what an address of up to 106 letters needs: byte mode, correction level L, versions 1 to 5 (one block each).
"""

from __future__ import annotations

SIZES = {1: (19, 7), 2: (34, 10), 3: (55, 15), 4: (80, 20), 5: (108, 26)}          # version: data bytes, correction bytes

_EXP, _LOG = [1] * 512, [0] * 256
for _i in range(1, 512):
    _EXP[_i] = _EXP[_i - 1] << 1 ^ (0x11D if _EXP[_i - 1] & 128 else 0)
for _i in range(255):
    _LOG[_EXP[_i]] = _i


def matrix(text: str) -> list[list[bool]]:
    """The code as rows of dark (True) and light squares, without the quiet zone round it."""
    data = text.encode("utf-8")
    version = next((v for v, (n, _) in SIZES.items() if len(data) + 2 <= n), None)
    if version is None:
        raise ValueError("too long for this QR code")
    room, extra = SIZES[version]
    bits = f"0100{len(data):08b}" + "".join(f"{b:08b}" for b in data) + "0000"
    words = [int(bits[i:i + 8].ljust(8, "0"), 2) for i in range(0, len(bits), 8)]
    words += [0xEC, 0x11] * room
    words = words[:room]
    stream = "".join(f"{b:08b}" for b in words + _correction(words, extra))
    best = min((_draw(version, stream, mask) for mask in range(8)), key=_penalty)
    return [[bool(v) for v in row] for row in best]


def _correction(words: list[int], n: int) -> list[int]:
    """Reed-Solomon: the remainder of the data divided by (x - 1)(x - 2)(x - 4)..."""
    divisor = [1]
    for i in range(n):
        divisor = [a ^ b for a, b in zip([*divisor, 0], [0, *(_times(c, _EXP[i]) for c in divisor)])]
    rest = words + [0] * n
    for i in range(len(words)):
        for j, c in enumerate(divisor[1:], 1):
            rest[i + j] ^= _times(c, rest[i])
    return rest[-n:]


def _times(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


MASKS = (lambda y, x: (y + x) % 2, lambda y, x: y % 2, lambda y, x: x % 3, lambda y, x: (y + x) % 3, lambda y, x: (y // 2 + x // 3) % 2,
         lambda y, x: y * x % 2 + y * x % 3, lambda y, x: (y * x % 2 + y * x % 3) % 2, lambda y, x: ((y + x) % 2 + y * x % 3) % 2)


def _draw(version: int, stream: str, mask: int) -> list[list[int]]:
    n = 17 + 4 * version
    m: list[list[int | None]] = [[None] * n for _ in range(n)]

    def put(y0: int, x0: int, rows: tuple[str, ...]) -> None:
        for y, row in enumerate(rows, y0):
            for x, c in enumerate(row, x0):
                if 0 <= y < n and 0 <= x < n:
                    m[y][x] = int(c)

    finder = ("000000000", "011111110", "010000010", "010111010", "010111010", "010111010", "010000010", "011111110", "000000000")
    for y, x in ((-1, -1), (-1, n - 8), (n - 8, -1)):
        put(y, x, finder)
    if version > 1:
        put(n - 9, n - 9, ("11111", "10001", "10101", "10001", "11111"))
    for i in range(8, n - 8):
        m[6][i] = m[i][6] = 1 - i % 2
    m[n - 8][8] = 1
    form = 0b01 << 3 | mask                                                             # level L and the mask, with their own correction
    rest = form << 10
    for i in range(4, -1, -1):
        rest ^= (0x537 << i) if rest >> (i + 10) & 1 else 0
    form = (form << 10 | rest) ^ 0x5412
    for i in range(15):
        bit = form >> i & 1
        m[i if i < 6 else i + 1 if i < 8 else n - 15 + i][8] = bit
        m[8][n - 1 - i if i < 8 else 7 if i == 8 else 14 - i] = bit
    todo, x, up = iter(stream), n - 1, True
    while x > 0:
        x -= x == 6                                                                     # the timing column is skipped
        for y in range(n - 1, -1, -1) if up else range(n):
            for c in (x, x - 1):
                if m[y][c] is None:
                    m[y][c] = int(next(todo, "0")) ^ (MASKS[mask](y, c) == 0)
        x, up = x - 2, not up
    return m                                                                            # type: ignore[return-value]


def _penalty(m: list[list[int]]) -> int:
    """How hard a pattern is to read, by the standard's four rules."""
    n, score = len(m), 0
    lines = ["".join(map(str, row)) for row in m] + ["".join(str(m[y][x]) for y in range(n)) for x in range(n)]
    for line in lines:
        score += sum(len(run) - 2 for run in line.replace("01", "0 1").replace("10", "1 0").split() if len(run) >= 5)
        score += 40 * sum(line[i:i + 11] in ("10111010000", "00001011101") for i in range(n - 10))
    score += 3 * sum(m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1] for y in range(n - 1) for x in range(n - 1))
    return score + 10 * int(abs(sum(map(sum, m)) * 20 / n / n - 10))
