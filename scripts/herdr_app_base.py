"""Shared primitives of the Herdr desktop app fork engine: the refusal type and process evidence helpers.

They live apart from `herdr_app_fork.py` so the harness modules can use them without importing the engine.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
from typing import Any
import uuid

LSOF = "/usr/sbin/lsof"


class Refused(Exception):
    """The fork cannot be planned safely. The message is shown to the person."""


def canonical_uuid(value: Any) -> str:
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise Refused("The harness reported a session ID that is not a UUID") from None
    if str(parsed) != str(value).lower():
        raise Refused("The harness reported a noncanonical session ID")
    return str(parsed)


def require_directory(path: Any, what: str) -> str:
    if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_dir():
        raise Refused(f"{what} is unavailable")
    return path


def process_start_utc(pid: int) -> str:
    """The process start time as Claude records it: `ps` lstart in the C locale and UTC."""
    result = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True,
                            timeout=5, env={"LC_ALL": "C", "TZ": "UTC", "PATH": "/bin:/usr/bin"})
    return " ".join(result.stdout.split())


def parse_start(text: Any) -> datetime | None:
    """Parse `ps` lstart text such as `Sun Dec 20 16:59:54 2026`; day padding does not matter."""
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None


def lsof_paths(pid: int) -> list[str]:
    """Absolute paths of the files a process holds open, from lsof's field output."""
    try:
        result = subprocess.run([LSOF, "-p", str(pid), "-Fn", "-a", "-d", "0-9999"],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Refused("Cannot list the files held by the process (lsof failed)") from None
    if result.returncode not in (0, 1):
        raise Refused("Cannot list the files held by the process (lsof failed)")
    return [line[1:] for line in result.stdout.splitlines() if line.startswith("n/")]


def lsof_executable(pid: int) -> str:
    """The file the process was started from (lsof's first `txt` entry), the kernel's answer, not argv's.

    A symlink named `cursor-agent` can lead to Grok, so the name in argv proves nothing."""
    try:
        result = subprocess.run([LSOF, "-a", "-p", str(pid), "-d", "txt", "-Fn"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Refused("Cannot look up the program the pane is running (lsof failed). Nothing was started") from None
    for line in result.stdout.splitlines():
        if line.startswith("n/"):
            return line[1:]
    raise Refused("Cannot look up the program the pane is running. Nothing was started")
