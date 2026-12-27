"""HTTP-only cookie sessions backed by persistent per-session SQLite files."""
from __future__ import annotations

import os
from http.cookies import SimpleCookie

from app.services.sessions import current_session_id, session_registry


class SessionContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        cookie_header = headers.get(b"cookie", b"").decode("latin-1")
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except Exception:
            cookies = SimpleCookie()
        morsel = cookies.get("doit_session")
        session_id = morsel.value if morsel else None
        new_session = not session_id or not session_registry.acquire(session_id)
        if new_session:
            session_id = session_registry.create()
            session_registry.acquire(session_id)

        token = current_session_id.set(session_id)
        if new_session:
            # Initialize schema inside this session's persistent database.
            from app.database.store import initialize_database
            initialize_database()

        async def send_with_cookie(message):
            if new_session and message["type"] == "http.response.start":
                message = dict(message)
                response_headers = list(message.get("headers", []))
                secure = scope.get("scheme") == "https" or os.getenv("DOIT_COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
                attributes = "Path=/; HttpOnly; SameSite=None" if secure else "Path=/; HttpOnly; SameSite=Lax"
                if secure:
                    attributes += "; Secure"
                response_headers.append((b"set-cookie", f"doit_session={session_id}; {attributes}".encode("ascii")))
                message["headers"] = response_headers
            if message["type"] == "http.response.start":
                message = dict(message)
                response_headers = list(message.get("headers", []))
                if not any(key.lower() == b"cache-control" for key, _ in response_headers):
                    response_headers.append((b"cache-control", b"no-store, private"))
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_cookie)
        finally:
            session_registry.release(session_id)
            current_session_id.reset(token)
