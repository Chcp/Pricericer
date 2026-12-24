"""The scanner's file format: a heading in JSON, then columns of numbers or text. web/data.js reads the same files.

"PRC1", the length of the heading (4 bytes), the heading, the columns. Every column starts at a multiple of 8 bytes, so
the browser can use it where it lies.
"""

from __future__ import annotations

import json
import struct
from array import array

MAGIC = b"PRC1"
TYPES = {"b": "i1", "B": "u1", "H": "u2", "i": "i4", "I": "u4", "f": "f4"}
CODES = {v: k for k, v in TYPES.items()}


def dump(head: dict, columns: dict[str, array | list[str]]) -> bytes:
    body, table = bytearray(), {}
    for name, column in columns.items():
        body += b"\0" * (-len(body) % 8)
        if isinstance(column, array):
            kind, data, count = TYPES[column.typecode], column.tobytes(), len(column)
        else:
            data = "\n".join(column).encode("utf-8")
            kind, count = "text", len(data)
        table[name] = [kind, len(body), count]
        body += data
    text = json.dumps({**head, "arrays": table}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 8)
    return MAGIC + struct.pack("<I", len(text)) + text + bytes(body)


def load(data: bytes) -> tuple[dict, dict[str, memoryview | list[str]]]:
    """The heading and the columns. Number columns are views, not copies."""
    if data[:4] != MAGIC:
        raise ValueError("not a Pricer scan file")
    start = 8 + struct.unpack_from("<I", data, 4)[0]
    head = json.loads(data[8:start])
    view, columns = memoryview(data), {}
    for name, (kind, at, count) in head["arrays"].items():
        if kind == "text":
            columns[name] = bytes(view[start + at:start + at + count]).decode("utf-8").split("\n")
        else:
            code = CODES[kind]
            columns[name] = view[start + at:start + at + count * array(code).itemsize].cast(code)
    return head, columns
