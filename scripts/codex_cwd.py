"""Which folder a read-only Codex fork works in, and the proof that the conversation was recorded there.

A read-only fork disables the MCP servers `codex mcp list` names, and that list depends on the folder it is asked in (a trusted
project's `.codex/config.toml` adds servers). The fork has to start in that same folder, so one folder is decided here, asked
about, passed to the fork as `--cd`, and compared with the folder the conversation recorded.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Sequence

from agent_contracts import OMITTED_VALUE_FLAGS, VALUE_FLAGS

TAIL_BYTES = 8 << 20
HEADER_LIMIT = 1 << 20


class CwdError(Exception):
    """The folder cannot be decided or proven. The message is shown to the person."""


def effective_dir(argv: Sequence[str], cwd: str) -> str:
    """The folder the source Codex works in: its last `-C`/`--cd`, else the process folder. A relative `--cd` is refused:
    it was relative to a folder the process has since left, so it cannot be resolved now."""
    chosen = None
    index = 1
    while index < len(argv):
        item = argv[index]
        if item == "--":
            break
        flag, separator, inline = item.partition("=")
        if flag in ("-C", "--cd"):
            if separator:
                chosen = inline
            elif index + 1 < len(argv):
                index += 1
                chosen = argv[index]
            else:
                raise CwdError("The source's --cd has no value")
        elif item.startswith("-C") and not item.startswith("--") and len(item) > 2:
            chosen = item[2:]
        elif (flag in VALUE_FLAGS["codex"] or flag in OMITTED_VALUE_FLAGS) and not separator:
            index += 1  # the value of another option is never read as a flag
        index += 1
    directory = cwd if chosen is None else chosen
    if not isinstance(directory, str) or not os.path.isabs(directory) or not os.path.isdir(directory):
        raise CwdError("The source's working folder is not an existing absolute folder (a relative --cd cannot be resolved now)")
    return directory


def _tail_lines(path: Path | str) -> tuple[list[bytes], bool]:
    """Lines of the last TAIL_BYTES of the file, newest first, and whether the start of the file is among them."""
    try:
        with open(path, "rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            start = max(0, size - TAIL_BYTES)
            stream.seek(start)
            lines = stream.read().split(b"\n")
    except OSError:
        raise CwdError("The source conversation's recorded folder cannot be read") from None
    if start:
        lines = lines[1:]  # the first line is cut
    return lines[::-1], start == 0


def recorded_dir(rollout: Path | str) -> str:
    """The folder the conversation last recorded: the newest `turn_context` `cwd`, else the `session_meta` `cwd`."""
    lines, complete = _tail_lines(rollout)
    for line in lines:
        if b'"turn_context"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        payload = record.get("payload") if isinstance(record, dict) and record.get("type") == "turn_context" else None
        if isinstance(payload, dict) and isinstance(payload.get("cwd"), str):
            return payload["cwd"]
    if not complete:
        raise CwdError("The source's recorded folder was not found in the last part of its conversation file")
    try:
        with open(rollout, encoding="utf-8") as stream:
            record: Any = json.loads(stream.readline(HEADER_LIMIT))
    except (OSError, ValueError):
        raise CwdError("The source conversation's recorded folder cannot be read") from None
    payload = record.get("payload") if isinstance(record, dict) and record.get("type") == "session_meta" else None
    if not isinstance(payload, dict) or not isinstance(payload.get("cwd"), str):
        raise CwdError("The source conversation records no working folder")
    return payload["cwd"]


def require_same_dir(directory: str, rollout: Path | str) -> None:
    recorded = recorded_dir(rollout)
    if os.path.realpath(recorded) != os.path.realpath(directory):
        raise CwdError(f"The source conversation was recorded in {recorded[:200]}, not in the folder the read-only fork would use "
                       f"({directory[:200]}), so the MCP servers to disable cannot be proven")
