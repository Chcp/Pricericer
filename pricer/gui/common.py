"""Folders, saved settings and the other small things the screens share."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

from pricer.util import app_dir, data_dir

APP_TITLE = "Pricer"

SOURCES = (
    # (key used by cli.cmd_phase1, label, default file name in inputs/)
    ("mtgmate", "MTG Mate buylist", "mtgmate_buylist.csv"),
    ("gameology", "Gameology buylist", "gameology_buylist.csv"),
    ("gg_fab", "Good Games FaB sell prices", "goodgames_fab_sell.csv"),
)


def workspace() -> Path:
    """Folder holding inputs/, reports/ and data/ (see util.app_dir)."""
    env = os.environ.get("PRICER_WORKSPACE")
    p = Path(env) if env else app_dir()
    try:
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    except OSError:  # e.g. Controlled Folder Access blocks Documents: fall back to app data
        p = data_dir()
        for sub in ("inputs", "reports"):
            (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def open_path(path: Path) -> None:
    path = Path(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - opening the user's own file/folder
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def latest(folder: Path, pattern: str) -> Path | None:
    files = sorted(folder.glob(pattern), key=lambda f: f.stat().st_mtime, reverse=True)
    return files[0] if files else None


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    with contextlib.suppress(OSError):
        settings_path().write_text(json.dumps(settings, indent=2), encoding="utf-8")
