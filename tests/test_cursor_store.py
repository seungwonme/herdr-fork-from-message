from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from cursor_store import cursor_fork
from native_sessions import NativeSessionError

SOURCE = "019fe92d-2396-7f40-8dfe-bdb1ae3d4e27"


def write_store(path: Path, agent_id: str, *, root_blob: str = "abc", name: str = "Chat", extra: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "agentId": agent_id,
        "latestRootBlobId": root_blob,
        "name": name,
        "mode": "default",
        "isRunEverything": False,
        "approvalMode": "allowlist",
        "createdAt": 1000,
        "lastUsedModel": "grok-4.7",
        "blobEncryptionKey": "ab" * 32,
    }
    if extra:
        meta.update(extra)
    raw = json.dumps(meta, separators=(",", ":"), ensure_ascii=False).encode()
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE blobs (id TEXT PRIMARY KEY, data BLOB)")
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    connection.execute("INSERT INTO blobs VALUES ('b1', ?)", (b"cipher",))
    connection.execute("INSERT INTO meta VALUES ('0', ?)", (raw.hex(),))
    connection.commit()
    connection.close()


def read_meta(path: Path) -> dict:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        value = connection.execute("SELECT value FROM meta").fetchone()[0]
    finally:
        connection.close()
    return json.loads(bytes.fromhex(value).decode())


class CursorStoreTests(unittest.TestCase):
    def fork(self, config: Path, cwd: str, source: str = SOURCE) -> str:
        return cursor_fork(source, cwd=cwd, environment={"CURSOR_CONFIG_DIR": str(config)})

    def test_snapshot_changes_only_the_new_session(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "cursor"
            cwd = Path(directory) / "project"
            cwd.mkdir()
            bucket = hashlib.md5(os.path.normpath(os.path.abspath(cwd)).encode()).hexdigest()
            source = config / "chats" / bucket / SOURCE / "store.db"
            write_store(source, SOURCE, name="Panel")
            connection = sqlite3.connect(source)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("INSERT INTO blobs VALUES ('b2', ?)", (b"from-wal",))
            connection.commit()
            connection.close()
            before = {path.name: path.read_bytes() for path in source.parent.iterdir() if path.is_file()}
            child = self.fork(config, str(cwd))
            after = {path.name: path.read_bytes() for path in source.parent.iterdir() if path.is_file()}
            self.assertEqual(before, after)
            self.assertNotEqual(child, SOURCE)
            copied = config / "chats" / bucket / child / "store.db"
            meta = read_meta(copied)
            self.assertEqual(meta["agentId"], child)
            self.assertEqual(meta["name"], "Panel (forked)")
            self.assertEqual(meta["blobEncryptionKey"], "ab" * 32)
            self.assertEqual(meta["latestRootBlobId"], "abc")
            self.assertEqual(read_meta(source)["agentId"], SOURCE)
            blobs = sqlite3.connect(f"file:{copied}?mode=ro", uri=True)
            try:
                rows = dict(blobs.execute("SELECT id, data FROM blobs"))
            finally:
                blobs.close()
            self.assertEqual(rows, {"b1": b"cipher", "b2": b"from-wal"})
            sidecar = json.loads((copied.parent / "meta.json").read_text())
            self.assertEqual(sidecar["title"], "Panel (forked)")
            self.assertTrue(sidecar["hasConversation"])
            self.assertEqual(sidecar["cwd"], str(cwd))

    def test_missing_ambiguous_empty_and_symlink_sources_create_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "cursor"
            cwd = Path(directory) / "project"
            cwd.mkdir()
            with self.assertRaisesRegex(NativeSessionError, "not found exactly once"):
                self.fork(config, str(cwd))
            self.assertFalse((config / "chats").exists() and any((config / "chats").rglob("meta.json")))
            bucket = hashlib.md5(os.path.normpath(os.path.abspath(cwd)).encode()).hexdigest()
            write_store(config / "chats" / "other-a" / SOURCE / "store.db", SOURCE)
            write_store(config / "chats" / "other-b" / SOURCE / "store.db", SOURCE)
            with self.assertRaisesRegex(NativeSessionError, "not found exactly once"):
                self.fork(config, str(cwd))
            write_store(config / "chats" / bucket / SOURCE / "store.db", SOURCE, root_blob="")
            with self.assertRaisesRegex(NativeSessionError, "no messages"):
                self.fork(config, str(cwd))
            self.assertFalse(any((config / "chats" / bucket).glob("*/meta.json")))
            linked = config / "chats" / bucket / "019fe92d-2396-7f40-8dfe-bdb1ae3d4e28"
            linked.mkdir(parents=True)
            os.symlink(config / "chats" / bucket / SOURCE / "store.db", linked / "store.db")
            with self.assertRaises(NativeSessionError):
                self.fork(config, str(cwd), "019fe92d-2396-7f40-8dfe-bdb1ae3d4e28")


if __name__ == "__main__":
    unittest.main()
