from fastapi.testclient import TestClient

from app.api import voice
from app.main import app

client = TestClient(app)


def test_transcribe_voice_success(monkeypatch):
    captured = {}

    def fake_transcribe_audio(path):
        captured["path"] = path
        captured["exists_during_call"] = path.exists()

        return {
            "transcript": "Create a reminder for tomorrow.",
            "language_code": "en-IN",
            "language_probability": 0.98,
        }

    monkeypatch.setattr(voice, "transcribe_audio", fake_transcribe_audio)

    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": (
                "sample.webm",
                b"fake audio data",
                "audio/webm",
            )
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "transcript": "Create a reminder for tomorrow.",
        "language_code": "en-IN",
        "language_probability": 0.98,
    }

    assert captured["exists_during_call"] is True
    assert captured["path"].exists() is False


def test_transcribe_voice_rejects_empty_file():
    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": ("empty.webm", b"", "audio/webm")
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Audio file is empty."


def test_transcribe_voice_rejects_unsupported_format():
    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": ("sample.txt", b"not audio", "text/plain")
        },
    )

    assert response.status_code == 415


def test_transcribe_voice_rejects_oversized_file(monkeypatch):
    monkeypatch.setattr(voice, "MAX_AUDIO_SIZE", 4)

    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": ("large.webm", b"12345", "audio/webm")
        },
    )

    assert response.status_code == 413


def test_transcribe_voice_handles_missing_api_key(monkeypatch):
    def fake_transcribe_audio(path):
        raise RuntimeError("SARVAM_API_KEY is missing")

    monkeypatch.setattr(voice, "transcribe_audio", fake_transcribe_audio)

    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": ("sample.webm", b"fake audio data", "audio/webm")
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Sarvam API is not configured."


def test_transcribe_voice_handles_provider_failure(monkeypatch):
    def fake_transcribe_audio(path):
        raise Exception("Provider unavailable")

    monkeypatch.setattr(voice, "transcribe_audio", fake_transcribe_audio)

    response = client.post(
        "/api/voice/transcribe",
        files={
            "file": ("sample.webm", b"fake audio data", "audio/webm")
        },
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Speech transcription failed."


def test_transcribe_voice_accepts_browser_audio_variants_and_cors(monkeypatch):
    monkeypatch.setattr(
        voice,
        "transcribe_audio",
        lambda path: {
            "transcript": "Hello",
            "language_code": "en-IN",
            "language_probability": 0.99,
        },
    )

    for filename, content_type in [
        ("recording.webm", "audio/webm;codecs=opus"),
        ("recording.webm", "video/webm"),
        ("recording.ogg", "audio/opus"),
        ("recording.webm", "application/octet-stream"),
    ]:
        response = client.post(
            "/api/voice/transcribe",
            files={"file": (filename, b"fake audio data", content_type)},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
        assert response.status_code == 200, f"failed for {filename} ({content_type})"
        assert response.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
    