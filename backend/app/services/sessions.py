"""Durable per-browser-session SQLite storage.

This registry is single-instance. Mount DOIT_SESSION_STORAGE_DIR on persistent
disk. Do not share SQLite files across application replicas.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

SESSION_TTL_SECONDS = max(60, int(os.getenv("DOIT_SESSION_TTL_SECONDS", "1800")))
DEFAULT_STORAGE = Path(os.getenv(
    "DOIT_SESSION_STORAGE_DIR",
    str(Path(__file__).resolve().parents[2] / ".storage" / "sessions"),
)).expanduser()
SESSION_ID_RE = re.compile(r"^[a-f0-9]{32}$")
current_session_id: ContextVar[str | None] = ContextVar("doit_session_id", default=None)


@dataclass
class _Session:
    database_uri: str
    database_path: Path
    keeper: sqlite3.Connection
    last_seen: float
    active_requests: int = 0
    ending: bool = False


class SessionRegistry:
    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS, storage_dir: str | Path | None = None):
        self.ttl_seconds = ttl_seconds
        self.storage_dir = Path(storage_dir or DEFAULT_STORAGE).expanduser()
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.RLock()

    def _path(self, session_id: str) -> Path:
        if not SESSION_ID_RE.fullmatch(session_id):
            raise ValueError("Invalid session identifier.")
        return self.storage_dir / (session_id + ".sqlite3")

    def _open(self, session_id: str, create: bool) -> _Session | None:
        path = self._path(session_id)
        if not create and not path.is_file():
            return None
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        keeper = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        keeper.execute("PRAGMA foreign_keys = ON")
        keeper.execute("""
            CREATE TABLE IF NOT EXISTS __doit_session_metadata (
                key TEXT PRIMARY KEY, value REAL NOT NULL
            )
        """)
        now = time.time()
        row = keeper.execute(
            "SELECT value FROM __doit_session_metadata WHERE key='last_seen'"
        ).fetchone()
        if not create and row and now - float(row[0]) >= self.ttl_seconds:
            keeper.close()
            path.unlink(missing_ok=True)
            return None
        keeper.execute(
            "INSERT INTO __doit_session_metadata(key,value) VALUES('last_seen',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (now,)
        )
        keeper.commit()
        return _Session(str(path), path, keeper, time.monotonic())

    def create(self) -> str:
        session_id = uuid4().hex
        session = self._open(session_id, True)
        assert session is not None
        with self._lock:
            self._sessions[session_id] = session
        return session_id

    def acquire(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                try:
                    session = self._open(session_id, False)
                except ValueError:
                    return False
                if session is None:
                    return False
                self._sessions[session_id] = session
            if session.ending:
                return False
            session.last_seen = time.monotonic()
            session.keeper.execute(
                "UPDATE __doit_session_metadata SET value=? WHERE key='last_seen'",
                (time.time(),),
            )
            session.keeper.commit()
            session.active_requests += 1
            return True

    def release(self, session_id: str) -> None:
        expired = None
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.active_requests = max(0, session.active_requests - 1)
                session.last_seen = time.monotonic()
                if session.ending and session.active_requests == 0:
                    expired = self._sessions.pop(session_id)
        if expired:
            expired.keeper.close()
            expired.database_path.unlink(missing_ok=True)

    def database_uri(self, session_id: str) -> str | None:
        with self._lock:
            session = self._sessions.get(session_id)
            return session.database_uri if session and not session.ending else None

    def end(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                return False
            session.ending = True
            if session.active_requests:
                return True
            self._sessions.pop(session_id, None)
        session.keeper.close()
        session.database_path.unlink(missing_ok=True)
        return True

    def purge_expired(self, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            ids = [sid for sid, item in self._sessions.items()
                   if item.active_requests == 0 and current - item.last_seen >= self.ttl_seconds]
            sessions = [self._sessions.pop(sid) for sid in ids]
        for item in sessions:
            item.keeper.close()
            item.database_path.unlink(missing_ok=True)
        return len(sessions)

    def restore_all(self) -> tuple[str, ...]:
        """Restore non-expired sessions after a process restart."""
        if not self.storage_dir.exists():
            return ()
        restored = []
        for path in self.storage_dir.glob("*.sqlite3"):
            sid = path.stem
            if SESSION_ID_RE.fullmatch(sid) and self.acquire(sid):
                self.release(sid)
                restored.append(sid)
        return tuple(restored)

    def active_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._sessions)

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def clear_all(self) -> None:
        """Close process handles but retain durable database files."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.keeper.close()


session_registry = SessionRegistry()
