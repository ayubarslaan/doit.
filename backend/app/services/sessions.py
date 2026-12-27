"""Process-local, session-scoped data stores with bounded inactivity lifetime."""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4


SESSION_TTL_SECONDS = max(60, int(os.getenv("DOIT_SESSION_TTL_SECONDS", "1800")))
current_session_id: ContextVar[str | None] = ContextVar("doit_session_id", default=None)


@dataclass
class _Session:
    database_uri: str
    keeper: sqlite3.Connection
    last_seen: float
    active_requests: int = 0
    ending: bool = False


class SessionRegistry:
    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.RLock()

    def create(self) -> str:
        session_id = uuid4().hex
        uri = f"file:doit_session_{session_id}?mode=memory&cache=shared"
        keeper = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=10)
        keeper.execute("PRAGMA foreign_keys = ON")
        with self._lock:
            self._sessions[session_id] = _Session(uri, keeper, time.monotonic())
        return session_id

    def acquire(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.ending:
                return False
            session.last_seen = time.monotonic()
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

    def database_uri(self, session_id: str) -> str | None:
        with self._lock:
            session = self._sessions.get(session_id)
            return session.database_uri if session and not session.ending else None

    def end(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.ending = True
                if session.active_requests:
                    return True
                self._sessions.pop(session_id, None)
        if session:
            session.keeper.close()
            return True
        return False

    def purge_expired(self, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            expired = [
                sid for sid, session in self._sessions.items()
                if session.active_requests == 0
                and current - session.last_seen >= self.ttl_seconds
            ]
            sessions = [self._sessions.pop(sid) for sid in expired]
        for session in sessions:
            session.keeper.close()
        return len(sessions)

    def active_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._sessions)

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def clear_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.keeper.close()


session_registry = SessionRegistry()
