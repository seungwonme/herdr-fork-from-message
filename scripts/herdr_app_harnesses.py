"""Grok, Cursor Agent and Antigravity (agy) for the Herdr desktop app fork engine.

The app has no trusted session ID from a Herdr integration. Each harness is identified from evidence its
own live process leaves, never from argv (`--resume` is stale after `/new` and is the *parent* of a fork) and
never by "the newest session of this folder":

* Grok: a row of `<grok home>/active_sessions.json` keyed by the process (pid and start stamp), confirmed by the
  `agent-host/session-leases/<session>.lock` the process holds open. Exactly one of each, naming one session.
* Cursor Agent: the `chats/<workspace>/<chat>/store.db` the process holds open, exactly one.
* Antigravity: the `presence/<conversation>.lock` the process holds open, exactly one.

The harness is told apart by the program the kernel started (lsof `txt`), because `cursor-agent` can be a
symlink to Grok's binary.

Permissions follow one rule: copy the source's current permission state, never widen it. A state the harness
records (Grok's picked mode, Cursor's store metadata) wins over launch options; where nothing is recorded
(Antigravity), the live launch options are copied. A value this module does not know is refused.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence

from agent_contracts import ContractError, fork_launch, safe_launch_flags
from cursor_store import MAX_STORE_BYTES, _read_regular, _read_meta, _workspace_bucket, cursor_fork
from herdr_app_base import Refused, canonical_uuid, parse_start, require_directory
from native_sessions import NativeSessionError, _StdioJsonRpc

UUID_RE = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
HARNESSES = ("grok", "cursor", "agy")
NAMES = {"grok": "Grok", "cursor": "Cursor Agent", "agy": "Antigravity"}
QUIET_SECONDS = 5.0
EMPTY_ROOT = hashlib.sha256(b"").hexdigest()
ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Planned:
    """What a harness planner decided. `command` is empty until the fork exists (`commit_required`)."""
    source_id: str
    child_id: str | None
    cwd: str
    command: list[str]
    note: str
    commit_required: bool = False


# --- Which harness the pane runs -----------------------------------------------------------------------------

def program_product(process: Mapping[str, Any], executable_of: Callable[[int], str]) -> str | None:
    """The harness a foreground process is, from the program it was started from. None: not one of these."""
    program = Path(executable_of(process["pid"]))
    lowered = str(program).lower()
    argv = [item for item in process.get("argv", []) if isinstance(item, str)]
    if program.name.startswith("agent-host") and "grok" in lowered:
        return "grok"
    if program.name == "antigravity" and "antigravity" in str(program.parent).lower():
        return "agy"
    if (program.name in ("node", "cursor-agent") and ("cursor-cli" in lowered or "cursor-agent" in lowered)
            and any(item.endswith("index.js") and ("cursor-cli" in item or "cursor-agent" in item) for item in argv)):
        return "cursor"
    return None


def may_be_harness(process: Mapping[str, Any]) -> bool:
    """Whether a name on the process is one of these harnesses' names. Only then is the program looked up.

    Antigravity's program is `antigravity`, a name the TUI's table does not know, and `cursor-agent` and `agent` can
    be links to Grok's binary."""
    argv = process.get("argv")
    names = [process.get("name")]
    if isinstance(argv, list) and argv and isinstance(argv[0], str):
        names.append(Path(argv[0]).name)
    return any(isinstance(name, str) and (name.lower() in ("grok", "cursor-agent", "agent", "agy", "antigravity")
                                          or name.startswith("agent-host")) for name in names)


def search_dirs(env: Mapping[str, str]) -> list[str]:
    """Where a launcher name may live: the PATH the engine has plus the places these harnesses install to.

    A GUI app's PATH is minimal, so the usual install folders are added."""
    home = Path.home()
    found = [d for d in env.get("PATH", "").split(os.pathsep) if os.path.isabs(d)]
    for folder in (home / ".local/bin", home / ".grok/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if str(folder) not in found:
            found.append(str(folder))
    return found


def runnable(path: str) -> bool:
    return os.path.isabs(path) and Path(path).name not in ("node", "bun") and os.path.isfile(path) and os.access(path, os.X_OK)


def absolute_program(process: Mapping[str, Any], what: str, executable: str | None = None, env: Mapping[str, str] | None = None,
                     same_file: bool = False) -> str:
    """The command to start for the fork: an absolute path, never a bare name.

    A shell starts `grok` with `argv[0]` set to the bare name, and a bare `cursor-agent` can resolve to Grok on a PATH that
    has Grok's links first. With `same_file`, the path must be the very file the kernel started (symlinks resolved), found
    by the launcher's name in the usual folders when argv has only the name. Without it, only an absolute `argv[0]` is
    used, because the program the kernel started (Cursor's `node`) is not the launcher."""
    argv = process.get("argv")
    program = argv[0] if isinstance(argv, list) and argv and isinstance(argv[0], str) else ""
    if same_file and executable is not None:
        verified = os.path.realpath(executable)
        name = Path(program).name
        candidates = [program] if os.path.isabs(program) else [os.path.join(d, name) for d in search_dirs(env or {})] if name else []
        for candidate in candidates:
            if runnable(candidate) and os.path.realpath(candidate) == verified:
                return candidate
    elif runnable(program):
        return program
    raise Refused(f"The path {what} was started from is no longer available, so the fork cannot start it. Nothing was started")


# --- Permission options from the live launch arguments ---------------------------------------------------------

@dataclass(frozen=True)
class Option:
    names: tuple[str, ...]
    canonical: str
    values: tuple[str, ...] | re.Pattern[str] | None  # None: a switch without a value


RULE = re.compile(r"[\x20-\x7e]{1,300}")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
TOOLS = re.compile(r"[A-Za-z0-9_.*:,-]{1,300}")
OPTIONS = {
    "grok": (
        Option(("--always-approve", "--yolo"), "--always-approve", None),
        Option(("--permission-mode",), "--permission-mode",
               ("default", "acceptEdits", "auto", "dontAsk", "bypassPermissions", "plan")),
        Option(("--sandbox",), "--sandbox", WORD),
        Option(("--allow", "--allowedTools", "--allowed-tools"), "--allow", RULE),
        Option(("--deny", "--disallowedTools"), "--deny", RULE),
        Option(("--tools",), "--tools", TOOLS),
        Option(("--disallowed-tools",), "--disallowed-tools", TOOLS),
    ),
    "cursor": (
        Option(("--sandbox",), "--sandbox", ("enabled", "disabled")),
        Option(("--approve-mcps",), "--approve-mcps", None),
    ),
    "agy": (
        Option(("--dangerously-skip-permissions",), "--dangerously-skip-permissions", None),
        Option(("--mode",), "--mode", ("accept-edits", "auto", "plan")),
        Option(("--sandbox",), "--sandbox", None),
    ),
}


def launch_permission_options(agent: str, argv: Sequence[str]) -> list[str]:
    """The permission options on the source's launch arguments, in order, with their canonical spelling.

    The values of other options are skipped so a prompt or model name cannot pass for a switch. A listed option
    with a missing, malformed or unknown value is refused: skipping it would hide a permission the source has."""
    from agent_contracts import OMITTED_VALUE_FLAGS, VALUE_FLAGS
    table = {name: option for option in OPTIONS[agent] for name in option.names}
    found: list[str] = []
    index = 1
    while index < len(argv):
        item = argv[index]
        if item == "--":
            break
        # Antigravity is a Go program: `-mode` and `--mode` both work.
        flag, separator, inline = item.partition("=")
        if agent == "agy" and flag.startswith("-") and not flag.startswith("--") and len(flag) > 2:
            flag = "-" + flag
        option = table.get(flag)
        if option is not None:
            if option.values is None:
                if separator and inline not in ("", "true"):
                    raise Refused(f"Cannot read the source's {option.canonical}: its value is not a switch. Nothing was started")
                found.append(option.canonical)
            else:
                if separator:
                    value = inline
                elif index + 1 < len(argv):
                    index += 1
                    value = argv[index]
                else:
                    value = ""
                ok = value in option.values if isinstance(option.values, tuple) else bool(option.values.fullmatch(value))
                if not ok:
                    raise Refused(f"Cannot read the source's {option.canonical}: its value is missing or unknown. Nothing was started")
                found.extend((option.canonical, value))
        elif (flag in VALUE_FLAGS[agent] or flag in OMITTED_VALUE_FLAGS) and not separator:
            index += 1
        index += 1
    return found


# --- Grok ---------------------------------------------------------------------------------------------------------

GROK_LEASE = re.compile(rf"^(?P<home>/.+)/agent-host/session-leases/(?P<id>{UUID_RE})\.lock$")
GROK_MODES = ("default", "plan", "ask")


def plan_grok(process: Mapping[str, Any], list_paths: Callable[[int], list[str]], start_time: Callable[[int], str],
              executable: str, env: Mapping[str, str]) -> Planned:
    pid = process["pid"]
    cwd = require_directory(process.get("cwd"), "The Grok working directory")
    leases = [match for path in list_paths(pid) if (match := GROK_LEASE.match(path))]
    if len(leases) != 1:
        if leases:
            raise Refused("This Grok process holds several conversations (after /new, /resume, /fork or sub-agents), so which one "
                          "is live cannot be proven. Nothing was started")
        raise Refused("No Grok conversation is held by this process, so its live conversation cannot be proven. Nothing was started")
    home, session = Path(leases[0]["home"]), canonical_uuid(leases[0]["id"])
    try:
        rows = json.loads((home / "active_sessions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused("Grok's list of open sessions cannot be read. Nothing was started") from None
    mine = [row for row in rows if isinstance(row, dict) and row.get("pid") == pid] if isinstance(rows, list) else []
    if len(mine) != 1 or mine[0].get("session_id") != session:
        raise Refused("Grok's list of open sessions does not name exactly the conversation this process holds. Nothing was started")
    row = mine[0]
    stamp = row.get("pid_start")
    try:
        started = start_time(pid)
    except (OSError, ValueError):
        raise Refused("The Grok process is no longer running") from None
    begun = parse_start(started)  # UTC, as process_start_utc prints it
    if type(stamp) is not int or begun is None or abs(calendar.timegm(begun.timetuple()) - stamp / 1e6) > 2:
        raise Refused("Grok's session record is stale (process start time differs). Nothing was started")
    try:
        same = Path(row.get("cwd", "")).resolve() == Path(cwd).resolve()
    except (OSError, ValueError):
        same = False
    if not same:
        raise Refused("The Grok session was opened in another folder than the pane's. Nothing was started")
    folder = home / "agent-host" / "sessions" / session
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused("This Grok conversation has no saved messages yet, so there is nothing to fork") from None
    root = meta.get("latestRootBlobIdHex") if isinstance(meta, dict) else None
    if not isinstance(root, str) or not root or root.startswith(EMPTY_ROOT[:16]):
        raise Refused("This Grok conversation has no saved messages yet, so there is nothing to fork")
    # Agent, Plan and Ask are the session's own state: a native fork opens in the source's mode. It is read to
    # refuse a state this code does not know, not to pass it on.
    try:
        picked = (folder / "grok-picked-mode").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        picked = "default"
    except OSError:
        raise Refused("The Grok session's mode cannot be read. Nothing was started") from None
    if picked not in GROK_MODES:
        raise Refused(f"The Grok session is in a mode this fork does not know ({picked[:40]}). Nothing was started")
    argv = list(process["argv"])
    launch = fork_launch("grok", session, argv, {}, read_only=False, bridge=ROOT / "scripts/runtime_bridge.ts",
                         omp_overlay=ROOT / "scripts/read-only-omp.yml")
    options = launch_permission_options("grok", argv)
    command = [absolute_program(process, "Grok", executable, env, same_file=True), *launch.argv[1:], *options]
    note = (f"Grok's own fork keeps the session's {picked} mode; "
            + ("approval options copied from the launch arguments" if options else "no approval option was on the launch arguments")
            + ". Auto-review and Always-approve switched on inside the window are not recorded and are not copied")
    return Planned(session, None, cwd, command, note)


# --- Cursor Agent ---------------------------------------------------------------------------------------------------

CURSOR_STORE = re.compile(rf"^(?P<config>/.+)/chats/(?P<bucket>[0-9a-f]{{32}})/(?P<id>{UUID_RE})/store\.db$")
# `mode` values the store records (Shift+Tab: Agent, Plan, Debug, Ask). Cursor maps any other value to default.
CURSOR_MODES = ("default", "plan", "debug", "search")
CURSOR_APPROVALS = ("allowlist", "unrestricted", "auto-review")


def cursor_store_meta(store: Path) -> dict[str, Any]:
    """The chat's metadata, read from a private copy of its files (the live process keeps the originals open)."""
    scratch = Path(tempfile.mkdtemp(prefix="cursor-meta-"))
    try:
        os.chmod(scratch, 0o700)
        for suffix in ("", "-wal", "-shm"):
            origin = Path(str(store) + suffix)
            if origin.exists():
                (scratch / ("store.db" + suffix)).write_bytes(_read_regular(origin, MAX_STORE_BYTES))
        try:
            return _read_meta(scratch / "store.db")[1]
        except (NativeSessionError, sqlite3.Error, OSError) as exc:
            raise Refused(f"The Cursor chat's metadata cannot be read: {exc}. Nothing was started") from None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def cursor_config_default(config: Path) -> str:
    """The approval mode a new Cursor process starts in when no option asks for another."""
    try:
        value = json.loads((config / "cli-config.json").read_text(encoding="utf-8")).get("approvalMode")
    except FileNotFoundError:
        return "allowlist"
    except (OSError, ValueError, AttributeError):
        raise Refused("Cursor's configuration cannot be read, so the fork's approval mode cannot be proven. Nothing was started") from None
    if value is None:
        return "allowlist"
    if value not in CURSOR_APPROVALS:
        raise Refused("Cursor's configured approval mode is not one this fork knows. Nothing was started")
    return value


def cursor_approval_flags(meta: Mapping[str, Any], configured: str) -> tuple[list[str], str]:
    """Flags that start the fork in the approval state the chat recorded, or a refusal when none can."""
    approval = meta.get("approvalMode")
    if approval is not None and approval not in CURSOR_APPROVALS:
        raise Refused("The Cursor chat's approval mode is not one this fork knows. Nothing was started")
    if meta.get("isRunEverything") not in (True, False, None):
        raise Refused("The Cursor chat's Run Everything state is not readable. Nothing was started")
    if meta.get("isRunEverything") is True or approval == "unrestricted":
        return ["--force"], "Run Everything, as the chat recorded it"
    if approval == "auto-review":
        return ["--auto-review"], "Auto-review, as the chat recorded it"
    # Allowlist: no option asks for it, so it is only reachable when the configuration already is allowlist.
    if configured != "allowlist":
        raise Refused(f"The chat asks for command approval, but your Cursor configuration starts in {configured} and no option "
                      "can start a fork narrower than that. Nothing was started")
    return [], "command approval (allowlist), as the chat recorded it and the configuration gives it"


def quiet_since(store: Path, now: float) -> float:
    """Seconds since Cursor last wrote the chat's files."""
    newest = 0.0
    for suffix in ("", "-wal", "-shm"):
        try:
            newest = max(newest, os.stat(str(store) + suffix).st_mtime)
        except OSError:
            pass
    return now - newest


def plan_cursor(process: Mapping[str, Any], state: Any, list_paths: Callable[[int], list[str]], commit: bool,
                now: Callable[[], float] = time.time,
                fork: Callable[..., str] = cursor_fork) -> Planned:
    cwd = require_directory(process.get("cwd"), "The Cursor working directory")
    stores = [match for path in list_paths(process["pid"]) if (match := CURSOR_STORE.match(path))]
    if len(stores) != 1:
        if stores:
            raise Refused("This Cursor process holds several chats (a sub-agent is running or a chat was just switched), so which "
                          "one is live cannot be proven. Nothing was started")
        raise Refused("No Cursor chat is open in this process yet (it has not stored a message), so there is nothing to fork")
    config, bucket = Path(stores[0]["config"]), stores[0]["bucket"]
    source = canonical_uuid(stores[0]["id"])
    store = config / "chats" / bucket / source / "store.db"
    if bucket != _workspace_bucket(cwd):
        raise Refused("The Cursor chat belongs to another workspace than the pane's folder. Nothing was started")
    if state is None and quiet_since(store, now()) < QUIET_SECONDS:
        raise Refused("Cursor wrote to this chat a moment ago and does not report whether it is idle. Wait until it has "
                      "finished, then fork again. No input was sent")
    meta = cursor_store_meta(store)
    if meta.get("agentId") != source:
        raise Refused("The Cursor chat's metadata does not match the chat the process holds. Nothing was started")
    if meta.get("subagentInfo") is not None:
        raise Refused("A Cursor sub-agent chat cannot be forked. Nothing was started")
    if not meta.get("latestRootBlobId"):
        raise Refused("This Cursor chat has no messages yet, so there is nothing to fork")
    # The fork's store is a copy of this one, so Cursor resumes it in the same mode. The value is read to refuse
    # one this code does not know (Cursor would quietly start such a chat in its default mode).
    mode = meta.get("mode")
    if mode not in CURSOR_MODES:
        raise Refused(f"The Cursor chat is in a mode this fork does not know ({str(mode)[:40]}). Nothing was started")
    argv = list(process["argv"])
    flags, approval = cursor_approval_flags(meta, cursor_config_default(config))
    launch = safe_launch_flags("cursor", argv)
    program = absolute_program(process, "Cursor Agent")
    note = f"mode {mode} comes with the chat's copy; {approval}"
    options = launch_permission_options("cursor", argv)
    if not commit:
        return Planned(source, None, cwd, [], note, commit_required=True)
    try:
        child = fork(source, cwd=cwd, environment={"CURSOR_CONFIG_DIR": str(config)})
    except NativeSessionError as exc:
        raise Refused(f"The Cursor chat could not be copied: {exc}. Nothing was started") from None
    return Planned(source, child, cwd, [program, "--resume", child, *launch, *flags, *options], note)


# --- Antigravity --------------------------------------------------------------------------------------------------

AGY_PRESENCE = re.compile(rf"^(?P<home>/.+)/presence/(?P<id>{UUID_RE})\.lock$")


def agy_fork(program: str, source: str, *, cwd: str, environment: Mapping[str, str]) -> str:
    """Branch a conversation with the Agent Client Protocol's `session/fork` served by `agy acp`.

    The conversation file of the source is only read (SQLite may fold its write-ahead log into the main file when
    another reader closes, which changes bytes but not content). No prompt, slash command or `/fork` is sent."""
    env = dict(environment)
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    with _StdioJsonRpc([program, "acp"], cwd=cwd, environment=env, timeout=30.0) as rpc:
        rpc.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        result = rpc.request("session/fork", {"sessionId": source, "cwd": cwd, "mcpServers": []})
    child = result.get("sessionId") if isinstance(result, dict) else None
    try:
        child = canonical_uuid(child)
    except Refused:
        raise NativeSessionError("Antigravity returned no valid child conversation ID") from None
    if child == source:
        raise NativeSessionError("Antigravity returned the source conversation ID; refusing to resume the source")
    return child


def plan_agy(process: Mapping[str, Any], list_paths: Callable[[int], list[str]], commit: bool, env: Mapping[str, str],
             executable: str, fork: Callable[..., str] = agy_fork) -> Planned:
    cwd = require_directory(process.get("cwd"), "The Antigravity working directory")
    # The process keeps the presence lock of its conversation for as long as it has it open. The conversation file is held
    # only while a turn runs, so it is not evidence; its existence only says there is something to fork.
    locks = [m for path in list_paths(process["pid"]) if (m := AGY_PRESENCE.match(path))]
    if len(locks) != 1:
        if locks:
            raise Refused("This Antigravity process holds several conversations, so which one is live cannot be proven. "
                          "Nothing was started")
        raise Refused("No Antigravity conversation is open in this process yet (it has not stored a message), so there is "
                      "nothing to fork")
    home, source = Path(locks[0]["home"]), canonical_uuid(locks[0]["id"])
    if not (home / "conversations" / f"{source}.db").is_file():
        raise Refused("This Antigravity conversation has no saved messages yet, so there is nothing to fork")
    argv = list(process["argv"])
    flags = safe_launch_flags("agy", argv)
    options = launch_permission_options("agy", argv)
    # `agy` is a wrapper that starts the program by its full path; started directly, the program has its full path too.
    program = absolute_program(process, "Antigravity") if os.path.isabs(str(process["argv"][0])) else absolute_program(
        {"argv": [executable]}, "Antigravity")
    note = ("nothing records an Antigravity conversation's current mode, so the permission options on its launch arguments "
            "are copied" if options else "no permission option was on the launch arguments")
    if not commit:
        return Planned(source, None, cwd, [], note, commit_required=True)
    try:
        child = fork(program, source, cwd=cwd, environment=env)
    except NativeSessionError as exc:
        raise Refused(f"The Antigravity conversation could not be forked: {exc}. Nothing was started") from None
    if not (home / "conversations" / f"{child}.db").is_file():
        raise Refused("Antigravity did not store the forked conversation. Nothing was started")
    return Planned(source, child, cwd, [program, *flags, *options, "--conversation", child], note)
