import base64
import httpx
from fastapi.testclient import TestClient

from app.api import speech
from app.main import app


client = TestClient(app)


def test_standalone_speech_synthesizes_without_conversation_request(monkeypatch):
    calls = []
    monkeypatch.setattr(speech, "synthesize_speech", lambda **kwargs: calls.append(kwargs) or b"wav-data")

    response = client.post(
        "/api/speech/synthesize",
        json={"text": "Hey! I'm here. What's on your mind?", "language_code": "en-IN"},
    )

    assert response.status_code == 200
    assert base64.b64decode(response.json()["audio_base64"]) == b"wav-data"
    assert calls == [{"text": "Hey! I'm here. What's on your mind?", "language_code": "en-IN"}]


def test_standalone_speech_failure_keeps_a_normal_json_fallback(monkeypatch):
    def fail(**_):
        raise httpx.ReadTimeout("read operation timed out")

    monkeypatch.setattr(speech, "synthesize_speech", fail)

    response = client.post(
        "/api/speech/synthesize",
        json={"text": "Hey! I'm here. What's on your mind?", "language_code": "en-IN"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": False,
        "audio_base64": None,
        "error": "Spoken audio is temporarily unavailable.",
    }
