"""Guards for Pricer.bat, the Windows launcher (it cannot run on the Linux CI runners)."""

import re
from pathlib import Path

from pricer.cli import build_parser

BAT = Path(__file__).resolve().parent.parent / "Pricer.bat"


def test_launcher_has_windows_line_endings_and_ascii():
    data = BAT.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n"), "Pricer.bat must use CRLF line endings"
    data.decode("ascii")


def test_launcher_only_calls_existing_commands():
    text = BAT.read_text(encoding="ascii")
    called = set(re.findall(r"-m pricer ([a-z0-9-]+)", text))
    assert called, "launcher calls no pricer commands"
    sub = next(a for a in build_parser()._actions if a.dest == "command")
    assert called <= set(sub.choices), called - set(sub.choices)
