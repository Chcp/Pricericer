"""Small helpers shared by catalogue loaders, importers and the matcher."""

from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
import sys
import unicodedata
import urllib.request
from pathlib import Path

from pricer import __version__

USER_AGENT = f"Pricer/{__version__} (personal card price tool)"

_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "`": "'", "\u201c": '"', "\u201d": '"'})
_LIGATURES = {"æ": "ae", "Æ": "ae", "œ": "oe", "ß": "ss"}


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def today() -> str:
    return _dt.date.today().isoformat()


def norm_name(text: str | None) -> str:
    """Normalise a card name for comparison: lower case, no accents or punctuation."""
    if not text:
        return ""
    s = text.translate(_APOSTROPHES)
    for k, v in _LIGATURES.items():
        s = s.replace(k, v)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("&", " and ")
    s = s.replace("//", " // ")
    s = re.sub(r"[^a-z0-9/ ]+", "", s.replace("-", " "))
    s = re.sub(r"\s+", " ", s).strip()
    return s


def front_face(name: str) -> str:
    return name.split("//")[0].strip()


def parse_money(value) -> float | None:
    """'A$1,234.50' -> 1234.5; '' -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = re.sub(r"[^0-9.\-]", "", str(value))
    if s in ("", "-", ".", "-."):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_int(value) -> int | None:
    if value is None:
        return None
    s = re.sub(r"[^0-9\-]", "", str(value))
    if s in ("", "-"):
        return None
    return int(s)


def documents_dir() -> Path:
    """The user's real Documents folder (follows OneDrive / redirected Documents on Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                            ("d4", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                path = out.value
                ctypes.windll.ole32.CoTaskMemFree(out)
                if path:
                    return Path(path)
        except Exception:
            pass
    return Path.home() / "Documents"


def app_dir() -> Path:
    """The app's own folder: inputs/, reports/ and data/ (the live database) all sit here.

    From source, or the packaged exe in the repository's dist folder: the repository folder, so Pricer.bat, the
    command line and the app share everything. A packaged exe anywhere else: Documents\\Pricer.
    """
    if getattr(sys, "frozen", False):
        repo = Path(sys.executable).resolve().parent.parent  # dist\\Pricer.exe inside the repository
    else:
        repo = Path(__file__).resolve().parents[1]
    if (repo / "pyproject.toml").is_file() and (repo / "inputs").is_dir():
        return repo
    return documents_dir() / "Pricer"


def legacy_data_dir() -> Path:
    """Where versions before 0.2 kept the database. Only read, to copy it into the app folder once."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Pricer"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "pricer"


def data_dir() -> Path:
    """Where the database, settings and downloaded catalogues live: data/ in the app folder.
    Override with PRICER_HOME. Falls back to the old app-data folder if the app folder is not writable."""
    env = os.environ.get("PRICER_HOME")
    p = Path(env) if env else app_dir() / "data"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        if env:
            raise
        p = legacy_data_dir()
        p.mkdir(parents=True, exist_ok=True)
    return p


def download(url: str, dest: Path, accept: str = "*/*") -> Path:
    """Download url to dest (atomically). Returns dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
        shutil.copyfileobj(resp, out, length=1 << 20)
    tmp.replace(dest)
    return dest


def fetch_json(url: str):
    import json

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def natural_key(collector_number: str | None):
    """Sort key so '2' < '10' < '10a'."""
    if not collector_number:
        return (1, 0, "")
    m = re.match(r"(\d+)(.*)", collector_number)
    if m:
        return (0, int(m.group(1)), m.group(2))
    return (0, 10**9, collector_number)
