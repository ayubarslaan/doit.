import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.sessions import router as session_router
from app.database.store import get_connection
from app.middleware.session_context import SessionContextMiddleware
from app.services.sessions import SessionRegistry


def _test_app():
    app = FastAPI()
    app.add_middleware(SessionContextMiddleware)
    app.include_router(session_router)

    @app.get("/write/{value}")
    def write_value(value: str):
        with get_connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS ephemeral_test (value TEXT)")
            db.execute("DELETE FROM ephemeral_test")
            db.execute("INSERT INTO ephemeral_test VALUES (?)", (value,))
        return {"ok": True}

    @app.get("/read")
    def read_value():
        with get_connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS ephemeral_test (value TEXT)")
            row = db.execute("SELECT value FROM ephemeral_test").fetchone()
        return {"value": row["value"] if row else None}

    return app


def test_session_cookie_is_http_only_and_refreshes_reuse_same_isolated_data():
    with TestClient(_test_app()) as client:
        first = client.get("/write/alpha")
        cookie = first.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "max-age" not in cookie
        assert client.get("/read").json() == {"value": "alpha"}
        assert "set-cookie" not in client.get("/read").headers


def test_two_concurrent_sessions_cannot_read_each_others_data():
    app = _test_app()

    def isolated_value(value: str):
        with TestClient(app) as client:
            client.get(f"/write/{value}")
            return client.get("/read").json()["value"]

    values = ["first-user", "second-user"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(isolated_value, values))
    assert results == values


def test_logout_closes_the_session_and_next_request_gets_empty_state():
    with TestClient(_test_app()) as client:
        client.get("/write/private")
        response = client.post("/auth/session/logout")
        assert response.json() == {"success": True, "session_ended": True}
        assert client.get("/read").json() == {"value": None}


def test_abandoned_session_expires_and_closes_its_memory_database():
    registry = SessionRegistry(ttl_seconds=1)
    session_id = registry.create()
    assert registry.count() == 1
    assert registry.purge_expired(time.monotonic() + 2) == 1
    assert registry.database_uri(session_id) is None


def test_session_cookie_is_not_persisted_in_browser_storage():
    # Browser session cookies have no max-age or expires attribute, so closing
    # the browser drops the credential; the server TTL handles abandoned data.
    with TestClient(_test_app()) as client:
        response = client.get("/read")
        cookie = response.headers["set-cookie"].lower()
        assert "expires=" not in cookie
        assert "max-age=" not in cookie
