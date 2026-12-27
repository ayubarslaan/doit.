import asyncio
import json
from types import SimpleNamespace

from fastapi import Response
from starlette.requests import Request

from app.api import google_auth


def test_persisted_google_account_is_hidden_when_oauth_configuration_is_removed(monkeypatch):
    monkeypatch.setattr(google_auth, "initialize_google_storage", lambda: None)
    monkeypatch.setattr(google_auth, "list_google_accounts", lambda _: [{"email": "user@example.com"}])

    def missing_config():
        raise RuntimeError("Google OAuth configuration is incomplete.")

    monkeypatch.setattr(google_auth, "get_google_client_config", missing_config)
    result = asyncio.run(google_auth.google_connection_status(Response()))

    assert result == {"connected": False, "accounts": []}


def test_status_returns_only_the_verified_google_identity(monkeypatch):
    email = "person@example.com"
    monkeypatch.setattr(google_auth, "get_google_client_config", lambda: {})
    monkeypatch.setattr(google_auth, "list_google_accounts", lambda _: [{"email": email, "scopes": ["openid"]}])
    monkeypatch.setattr(google_auth, "get_google_account", lambda *_: {"credentials_json": "{}", "scopes": ["openid"]})

    class Credentials:
        valid = True
        expired = False
        refresh_token = None

    monkeypatch.setattr(google_auth.Credentials, "from_authorized_user_info", lambda *_args, **_kwargs: Credentials())

    class UserInfo:
        def get(self):
            return self

        def execute(self):
            return {"email": email, "verified_email": True}

    class OAuthService:
        def userinfo(self):
            return UserInfo()

    monkeypatch.setattr(google_auth, "build", lambda *_args, **_kwargs: OAuthService())
    result = asyncio.run(google_auth.google_connection_status(Response()))

    assert result["connected"] is True
    assert result["accounts"][0]["email"] == email


def test_oauth_callback_preserves_google_refresh_token(monkeypatch):
    credentials = SimpleNamespace(refresh_token="refresh-secret", scopes=["openid"], id_token="id-token")
    saved = {}
    monkeypatch.setattr(google_auth, "initialize_google_storage", lambda: None)
    monkeypatch.setattr(google_auth, "consume_oauth_state", lambda _: {"user_id": "session-user", "code_verifier": "verifier"})
    monkeypatch.setattr(google_auth, "exchange_authorization_code", lambda **_: credentials)
    monkeypatch.setattr(google_auth, "get_google_email", lambda _: "person@example.com")
    monkeypatch.setattr(google_auth, "serialize_credentials", lambda value: json.dumps({"refresh_token": value.refresh_token}))
    monkeypatch.setattr(google_auth, "save_google_account", lambda **kwargs: saved.update(kwargs))

    request = Request({
        "type": "http", "method": "GET", "scheme": "http",
        "path": "/auth/google/callback", "query_string": b"state=x&code=one-time",
        "headers": [], "server": ("test", 80), "client": ("test", 1234),
    })
    response = asyncio.run(google_auth.google_callback(request))

    assert response.status_code == 303
    assert credentials.refresh_token == "refresh-secret"
    assert json.loads(saved["credentials_json"]) == {"refresh_token": "refresh-secret"}
    assert "person@example.com" not in response.headers["location"]
