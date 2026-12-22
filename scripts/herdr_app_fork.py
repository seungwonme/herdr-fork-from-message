#!/usr/bin/env python3
"""Plan a native Panel Fork for one terminal of the Herdr desktop app.

The desktop app has no plugin API, pane context or `HERDR_*` environment. A mod
asks `hc get <terminal> --json` for the source terminal and passes that JSON
here. This module answers with a plan: refuse, or the exact command and working
directory for the new pane. It never creates a pane and never sends input.

Session identity comes only from files the harness itself keeps for its live
process, never from the launch arguments (they are stale after `/clear`,
`/resume` and account copies):

* Claude Code writes `<config>/sessions/<pid>.json` for each interactive process.
* Codex holds `<codex home>/thread-writer-locks/<thread>.lock` open for every
  thread the process owns. After `/new` or `/resume` the earlier thread's lock
  stays held for minutes, so exactly one root thread must be held; otherwise the
  live thread is not provable.

Every other harness needs an identity that only the Herdr TUI integration or the
plugin's owner bridge provides, so it is refused before any pane exists.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Sequence
import uuid

import codex_cwd
from agent_contracts import AGENTS, OMITTED_VALUE_FLAGS, UNAVAILABLE, VALUE_FLAGS, ContractError, fork_launch, safe_launch_flags
from harness_identity import ForegroundNotReady, entrypoint_argv, select_process
from herdr_app_base import (LSOF, Refused, canonical_uuid, lsof_executable, lsof_paths, parse_start, process_start_utc,
                            require_directory)
import herdr_app_harnesses as others
from native_sessions import NativeSessionError

ROOT = Path(__file__).resolve().parents[1]
APP_AGENTS = ("claude", "codex", *others.HARNESSES)
# What the app reports in `status.app`. It is only a hint; the foreground process decides.
REPORTED_AGENT = {"claude-code": "claude", "claude": "claude", "codex": "codex", "grok": "grok", "antigravity": "agy"}
IDLE_STATES = ("idle", "done")
# The kinds of fork, as the TUI plugin's actions name them: `fork` (and `fork-down`, `fork-tab`: the destination is the
# mod's), `read-only` and `from-message`. The TUI plugin supports read-only for Claude, Codex and OMP and the earlier-message
# picker for Claude and Codex; the app has no OMP, so both are Claude and Codex here.
FORK_MODES = ("fork", "read-only", "message")
READ_ONLY_AGENTS = ("claude", "codex")
MESSAGE_AGENTS = ("claude", "codex")
# The keys the TUI plugin presses in the new pane once it is idle to open the agent's own earlier-message picker
# (`ForkWorkflow._picker`): Claude's rewind menu, Codex's transcript overlay in backtrack mode.
PICKER_KEYS = {"claude": ["esc", "esc"], "codex": ["ctrl+t", "esc"]}
UUID_RE = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
LOCK_RE = re.compile(rf"^(?P<home>/.+)/thread-writer-locks/(?P<id>{UUID_RE})\.lock$")
ROLLOUT_RE = re.compile(
    rf"^(?P<home>/.+)/sessions/(?:.+/)?rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-(?P<id>{UUID_RE})(?:_{UUID_RE})?\.jsonl$")
HEADER_LIMIT = 1 << 20


@dataclass(frozen=True)
class Plan:
    status: str  # ready | awaiting_selection | commit_required | refused
    agent: str | None = None
    argv: list[str] = field(default_factory=list)
    command: list[str] = field(default_factory=list)
    cwd: str | None = None
    reason: str | None = None
    source_session_id: str | None = None
    child_session_id: str | None = None
    source: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    mode: str | None = None  # what the plan read from the screen: Grok's and Antigravity's mode, or Cursor's `idle`
    fork_mode: str = "fork"  # the kind of fork this plan is for (FORK_MODES); the caller checks it came back as asked
    restrictions: str = ""  # what a read-only fork is limited to
    after_start_keys: list[str] = field(default_factory=list)  # keys for the new pane once idle (earlier-message picker)


def refused(reason: str, **extra: Any) -> Plan:
    return Plan(status="refused", reason=reason, **extra)


def launch_in(cwd: str, command: Sequence[str]) -> list[str]:
    """`pane.split` has no folder argument, so start the command from the source folder."""
    return ["/bin/sh", "-c", 'cd "$0" && exec "$@"', cwd, *command]


def source_summary(address: str, process: Mapping[str, Any], state: Any) -> dict[str, Any]:
    return {"terminal": address, "pid": process.get("pid"), "argv": process.get("argv"), "state": state}


def read_snapshot(raw: Any) -> tuple[str, dict[str, Any], dict[str, Any], Any]:
    """Validate the `hc get --json` object and return address, terminal, process, state."""
    if not isinstance(raw, dict):
        raise Refused("Terminal description is not an object")
    address = raw.get("address")
    if not isinstance(address, str) or not re.fullmatch(r"t[0-9a-z]+", address):
        raise Refused("Only terminals on this computer can be forked (remote machines are not supported)")
    if raw.get("state") != "live":
        raise Refused("The terminal is not running")
    process = raw.get("foreground")
    if not isinstance(process, dict) or type(process.get("pid")) is not int or process["pid"] <= 1:
        raise Refused("The terminal has no foreground process to identify")
    argv = process.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(item, str) for item in argv):
        raise Refused("The foreground process has no verifiable argv")
    status = raw.get("status") if isinstance(raw.get("status"), dict) else {}
    return address, raw, process, status


def identify(process: Mapping[str, Any], status: Mapping[str, Any],
             executable_of: Callable[[int], str] = lsof_executable) -> str:
    hint = REPORTED_AGENT.get(status.get("app")) if isinstance(status.get("app"), str) else None
    if others.may_be_harness(process):
        # The names Grok, Cursor Agent and Antigravity answer to overlap (`cursor-agent` can be a link to Grok's binary), so the
        # program the kernel started decides, not argv and not the name `hc` reports.
        found = others.program_product(process, executable_of)
        if found is None:
            raise Refused("The pane's program could not be verified as Grok, Cursor Agent or Antigravity, so it was not forked. "
                          "Nothing was started")
        if hint is not None and hint != found:
            raise Refused("The pane's reported agent does not match the program it runs. Nothing was started")
        return found
    try:
        product, _ = select_process([process], hint)
    except ForegroundNotReady:
        raise Refused("The focused pane is not running Claude Code, Codex, Grok, Cursor Agent or Antigravity") from None
    except ContractError:
        raise Refused("The focused pane's foreground process could not be identified as exactly one agent") from None
    return product


def require_supported(product: str) -> None:
    if product in APP_AGENTS:
        return
    if product in UNAVAILABLE:
        raise Refused(f"Automatic {AGENTS[product]} fork unavailable: {UNAVAILABLE[product]}. Source was not resumed or changed")
    raise Refused(
        f"{AGENTS.get(product, product)} cannot be forked from the Herdr app: its fork needs a trusted session ID "
        "that only the Herdr TUI integration or the plugin's owner bridge reports. Nothing was started")


def require_mode(mode: str, agent: str) -> None:
    """Refuse a kind of fork the harness does not support, before anything is planned, copied or branched."""
    if mode not in FORK_MODES:
        raise Refused(f"Unknown fork mode: {mode[:40]}")
    if mode == "read-only" and agent not in READ_ONLY_AGENTS:
        raise Refused(f"Read-only fork is not supported for {AGENTS.get(agent, agent)}: native guard support has not been verified "
                      "(the Herdr TUI plugin refuses it too). Nothing was started")
    if mode == "message" and agent not in MESSAGE_AGENTS:
        raise Refused(f"The earlier-message picker supports Claude Code and Codex only, not {AGENTS.get(agent, agent)} "
                      "(the Herdr TUI plugin refuses it too). Nothing was started")


def require_idle(state: Any) -> None:
    if state not in IDLE_STATES:
        shown = state if isinstance(state, str) else "not reported"
        raise Refused(f"The source must be idle or done before forking (state: {shown}). No input was sent")


# --- Permission options (app only) -----------------------------------------
#
# The TUI engine drops permission flags on purpose (`safe_launch_flags`). In the app the person chose
# to keep the source conversation's *current* permission mode in its fork. The launch arguments only
# say how the process started: the mode can have been narrowed since (Shift+Tab, /permissions), and
# copying the launch value would widen it. So the value comes from what the harness recorded at the
# source's last turn, and the launch arguments only decide which switches and options apply at all.
# This is the one place to change that.
PERMISSION_VALUE_FLAGS = {
    "claude": {"--permission-mode": "--permission-mode"},
    "codex": {"--sandbox": "--sandbox", "-s": "--sandbox",
              "--ask-for-approval": "--ask-for-approval", "-a": "--ask-for-approval"},
}
PERMISSION_BARE_FLAGS = {
    "claude": ("--allow-dangerously-skip-permissions",),
    "codex": ("--dangerously-bypass-approvals-and-sandbox",),
}
PERMISSION_VALUE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
CLAUDE_MODES = ("default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
# How much each Claude Code mode lets run without a prompt, narrowest first (Claude Code's "Choose a permission mode"
# page). `dontAsk` is first: it denies what would prompt, so what it runs unprompted (reads and pre-approved tools)
# is contained in every other mode's. `plan` blocks the file-edit tools until a plan is approved, where `default` asks
# for each edit; but a planning shell command can run unprompted, so the two are close and `default` is the safer
# one to call wider. `acceptEdits` adds edits and filesystem commands, `auto` leaves the review to a classifier, and
# `bypassPermissions` skips the checks. The order agrees with the coarser `GROK_LAUNCH_RANK` in herdr_app_harnesses.
CLAUDE_MODE_RANK = {"dontAsk": 0, "plan": 1, "default": 2, "acceptEdits": 3, "auto": 4, "bypassPermissions": 5}
# The values `codex fork --help` accepts in 0.179.0, and the sandbox policy types it can name.
CODEX_APPROVALS = ("on-request", "never")
CODEX_SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
TAIL_BYTES = 64 << 20


def declared_permission_options(agent: str, argv: Sequence[str]) -> tuple[dict[str, str], list[str]]:
    """The permission options the source was launched with: ({--flag: value}, [bare flags]).

    Prompts, credentials, session selectors and unknown flags are ignored, and an option's value is
    never read as a flag. A listed option with a missing or malformed value is refused: ignoring it
    would hide which permission options the source actually had."""
    values = PERMISSION_VALUE_FLAGS[agent]
    bare = PERMISSION_BARE_FLAGS[agent]
    found: dict[str, str] = {}
    switches: list[str] = []
    index = 1
    while index < len(argv):
        item = argv[index]
        if item == "--":
            break
        flag, separator, inline = item.partition("=")
        if flag in values:
            if separator:
                value = inline
            elif index + 1 < len(argv):
                index += 1
                value = argv[index]
            else:
                value = ""
            if not PERMISSION_VALUE_RE.fullmatch(value):
                raise Refused(f"Cannot read the source's {values[flag]}: its value is missing or malformed. Nothing was started")
            found[values[flag]] = value
        elif item in bare:
            if item not in switches:
                switches.append(item)
        elif (flag in VALUE_FLAGS[agent] or flag in OMITTED_VALUE_FLAGS) and not separator:
            # The value of another option (a prompt, a model name) must not be read as a flag.
            index += 1
        index += 1
    return found, switches


class BackwardLines:
    """Lines of a file, newest first, read backward in 1 MiB chunks and at most `limit` bytes in all.

    Transcripts and rollouts can be hundreds of megabytes and a long agent run can put tens of megabytes
    of tool output after the last message, so the scan stops as soon as the caller does. After the loop,
    `complete` says whether the start of the file was reached (false: older lines were not looked at)."""
    CHUNK = 1 << 20

    def __init__(self, path: Path | str, limit: int | None = None):
        self.path, self.limit, self.complete = path, limit or TAIL_BYTES, False

    def __iter__(self):
        try:
            with open(self.path, "rb") as stream:
                position = stream.seek(0, os.SEEK_END)
                budget, carry = self.limit, b""
                while position > 0 and budget > 0:
                    step = min(self.CHUNK, position, budget)
                    position -= step
                    budget -= step
                    stream.seek(position)
                    parts = (stream.read(step) + carry).split(b"\n")
                    carry = parts[0]  # whole only once the start of the file is reached
                    yield from reversed(parts[1:])
                if position == 0:
                    yield carry
                    self.complete = True
        except OSError:
            raise Refused("The source conversation's recorded permissions cannot be read") from None


def parse_timestamp(value: Any) -> datetime | None:
    """A transcript timestamp such as `2026-12-20T18:03:43.159Z` as naive UTC, or None.

    A value without a UTC offset is not trusted: guessing its zone could put an old entry after the start."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None
    return stamp.astimezone(timezone.utc).replace(tzinfo=None)


def claude_recorded_mode(transcript: Path | str, started: datetime) -> tuple[str | None, bool | None, tuple[str, str] | None]:
    """(mode, written since the process start, disagreement) from the transcript's `permissionMode` entries.

    The file is append-only, so the entry nearest the end, in file order, is the newest. Two entry types
    carry the field: `user` (each message, with a timestamp) and `permission-mode` (written in a block
    around each turn, with no timestamp). The mode is None when no entry carries one.

    The second value says whether this process wrote that entry, because a process that was resumed
    (`claude --resume`) has written nothing until its first message and the entry is an earlier process's,
    possibly in a wider mode than the one it was resumed with. Slash commands do write timestamped entries
    without a mode entry, so "something was written since the start" is not enough. The entry's own timestamp
    decides; without one, the nearest timestamped entry before it is a lower bound of its write time. It is
    None when that cannot be told: the timestamp is missing or unreadable, or the scan ended first.
    `started` has the one-second resolution of `ps`.

    The newest `user` entry and the newest `permission-mode` entry can disagree (see the README). When both were
    written since the start, the narrower of the two modes is returned and the third value is the pair
    (user mode, permission-mode mode); either mode that is not in `CLAUDE_MODE_RANK` is refused, because which
    is narrower cannot be told. In every other case the newest entry alone decides and the third value is None."""
    # Known limit (README): "after the start" is not "by this process". `/resume` inside a running process, or a
    # conversation open in two processes, can yield another process's mode; the transcript cannot tell them apart.
    lines = BackwardLines(transcript)
    entries: dict[str, list[Any]] = {}  # entry type -> [mode, written]; insertion order is newest first
    pending: list[str] = []  # entry types still waiting for a timestamp at or before their position
    for line in lines:
        has_mode = b'"permissionMode"' in line
        if not (has_mode and len(entries) < 2) and not (pending and b'"timestamp"' in line):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if has_mode and kind in ("user", "permission-mode") and kind not in entries and isinstance(record.get("permissionMode"), str):
            entries[kind] = [record["permissionMode"], None]
            pending.append(kind)
        if "timestamp" in record and (pending or has_mode):  # the mode entry's own, else the nearest one before it
            stamp = parse_timestamp(record["timestamp"])
            written = None if stamp is None else stamp >= started
            for waiting in pending:
                entries[waiting][1] = written
            # Entries before this one are not newer than it: once it is undated or from before the start, nothing
            # more can have been written since the start (an undated one is read as "unknown", as one entry was).
            if (pending and written is not True) or (stamp is not None and not written):
                break
            pending.clear()
        if len(entries) == 2 and not pending:
            break
    if not entries:
        if not lines.complete:
            raise Refused("The source's permission mode was not found in the last part of its transcript. Nothing was started")
        return None, None, None
    newest, newest_written = next(iter(entries.values()))
    if len(entries) == 2 and all(written is True for _, written in entries.values()):
        user, recorded = entries["user"][0], entries["permission-mode"][0]
        if user != recorded:
            if user not in CLAUDE_MODE_RANK or recorded not in CLAUDE_MODE_RANK:
                raise Refused(f"The source's transcript records two different permission modes ({user[:40]} and {recorded[:40]}) "
                              "and one of them is not one this fork knows, so the narrower cannot be told. Nothing was started")
            return min(user, recorded, key=CLAUDE_MODE_RANK.__getitem__), True, (user, recorded)
    return newest, newest_written, None


def claude_permission_flags(argv: Sequence[str], recorded: str | None, *, read_only: bool = False,
                            origin: str = "recorded", disagreement: tuple[str, str] | None = None) -> tuple[list[str], str]:
    """Flags and a note. The mode is the recorded one; the bypass switch only if the source had it.

    `disagreement` is the pair of modes (message, permission-mode entry) when `recorded` is the narrower of two that
    differ; it only changes the note.

    `origin` says how far the transcript can be trusted: "recorded" (this process wrote it), "restarted"
    (nothing written since this process started, so the transcript's mode belongs to an earlier process) or
    "unknown" (timestamps missing or unreadable). Without a trustworthy record the launch `--permission-mode`
    is the only statement of the mode, and dropping it would start the fork at the configured default,
    which can be wider."""
    if read_only:
        return [], "read-only forks do not inherit permission options"
    declared, switches = declared_permission_options("claude", argv)
    if origin != "recorded" or recorded is None:
        launched = declared.get("--permission-mode")
        because = {"recorded": "its transcript records none yet",
                   "restarted": "this Claude process has not written to the transcript since it started, so the recorded mode is an earlier process's",
                   "unknown": "the transcript's timestamps could not be compared with the process start"}[origin]
        if launched is None:
            if origin == "unknown":
                raise Refused("Cannot tell whether the transcript's permission mode is from this Claude process, and no launch "
                              "permission mode was declared. Nothing was started")
            return switches, f"no permission mode to copy ({because}), so the fork uses your configured default"
        if launched not in CLAUDE_MODES:
            raise Refused(f"The source's launch permission mode ({launched[:40]}) is not one this fork knows. Nothing was started")
        return ["--permission-mode", launched, *switches], f"permission mode {launched} from the source's launch options, because {because}"
    if recorded not in CLAUDE_MODES:
        raise Refused(f"The source's recorded permission mode ({recorded[:40]}) is not one this fork knows. Nothing was started")
    if recorded == "bypassPermissions" and not (switches or declared.get("--permission-mode") == "bypassPermissions"):
        raise Refused("The source's transcript records bypassPermissions, but it was not launched with a bypass option, "
                      "so that mode cannot be verified. Nothing was started")
    if disagreement is not None:
        user, entry = disagreement
        return ["--permission-mode", recorded, *switches], (
            f"permission mode {recorded}, the narrower of two modes the source's transcript last recorded since this process started "
            f"(its newest message says {user}, its newest permission-mode entry says {entry}); the fork keeps the narrower one")
    return ["--permission-mode", recorded, *switches], f"permission mode {recorded}, as the source's transcript last recorded it"


def codex_recorded_policy(rollout: Path | str) -> tuple[str, str] | None:
    """(approval policy, sandbox type) of the newest `turn_context` of the rollout, or None."""
    lines = BackwardLines(rollout)
    for line in lines:
        if b'"turn_context"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("type") != "turn_context" or not isinstance(record.get("payload"), dict):
            continue
        payload = record["payload"]
        approval = payload.get("approval_policy")
        sandbox = payload.get("sandbox_policy")
        sandbox = sandbox.get("type") if isinstance(sandbox, dict) else None
        if approval not in CODEX_APPROVALS or sandbox not in CODEX_SANDBOXES:
            raise Refused("The source's recorded approval policy or sandbox is not one this fork can pass on. Nothing was started")
        return approval, sandbox
    if not lines.complete:
        raise Refused("The source's permissions were not found in the last part of its conversation file. Nothing was started")
    return None


def codex_permission_flags(argv: Sequence[str], recorded: tuple[str, str] | None, *, read_only: bool = False) -> tuple[list[str], str]:
    """Flags and a note. A recorded policy is always passed on, even when the source was launched without
    permission options: it may have relied on the configuration and been narrowed in the session since
    (/approvals), and the fork would otherwise start at the configured, possibly wider, policy."""
    if read_only:
        return [], "read-only forks do not inherit permission options"
    declared, switches = declared_permission_options("codex", argv)
    if recorded is None:
        # No turn recorded: only the launch options say anything. They are passed on as given (never the
        # bypass switch, which nothing can confirm); with none, the fork reads the configuration like the source did.
        flags: list[str] = []
        for flag, allowed in (("--ask-for-approval", CODEX_APPROVALS), ("--sandbox", CODEX_SANDBOXES)):
            if flag in declared:
                if declared[flag] not in allowed:
                    raise Refused(f"The source's launch {flag} value ({declared[flag][:40]}) is not one this fork can pass on. Nothing was started")
                flags += [flag, declared[flag]]
        if flags:
            return flags, "no turn is recorded in the source's conversation file, so the fork uses the permission options the source was launched with"
        return [], "no turn is recorded in the source's conversation file and no permission option was declared, so the fork uses your configured permissions"
    approval, sandbox = recorded
    bypass = "--dangerously-bypass-approvals-and-sandbox"
    if bypass in switches and approval == "never" and sandbox == "danger-full-access":
        return [bypass], "bypass, still the source's recorded policy"
    return ["--ask-for-approval", approval, "--sandbox", sandbox], f"approval {approval} and sandbox {sandbox}, as the source's last turn recorded them"


# --- Claude Code -----------------------------------------------------------

def claude_config_dir(env: Mapping[str, str]) -> Path:
    configured = env.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(configured) if configured else Path.home() / ".claude"


def claude_project_dir(cwd: str) -> str:
    """Claude names a project folder after its working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def read_claude_session(config: Path, pid: int, start_time: Callable[[int], str]) -> dict[str, Any]:
    path = config / "sessions" / f"{pid}.json"
    try:
        with path.open(encoding="utf-8") as stream:
            record = json.loads(stream.read(65536))
    except (OSError, ValueError):
        raise Refused("No live Claude session file for this process. Nothing was started") from None
    if not isinstance(record, dict) or record.get("pid") != pid:
        raise Refused("The Claude session file does not belong to this process")
    if record.get("kind") != "interactive":
        raise Refused("Only an interactive Claude session can be forked")
    try:
        started = start_time(pid)
    except (OSError, subprocess.SubprocessError):
        raise Refused("The Claude process is no longer running") from None
    recorded = parse_start(record.get("procStart"))
    if recorded is None or recorded != parse_start(started):
        raise Refused("The Claude session file is stale (process start time differs)")
    if record.get("status") != "idle":
        raise Refused(f"Claude is not idle (session status: {record.get('status')}). No input was sent")
    record["sessionId"] = canonical_uuid(record.get("sessionId"))
    record["cwd"] = require_directory(record.get("cwd"), "The Claude session's working directory")
    return record


def plan_claude(process: Mapping[str, Any], env: Mapping[str, str], start_time: Callable[[int], str], *,
                read_only: bool = False) -> tuple[str, str, str, list[str], str, str]:
    """Return (source id, child id, cwd, command, note, restrictions)."""
    config = claude_config_dir(env)
    session = read_claude_session(config, process["pid"], start_time)
    session_id, cwd = session["sessionId"], session["cwd"]
    transcript = config / "projects" / claude_project_dir(cwd) / f"{session_id}.jsonl"
    if not transcript.is_file():
        raise Refused("This Claude conversation has no saved messages yet, so there is nothing to fork")
    launch = fork_launch("claude", session_id, entrypoint_argv(dict(process)), {}, read_only=read_only,
                         bridge=ROOT / "scripts/runtime_bridge.ts", omp_overlay=ROOT / "scripts/read-only-omp.yml")
    child_id = str(uuid.uuid4())
    argv = entrypoint_argv(dict(process))
    if read_only:
        # The restrictions are the whole permission set: no recorded mode is read or copied, so nothing can widen them.
        flags, note = claude_permission_flags(argv, None, read_only=True)
    else:
        # read_claude_session verified procStart against ps, so it parses.
        recorded, written, disagreement = claude_recorded_mode(transcript, parse_start(session["procStart"]))
        origin = "recorded" if written or recorded is None else "unknown" if written is None else "restarted"
        flags, note = claude_permission_flags(argv, recorded if origin == "recorded" else None, origin=origin, disagreement=disagreement)
    command = [*launch.argv, *flags, "--session-id", child_id]
    # The session file is the only identity source: confirm it did not change while planning.
    again = read_claude_session(config, process["pid"], start_time)
    if again["sessionId"] != session_id or again["cwd"] != cwd:
        raise Refused("The Claude conversation changed while planning the fork")
    return session_id, child_id, cwd, command, note, launch.restrictions if read_only else ""


# --- Codex -----------------------------------------------------------------

def rollout_header(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as stream:
            line = stream.readline(HEADER_LIMIT)
        record = json.loads(line)
    except (OSError, ValueError):
        raise Refused("A Codex conversation file held by the process cannot be read") from None
    payload = record.get("payload") if isinstance(record, dict) and record.get("type") == "session_meta" else None
    if not isinstance(payload, dict):
        raise Refused("A Codex conversation file held by the process has no session header")
    return payload


def codex_home(env: Mapping[str, str]) -> Path:
    configured = env.get("CODEX_HOME", "").strip()
    return Path(configured) if configured else Path.home() / ".codex"


def held_codex_threads(paths: Sequence[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Return ({thread: codex home} for locks, {thread: rollout path}) among held files."""
    locks: dict[str, str] = {}
    rollouts: dict[str, str] = {}
    for path in paths:
        lock = LOCK_RE.match(path)
        if lock:
            locks[lock["id"].lower()] = lock["home"]
            continue
        rollout = ROLLOUT_RE.match(path)
        if rollout:
            rollouts[rollout["id"].lower()] = path
    return locks, rollouts


def live_codex_thread(paths: Sequence[str], env: Mapping[str, str]) -> tuple[str | None, int]:
    """The one root thread the process owns, and how many root threads it holds.

    The thread is None unless exactly one is held, because `/new` and `/resume` leave the
    earlier thread's lock held for a while and nothing says which one is live."""
    locks, rollouts = held_codex_threads(paths)
    roots: list[str] = []
    for thread, home in locks.items():
        rollout = rollouts.get(thread)
        if rollout is not None:
            header = rollout_header(rollout)
            if str(header.get("id", "")).lower() != thread:
                raise Refused("A Codex conversation file does not match its thread lock")
            if header.get("thread_source") == "subagent":
                continue
        roots.append(thread)
    if len(roots) != 1:
        return None, len(roots)
    thread = roots[0]
    if Path(locks[thread]).resolve() != codex_home(env).resolve():
        raise Refused("The Codex process uses a different CODEX_HOME than the new pane would; the fork would not find the conversation")
    if thread not in rollouts:
        raise Refused("This Codex conversation has no saved messages yet, so there is nothing to fork")
    return thread, 1


def codex_options(process: Mapping[str, Any]) -> list[str]:
    """Launch arguments without Herdr's own `--no-daemon`; empty means a plain `codex`."""
    argv = entrypoint_argv(dict(process))
    return [item for item in argv[1:] if item != "--no-daemon"]


def codex_mcp_servers(argv: Sequence[str], cwd: str, env: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """The MCP servers Codex would load for these launch options, as (name, transport): a read-only fork disables each one.

    The same query as the TUI plugin (`ForkWorkflow._codex_mcp`). It runs in the source's folder with the environment the fork
    gets, because a project's `.codex/config.toml` can define servers: asked anywhere else, the list would miss the ones the
    fork (started in that folder) loads and never disables. The profile is the one launch option that changes the list.
    An entry that cannot be read as a name and a transport is refused, not skipped: it could be a server left enabled."""
    try:
        flags = safe_launch_flags("codex", argv)
        profile = [part for index in range(0, len(flags), 2) if flags[index] in ("--profile", "-p") for part in flags[index:index + 2]]
        result = subprocess.run(["codex", *profile, "mcp", "list", "--json"], capture_output=True, text=True, check=True, timeout=15,
                                cwd=cwd, env={**os.environ, **(env or {})})
        entries = json.loads(result.stdout)
        if not isinstance(entries, list):
            raise ValueError("expected an MCP list")
        servers = []
        for entry in entries:
            transport = entry.get("transport") if isinstance(entry, dict) else None
            name = entry.get("name") if isinstance(entry, dict) else None
            kind = transport.get("type") if isinstance(transport, dict) else None
            if not isinstance(name, str) or not name or not isinstance(kind, str) or not kind:
                raise ValueError("unreadable MCP entry")
            servers.append((name, kind))
        return servers
    except (OSError, ValueError, TypeError, ContractError, subprocess.SubprocessError):
        raise Refused("Cannot enumerate the configured Codex MCP servers, so a read-only fork cannot disable them. Nothing was started") from None


def plan_codex(process: Mapping[str, Any], env: Mapping[str, str], list_paths: Callable[[int], list[str]], *,
               read_only: bool = False, picker_allowed: bool = True,
               mcp_servers: Callable[[Sequence[str], str, Mapping[str, str]], list[tuple[str, str]]] = codex_mcp_servers,
               ) -> tuple[str | None, str, list[str], bool, str, str]:
    """Return (source id, cwd, command, picker, note, restrictions). The app starts Codex with --no-daemon, so the fork does too.

    `picker_allowed` is false for the kinds of fork that need a proven source thread: Codex's own picker would start the child
    with its native permissions and without the restrictions or the earlier-message keys."""
    cwd = require_directory(process.get("cwd"), "The Codex working directory")
    paths = list_paths(process["pid"])
    thread, held = live_codex_thread(paths, env)
    if thread is None:
        if codex_options(process):
            if held:
                raise Refused("This Codex process holds several conversations (after /new, /resume or sub-agents), so which one "
                              "is live cannot be proven. Nothing was started")
            raise Refused("No Codex conversation is held by this process (a shared Codex daemon owns it), so its live "
                          "conversation cannot be proven. Nothing was started")
        if not picker_allowed:
            raise Refused("No live Codex conversation was proven for this pane, and Codex's own fork picker would start the fork "
                          "without the read-only restrictions or the message picker. Use the plain fork. Nothing was started")
        # A plain codex has no launch arguments to lose: the native picker lets the person choose.
        return None, cwd, ["codex", "--no-daemon", "fork"], True, "no live Codex conversation was proven; choose the source in Codex's fork picker", ""
    argv = entrypoint_argv(dict(process))
    if read_only:
        # One folder for the whole read-only fork: the one the MCP servers are listed in, the one the child starts in and is told
        # (`--cd`), and the one the conversation was recorded in. If they could differ, the child could load a server never listed.
        try:
            cwd = codex_cwd.effective_dir(argv, cwd)
            codex_cwd.require_same_dir(cwd, held_codex_threads(paths)[1][thread])
        except codex_cwd.CwdError as exc:
            raise Refused(f"{exc}. Nothing was started") from None
    servers = mcp_servers(argv, cwd, env) if read_only else []
    launch = fork_launch("codex", thread, argv, {}, read_only=read_only, mcp_servers=servers,
                         bridge=ROOT / "scripts/runtime_bridge.ts", omp_overlay=ROOT / "scripts/read-only-omp.yml")
    if read_only:
        flags, note = codex_permission_flags(argv, None, read_only=True)
        flags = [*flags, "--cd", cwd]
    else:
        rollout = held_codex_threads(paths)[1][thread]
        flags, note = codex_permission_flags(argv, codex_recorded_policy(rollout))
    command = ["codex", "--no-daemon", *launch.argv[1:], *flags]
    # The held files are the only identity source: confirm them again after building the command.
    if live_codex_thread(list_paths(process["pid"]), env)[0] != thread:
        raise Refused("The Codex conversation changed while planning the fork")
    return thread, cwd, command, False, note, launch.restrictions if read_only else ""


# --- Entry points ----------------------------------------------------------

def plan_fork(raw: Any, env: Mapping[str, str] | None = None, *,
              start_time: Callable[[int], str] = process_start_utc,
              list_paths: Callable[[int], list[str]] = lsof_paths,
              executable_of: Callable[[int], str] = lsof_executable,
              commit: bool = False,
              now: Callable[[], float] = time.time,
              cursor_copy: Callable[..., str] = others.cursor_fork,
              agy_branch: Callable[..., str] = others.agy_fork,
              screen: str | None = None,
              mode: str = "fork",
              codex_mcp: Callable[[Sequence[str], str, Mapping[str, str]], list[tuple[str, str]]] = codex_mcp_servers) -> Plan:
    """Plan the fork of one terminal. Cursor and Antigravity forks need a copy made first: without `commit` that copy is
    not made and the plan is `commit_required`; with it the copy exists and the plan is `ready`.

    `mode` is the kind of fork (FORK_MODES). A kind the harness does not support is refused before any copy or branch is made."""
    environment = os.environ if env is None else env
    source: dict[str, Any] = {}
    agent: str | None = None
    try:
        address, terminal, process, status = read_snapshot(raw)
        source = source_summary(address, process, status.get("state"))
        agent = identify(process, status, executable_of)
        require_supported(agent)
        require_mode(mode, agent)
        state = status.get("state")
        if not (agent == "cursor" and state is None):  # Cursor reports nothing; its planner checks the chat's files
            require_idle(state)
        keys = PICKER_KEYS[agent] if mode == "message" else []
        if agent == "claude":
            source_id, child_id, cwd, command, note, restrictions = plan_claude(process, environment, start_time, read_only=mode == "read-only")
            return Plan("ready", agent, launch_in(cwd, command), command, cwd, None, source_id, child_id, source, note,
                        fork_mode=mode, restrictions=restrictions, after_start_keys=keys)
        if agent == "codex":
            source_id, cwd, command, picker, note, restrictions = plan_codex(
                process, environment, list_paths, read_only=mode == "read-only", picker_allowed=mode == "fork", mcp_servers=codex_mcp)
            return Plan("awaiting_selection" if picker else "ready", agent, launch_in(cwd, command), command, cwd, None,
                        source_id, None, source, note, fork_mode=mode, restrictions=restrictions, after_start_keys=keys)
        if agent == "grok":
            planned = others.plan_grok(process, list_paths, start_time, executable_of(process["pid"]), environment, screen)
        elif agent == "cursor":
            planned = others.plan_cursor(process, state, list_paths, commit, now, cursor_copy, screen)
        else:
            planned = others.plan_agy(process, list_paths, commit, environment, executable_of(process["pid"]), screen, agy_branch)
        if planned.commit_required:
            return Plan("commit_required", agent, [], [], planned.cwd, None, planned.source_id, None, source, planned.note,
                        planned.mode)
        return Plan("ready", agent, launch_in(planned.cwd, planned.command), planned.command, planned.cwd, None,
                    planned.source_id, planned.child_id, source, planned.note, planned.mode)
    except (Refused, ContractError, NativeSessionError) as exc:
        return refused(str(exc), agent=agent, source=source)


def hc_executable(env: Mapping[str, str]) -> str:
    for candidate in (env.get("HC_BIN"), shutil.which("hc"), str(Path.home() / ".local/bin/hc")):
        if candidate and Path(candidate).is_file():
            return candidate
    raise Refused("hc was not found")


def fetch_snapshot(address: str, env: Mapping[str, str]) -> Any:
    try:
        result = subprocess.run([hc_executable(env), "get", address, "--json"], capture_output=True, text=True,
                                check=True, timeout=15)
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refused(f"Cannot read terminal {address} from herdr-core") from None


def fetch_screen(address: str, env: Mapping[str, str]) -> str | None:
    try:
        return subprocess.run([hc_executable(env), "read", address], capture_output=True, text=True, check=True,
                              timeout=15).stdout
    except (OSError, ValueError, subprocess.SubprocessError, Refused):
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan a native Panel Fork for a Herdr desktop-app terminal")
    parser.add_argument("command", choices=("plan",))
    parser.add_argument("--screen", default=None,
                        help="the text of the source terminal's screen (`hc read`); Grok and Antigravity modes are read from it")
    parser.add_argument("--mode", choices=FORK_MODES, default="fork",
                        help="fork (default), read-only (Claude Code and Codex) or message (Claude Code and Codex: the new pane "
                             "also gets keys that open the earlier-message picker)")
    parser.add_argument("--commit", action="store_true",
                        help="make the copy a Cursor or Antigravity fork needs (without it nothing is written)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--snapshot-json", help="the source terminal as printed by `hc get <terminal> --json`")
    group.add_argument("--terminal", help="read the terminal with hc (uses this process's HC_SESSION)")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        plan = refused("Panel Fork needs Python 3.10 or newer; install one and point the mod at it")
    else:
        try:
            raw = json.loads(args.snapshot_json) if args.snapshot_json else fetch_snapshot(args.terminal, os.environ)
            screen = args.screen
            if screen is None and args.terminal:
                screen = fetch_screen(args.terminal, os.environ)
            plan = plan_fork(raw, commit=args.commit, screen=screen, mode=args.mode)
        except Refused as exc:
            plan = refused(str(exc))
        except ValueError:
            plan = refused("The terminal description is not valid JSON")
    print(json.dumps(asdict(plan), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
