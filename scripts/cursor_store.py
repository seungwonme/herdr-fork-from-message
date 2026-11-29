"""Read-only snapshot of a Cursor CLI chat store into a new session directory.

Cursor 2026.11 has no offline fork flag. `/fork` copies the store and then
switches the current process onto the copy. This module performs only the
copy, into a new directory, and never opens the source database. The caller
resumes the new id in another pane.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time
from typing import Mapping
import uuid

from native_sessions import NativeSessionError

MAX_STORE_BYTES = 512 * 1024 * 1024
_SIDECARS = ("", "-wal", "-shm")


def cursor_config_dir(environment: Mapping[str, str]) -> Path:
    configured = environment.get("CURSOR_CONFIG_DIR", "").strip()
    if configured:
        return Path(configured)
    xdg = environment.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "cursor"
    return Path.home() / ".cursor"


def cursor_fork(source_id: str, *, cwd: str, environment: Mapping[str, str]) -> str:
    """Copy one Cursor session store to a new id. The source files are only read."""
    if not _canonical_uuid(source_id):
        raise NativeSessionError("Cursor fork requires a canonical session UUID")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise NativeSessionError("Cursor fork requires the source working directory")
    root = cursor_config_dir(environment) / "chats"
    if not root.is_absolute():
        raise NativeSessionError("Cursor chats directory must be absolute")
    source = _find_source(root, source_id, cwd)
    before = _fingerprint(source)
    child_id = str(uuid.uuid4())
    destination = root / _workspace_bucket(cwd) / child_id
    if destination.exists() or child_id == source_id:
        raise NativeSessionError("Cursor fork could not reserve a new session id")
    snapshot = Path(tempfile.mkdtemp(prefix="cursor-fork-"))
    try:
        os.chmod(snapshot, 0o700)
        for suffix in _SIDECARS:
            origin = Path(str(source / "store.db") + suffix)
            if origin.exists():
                (snapshot / ("store.db" + suffix)).write_bytes(_read_regular(origin, MAX_STORE_BYTES))
        meta_key, meta, encoding = _read_meta(snapshot / "store.db")
        if meta.get("agentId") != source_id:
            raise NativeSessionError("Cursor store metadata does not match the trusted session id")
        if meta.get("subagentInfo") is not None:
            raise NativeSessionError("Cursor subagent sessions are not forked")
        root_blob = meta.get("latestRootBlobId")
        if not isinstance(root_blob, str) or not root_blob:
            raise NativeSessionError("Cursor session has no messages to fork")
        destination.mkdir(mode=0o700, parents=True)
        try:
            _backup(snapshot / "store.db", destination / "store.db")
            created_at = int(time.time() * 1000)
            meta["agentId"] = child_id
            meta["name"] = _fork_title(meta.get("name"))
            meta["createdAt"] = created_at
            _write_meta(destination / "store.db", meta_key, meta, encoding)
            _write_sidecar(destination / "meta.json", meta, cwd, created_at)
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise
    finally:
        shutil.rmtree(snapshot, ignore_errors=True)
    if _fingerprint(source) != before:
        shutil.rmtree(destination, ignore_errors=True)
        raise NativeSessionError("Cursor source store changed during the snapshot; the copy was discarded")
    return child_id


def _canonical_uuid(value: str) -> bool:
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return str(parsed) == value.lower()


def _workspace_bucket(cwd: str) -> str:
    # Cursor names the workspace directory with md5(path.resolve(cwd)).
    # This is a layout key, not a security check.
    return hashlib.md5(os.path.normpath(os.path.abspath(cwd)).encode()).hexdigest()


def _find_source(root: Path, source_id: str, cwd: str) -> Path:
    preferred = root / _workspace_bucket(cwd) / source_id
    if _is_session_dir(root, preferred):
        return preferred
    matches = [path for path in _session_dirs(root, source_id)]
    if len(matches) != 1:
        raise NativeSessionError("Cursor session store was not found exactly once; source was not resumed")
    return matches[0]


def _session_dirs(root: Path, source_id: str):
    if not root.is_dir() or root.is_symlink():
        return
    for bucket in root.iterdir():
        if not bucket.is_dir() or bucket.is_symlink():
            continue
        candidate = bucket / source_id
        if _is_session_dir(root, candidate):
            yield candidate


def _is_session_dir(root: Path, candidate: Path) -> bool:
    store = candidate / "store.db"
    if candidate.is_symlink() or not store.is_file() or store.is_symlink():
        return False
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _fingerprint(session: Path) -> tuple[tuple[str, str], ...]:
    found = []
    for suffix in _SIDECARS:
        path = Path(str(session / "store.db") + suffix)
        if not path.exists():
            continue
        found.append((suffix, hashlib.sha256(_read_regular(path, MAX_STORE_BYTES)).hexdigest()))
    return tuple(found)


def _read_regular(path: Path, limit: int) -> bytes:
    if path.is_symlink():
        raise NativeSessionError("Refusing to follow a symlinked Cursor session file")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise NativeSessionError("Cursor session store is unreadable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise NativeSessionError("Cursor session store is not a regular file within the size limit")
        chunks = []
        total = 0
        while total < info.st_size:
            block = os.read(fd, min(1024 * 1024, info.st_size - total))
            if not block:
                break
            total += len(block)
            chunks.append(block)
        if total != info.st_size:
            raise NativeSessionError("Cursor session store changed while it was being read")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _read_meta(database: Path) -> tuple[str, dict, str]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT key, value FROM meta").fetchall()
    except sqlite3.Error as exc:
        raise NativeSessionError("Cursor session store metadata is unreadable") from exc
    finally:
        connection.close()
    if len(rows) != 1 or not isinstance(rows[0][0], str):
        raise NativeSessionError("Cursor session store metadata has an unexpected shape")
    key, value = rows[0]
    if isinstance(value, bytes):
        value = value.decode("utf-8", "strict")
    if not isinstance(value, str) or not value:
        raise NativeSessionError("Cursor session store metadata is empty")
    encoding = "json"
    raw = value
    if not value.startswith("{"):
        encoding = "hex"
        try:
            raw = bytes.fromhex(value).decode("utf-8")
        except ValueError as exc:
            raise NativeSessionError("Cursor session store metadata is not hex JSON") from exc
    try:
        meta = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise NativeSessionError("Cursor session store metadata is not JSON") from exc
    if not isinstance(meta, dict):
        raise NativeSessionError("Cursor session store metadata is not an object")
    return key, meta, encoding


def _write_meta(database: Path, key: str, meta: dict, encoding: str) -> None:
    encoded = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
    if encoding == "hex":
        encoded = encoded.encode().hex()
    connection = sqlite3.connect(database)
    try:
        changed = connection.execute("UPDATE meta SET value = ? WHERE key = ?", (encoded, key)).rowcount
        if changed != 1:
            raise NativeSessionError("Cursor fork metadata was not updated")
        connection.commit()
    finally:
        connection.close()


def _backup(source: Path, destination: Path) -> None:
    origin = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        copy = sqlite3.connect(destination)
        try:
            origin.backup(copy)
            copy.commit()
        finally:
            copy.close()
    except sqlite3.Error as exc:
        raise NativeSessionError("Cursor session store could not be snapshotted") from exc
    finally:
        origin.close()
    os.chmod(destination, 0o600)


def _fork_title(name: object) -> str:
    if not isinstance(name, str) or not name.strip() or any(ord(character) < 32 or ord(character) == 127 for character in name):
        return "forked"
    return name.strip() + " (forked)"


def _write_sidecar(path: Path, meta: dict, cwd: str, created_at: int) -> None:
    payload = {
        "schemaVersion": 1,
        "createdAtMs": created_at,
        "hasConversation": True,
        "title": meta["name"],
        "updatedAtMs": created_at,
        "cwd": cwd,
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(payload, out, ensure_ascii=False, separators=(",", ":"))
