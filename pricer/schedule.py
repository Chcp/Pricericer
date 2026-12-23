"""The weekly automatic store price update, as a Windows Task Scheduler task.

The task belongs to the signed-in user, needs no password or administrator rights, and is only created when the
person turns it on. A run missed because the PC was off or asleep starts when it is next available.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "Pricer weekly store prices"
WHEN = "Sundays at 9:00"
FLAG = "--update-stores"

_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Collects card sale prices from the stores in Pricer once a week.</Description></RegistrationInfo>
  <Triggers><CalendarTrigger>
    <StartBoundary>{start}T09:00:00</StartBoundary>
    <ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><Sunday /></DaysOfWeek></ScheduleByWeek>
  </CalendarTrigger></Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT16H</ExecutionTimeLimit>
  </Settings>
  <Actions><Exec>
    <Command>{command}</Command>
    <Arguments>{arguments}</Arguments>
    <WorkingDirectory>{folder}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""


def supported() -> bool:
    return sys.platform == "win32"


def command() -> tuple[str, str, str]:
    """(program, arguments, folder) that run the update without a window."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        return str(exe), FLAG, str(exe.parent)
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return str(windowless if windowless.exists() else exe), f"-m pricer.gui {FLAG}", str(Path(__file__).resolve().parents[1])


def task_xml(today: dt.date | None = None) -> str:
    program, arguments, folder = command()
    return _XML.format(start=(today or dt.date.today()).isoformat(), command=escape(program),
                       arguments=escape(arguments), folder=escape(folder))


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def is_on() -> bool:
    return supported() and _schtasks("/Query", "/TN", TASK_NAME).returncode == 0


def turn_on() -> None:
    fd, name = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(name).write_text(task_xml(), encoding="utf-16")
        r = _schtasks("/Create", "/TN", TASK_NAME, "/XML", name, "/F")
    finally:
        Path(name).unlink(missing_ok=True)
    if r.returncode:
        raise OSError((r.stderr or r.stdout or "Windows refused the task").strip())


def turn_off() -> None:
    r = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    if r.returncode and is_on():
        raise OSError((r.stderr or r.stdout or "Windows refused").strip())
