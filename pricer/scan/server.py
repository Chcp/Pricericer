"""Serves the scan page (pricer/scan/web) to a browser on this PC and, while that is switched on, to a phone on the same Wi-Fi.

Everything private sits under a secret in the address that changes each time Pricer starts. The recogniser's own files are
public anyway and have a fixed address, so a phone keeps them between visits.
"""

from __future__ import annotations

import contextlib
import gzip
import http.server
import json
import mimetypes
import secrets
import socket
import socketserver
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from pricer import db
from pricer.cardlist import table_text
from pricer.scan import pack
from pricer.util import USER_AGENT, data_dir

PRINTS = "scan-prints.tsv"                   # in the data folder: fingerprints of cards newer than this version of Pricer
PORT = 8437                                  # fixed, because a browser keeps its saved cards per address
HERE = ("127.0.0.1", "::1")                  # "localhost" in the old and the new kind of address
WEB = resources.files("pricer.scan").joinpath("web")
DATA = resources.files("pricer.scan").joinpath("data")
LARGEST = 8 << 20                            # bytes a page may send
SENT = ("game", "name", "set", "number", "finish", "edition", "variant", "condition", "place", "offer")
PAUSE = 0.12                                 # seconds between two pictures from the same publisher
SERVED = (".html", ".css", ".js", ".svg", ".wasm", ".bin")
PICTURES = ("https://cards.scryfall.io/", "https://legendstory-production-s3-public.s3.amazonaws.com/",
            "https://d2wlb52bya4y8z.cloudfront.net/", "https://storage.googleapis.com/")
RULES = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; img-src 'self' blob: " + " ".join(p[:-1] for p in PICTURES)
         + "; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
mimetypes.add_type("text/javascript", ".js")                       # Windows may have another idea about .js
mimetypes.add_type("application/wasm", ".wasm")


class ScanServer:
    """on_cards(text, summary) gets every batch the page sends, as a table that Card list reads. A server thread calls it."""

    def __init__(self, db_path: Path, on_cards: Callable[[str, str], None]) -> None:
        self.db_path, self.on_cards = db_path, on_cards
        self.secret = secrets.token_urlsafe(9)
        self.fresh_path = data_dir() / PRINTS
        self.phone_seen: float | None = None                       # when a phone last asked for something
        self.lock = threading.Lock()
        self._pack: tuple[str, bytes] = ("", b"")                  # stamp, gzipped file
        self._unseen: dict[str, str] = {}                          # new cards, "game set number": where their picture is
        self._last_picture = 0.0
        self._servers: dict[str, http.server.ThreadingHTTPServer] = {}

    # ---- on and off

    def start(self) -> str:
        """Starts serving this PC and returns the page's address."""
        if "127.0.0.1" not in self._servers:
            self._listen(*HERE if has_new_addresses() else HERE[:1])
        return self.address("127.0.0.1").replace("127.0.0.1", "localhost")

    def allow_phone(self, on: bool) -> str | None:
        """Opens or closes the door for phones on the same network. Returns the address to open, None if closed or offline."""
        for host in [h for h in self._servers if h not in HERE]:
            self._close(host)
        host = lan_address() if on else None
        return self.address(host) if host and self._listen(host) else None

    def stop(self) -> None:
        for host in list(self._servers):
            self._close(host)

    def address(self, host: str) -> str:
        return f"http://{host}:{self._servers[host].server_address[1]}/{self.secret}/"

    def _listen(self, *hosts: str) -> bool:
        """Opens one port on all of these addresses of this PC. False if none can be had."""
        for port in (*range(PORT, PORT + 10), 0, 0, 0):
            opened = {}
            try:
                for host in hosts:
                    opened[host] = _Server((host, port), _Handler)
                    port = opened[host].server_address[1]
            except OSError:
                for server in opened.values():
                    server.server_close()
                continue
            for host, server in opened.items():
                server.owner = self
                self._servers[host] = server
                threading.Thread(target=server.serve_forever, args=(0.2,), name=f"scan page {host}", daemon=True).start()
            return True
        return False

    def _close(self, host: str) -> None:
        server = self._servers.pop(host)
        server.shutdown()
        server.server_close()                                      # or the next start would find its own port taken

    # ---- what the page asks for

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.db_path, init=False)

    def price_file(self) -> tuple[str, bytes]:
        """The catalogue and prices, made again only when something in them changed, and kept on disk between starts."""
        with self.lock:
            fresh = pack.load_fresh(self.fresh_path)
            with contextlib.closing(self.connect()) as con:
                stamp = pack.stamp(con, len(fresh))
                if stamp == self._pack[0]:
                    return self._pack
                saved, note = data_dir() / "scan-pack.gz", data_dir() / "scan-pack.json"
                with contextlib.suppress(OSError, ValueError, KeyError):
                    info = json.loads(note.read_text(encoding="utf-8"))
                    if info["stamp"] == stamp:
                        self._unseen, self._pack = info["unseen"], (stamp, saved.read_bytes())
                        return self._pack
                data, unseen = pack.build(con, fresh)
            self._unseen = {" ".join(key): url for key, url in unseen.items()}
            self._pack = (stamp, gzip.compress(data, 6))
            with contextlib.suppress(OSError):
                note.unlink(missing_ok=True)
                saved.write_bytes(self._pack[1])
                note.write_text(json.dumps({"stamp": stamp, "unseen": self._unseen}), encoding="utf-8")
            return self._pack

    def unseen(self) -> list[str]:
        """The cards newer than Pricer's fingerprints."""
        self.price_file()
        return list(self._unseen)

    def fresh_picture(self, card: str) -> bytes:
        """The small picture of one of those, from its publisher, a few a second at most."""
        url = self._unseen[card].replace("/normal/", "/small/")
        if not url.startswith(PICTURES):
            raise LookupError("unknown publisher")
        with self.lock:
            time.sleep(max(0.0, self._last_picture + PAUSE - time.monotonic()))
            self._last_picture = time.monotonic()
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30) as r:
            return r.read(LARGEST)

    def keep_prints(self, prints: dict[str, list[int]]) -> None:
        """Their fingerprints, made by the page: {card: 64 whole numbers}."""
        known, new = pack.load_fresh(self.fresh_path), {}
        for card, numbers in prints.items():
            key, data = tuple(card.split(" ", 2)), bytes(int(n) & 255 for n in numbers)
            if card in self._unseen and len(data) == 64 and key not in known:
                new[key] = data
        pack.add_fresh(self.fresh_path, new)

    def picture_address(self, ask: dict[str, str]) -> str | None:
        with contextlib.closing(self.connect()) as con:
            row = con.execute("""SELECT image_url FROM printing
                                 WHERE game = ? AND set_code = ? AND collector_number = ? AND name = ?
                                   AND COALESCE(edition, '') = ? AND image_url IS NOT NULL LIMIT 1""",
                              [ask.get(k, "") for k in ("game", "set", "number", "name", "edition")]).fetchone()
        return row[0] if row and row[0].startswith(PICTURES) else None

    def receive(self, sent: dict) -> list[str]:
        """Hands the cards to Card list with their exact SKUs. Returns the names it could not place."""
        with contextlib.closing(self.connect()) as con:
            cards = [{**{k: str(c.get(k) or "") for k in SENT}, "qty": max(1, int(c.get("qty") or 1)), "sku": sku_of(con, c)}
                     for c in sent["cards"]]
        good = [c for c in cards if c["sku"]]
        if good:
            self.on_cards(table_text(good), describe(good, sent.get("mode") == "buy"))
        return [f"{c['name']} {c['number']}" for c in cards if not c["sku"]]


def has_new_addresses() -> bool:
    """Whether this PC has "::1" besides 127.0.0.1. Windows tries it first for "localhost", and waits if nobody answers there."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        s.bind(("::1", 0))
        return True
    return False


def lan_address() -> str | None:
    """This PC's address on its own network. Nothing is sent: a connected UDP socket only picks the way out."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        host = s.getsockname()[0]
        return None if host.startswith("127.") else host
    return None


def sku_of(con: sqlite3.Connection, card: dict) -> str | None:
    """The SKU of a printing in a finish. Two rows can share all of it (both faces of a Marvel): the one stores list wins."""
    row = con.execute("""SELECT k.sku_id FROM printing p JOIN sku k ON k.printing_id = p.printing_id AND k.finish = ?
                         WHERE p.game = ? AND p.set_code = ? AND p.collector_number = ? AND p.name = ?
                           AND COALESCE(p.edition, '') = ? AND p.variant_tags = ?
                         ORDER BY EXISTS (SELECT 1 FROM listing_match m WHERE m.sku_id = k.sku_id) DESC, p.rowid LIMIT 1""",
                      [str(card.get(k) or "") for k in ("finish", "game", "set", "number", "name", "edition", "variant")]
                      ).fetchone()
    return row[0] if row else None


def describe(cards: list[dict], buying: bool) -> str:
    n = sum(c["qty"] for c in cards)
    offer = sum(c["qty"] * float(c["offer"] or 0) for c in cards)
    return f"{n} scanned {'card' if n == 1 else 'cards'}" + (f", your offer A${offer:,.2f}" if buying else "")


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"                  # on Windows it would let another program share the port
    owner: ScanServer

    def __init__(self, address: tuple[str, int], handler: type) -> None:
        self.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        super().__init__(address, handler)

    def server_bind(self) -> None:
        """Without the library's search for this PC's name, which can ask the network and wait for it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "Pricer", ""

    def log_message(self, *_args) -> None:
        """The windowed app has nowhere to log to."""

    def _send(self, code: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8", **headers: str) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-cache",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                            "Content-Security-Policy": RULES, "Cross-Origin-Resource-Policy": "same-origin",
                            **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _file(self, body: bytes, kind: str, tag: str, **headers: str) -> None:
        if self.headers.get("If-None-Match") == tag:
            self._send(304, ETag=tag)
        else:
            self._send(200, body, kind, ETag=tag, **headers)

    def _json(self, value) -> None:
        self._send(200, json.dumps(value).encode("utf-8"), "application/json")

    def _path(self) -> str | None:
        """What is asked for, once the address holds the secret; None (and an answer) if it does not."""
        owner, path = self.server.owner, urllib.parse.urlsplit(self.path).path
        if self.client_address[0] not in HERE:
            owner.phone_seen = time.time()
        if path.startswith("/data/"):
            return path[1:]
        secret, slash, rest = path[1:].partition("/")
        if slash and secrets.compare_digest(secret.encode(), owner.secret.encode()):
            return rest
        self._send(404, b"This page has moved. Open it again from Pricer: Scan, on the PC.")
        return None

    def do_GET(self) -> None:                                                                      # noqa: N802 - the library's name
        path = self._path()
        if path is not None:
            self._answer(lambda: self._get(path))

    do_HEAD = do_GET                                                                               # noqa: N815

    def do_POST(self) -> None:                                                                     # noqa: N802
        path = self._path()
        if path is not None:
            self._answer(lambda: self._post(path))

    def _answer(self, act: Callable[[], None]) -> None:
        try:
            act()
        except (ConnectionError, TimeoutError):
            self.close_connection = True                                                           # the page was closed meanwhile
        except (LookupError, ValueError, TypeError) as e:
            self._send(400, f"Pricer did not understand that ({e}).".encode())
        except urllib.error.URLError:
            self._send(502, b"The picture could not be fetched.")
        except sqlite3.OperationalError as e:
            self._send(503, f"Pricer's database is busy or not ready ({e}). Try again in a minute.".encode())

    def _get(self, path: str) -> None:
        owner, ask = self.server.owner, dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        if path == "api/pack":
            stamp, body = owner.price_file()
            self._file(body, "application/octet-stream", f'"{zlib.crc32(stamp.encode()):08x}"', Content_Encoding="gzip")
        elif path == "api/unseen":
            self._json(owner.unseen())
        elif path == "api/fresh":
            self._send(200, owner.fresh_picture(ask["card"]), "image/jpeg")
        elif path == "api/picture":
            url = owner.picture_address(ask)
            if url:
                self._send(302, Location=url, Cache_Control="private, max-age=86400")
            else:
                self._send(404)
        else:
            folder, name = (DATA, path[5:]) if path.startswith("data/") else (WEB, path or "index.html")
            if name not in {f.name for f in folder.iterdir() if f.name.endswith(SERVED)}:
                self._send(404, b"There is no such page.")
                return
            body = folder.joinpath(name).read_bytes()
            self._file(body, mimetypes.guess_type(name)[0] or "application/octet-stream", f'"{zlib.crc32(body):08x}"')

    def _post(self, path: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= LARGEST or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.close_connection = True
            self._send(400, b"Pricer only takes a list of cards here.")
            return
        sent, owner = json.loads(self.rfile.read(length)), self.server.owner
        if path == "api/send":
            self._json({"lost": owner.receive(sent)})
        elif path == "api/prints":
            owner.keep_prints(sent)
            self._json({})
        else:
            self._send(404)
