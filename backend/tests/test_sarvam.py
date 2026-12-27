import base64
from types import SimpleNamespace

import httpx
import pytest
from sarvamai.core.api_error import ApiError

from app.integrations import sarvam


def test_transcribe_audio_with_mock(tmp_path, monkeypatch):
    audio_file = tmp_path / "sample.wav"
    audio_file.write_bytes(b"fake audio data")

    fake_client = SimpleNamespace(
    speech_to_text=SimpleNamespace(
        transcribe=lambda **kwargs: SimpleNamespace(
            transcript="Create a reminder for tomorrow.",
            language_code="en-IN",
            language_probability=0.98,
        )
    )
)

    monkeypatch.setattr(
        sarvam,
        "get_stt_client",
        lambda: fake_client,
    )

    result = sarvam.transcribe_audio(audio_file)

    assert result["transcript"] == "Create a reminder for tomorrow."
    assert result["language_code"] == "en-IN"
    assert result["language_probability"] == 0.98


def test_transcribe_requests_automatic_code_mixed_detection(tmp_path, monkeypatch):
    audio_file = tmp_path / "mixed.webm"
    audio_file.write_bytes(b"fake mixed speech")
    captured = {}

    def transcribe(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            transcript="कल मेरा assignment जमा है",
            language_code="hi-IN",
            language_probability=0.81,
        )

    monkeypatch.setattr(
        sarvam,
        "get_stt_client",
        lambda: SimpleNamespace(speech_to_text=SimpleNamespace(transcribe=transcribe)),
    )

    result = sarvam.transcribe_audio(audio_file)

    assert captured["language_code"] == "unknown"
    assert captured["mode"] == "codemix"
    assert result["transcript"] == "कल मेरा assignment जमा है"
    assert result["language_code"] == "hi-IN"
    assert result["language_probability"] == 0.81


def test_synthesize_speech_with_mock(monkeypatch):
    expected_audio = b"fake generated audio"
    encoded_audio = base64.b64encode(expected_audio).decode("utf-8")

    fake_client = SimpleNamespace(
        text_to_speech=SimpleNamespace(
            convert=lambda **kwargs: SimpleNamespace(
                audios=[encoded_audio]
            )
        )
    )

    monkeypatch.setattr(
        sarvam,
        "get_tts_client",
        lambda: fake_client,
    )

    result = sarvam.synthesize_speech("Hello from DoIt")

    assert result == expected_audio


def test_synthesize_speech_uses_configured_companion_persona_for_supported_locales(monkeypatch):
    requests = []
    audio = base64.b64encode(b"localized audio").decode("ascii")

    def convert(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(audios=[audio])

    monkeypatch.setattr(
        sarvam,
        "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    for code in ("en-IN", "hi-IN", "bn-IN", "ta-IN", "pa-IN"):
        assert sarvam.synthesize_speech("Localized text", language_code=code) == b"localized audio"

    assert [request["language_code"] for request in requests] == [
        "en-IN", "hi-IN", "bn-IN", "ta-IN", "pa-IN"
    ]
    assert all(request["speaker"] == sarvam.SARVAM_TTS_SPEAKER for request in requests)


def test_synthesize_speech_retries_timeout_once_then_succeeds(monkeypatch):
    attempts = []
    audio = base64.b64encode(b"wav bytes").decode("ascii")

    def convert(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("read timed out")
        return SimpleNamespace(audios=[audio])

    fake_client = SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert))
    monkeypatch.setattr(sarvam, "get_tts_client", lambda: fake_client)
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    assert sarvam.synthesize_speech("Hello from DoIt") == b"wav bytes"
    assert len(attempts) == 2
    assert attempts[0]["request_options"] == {"max_retries": 0}
    assert attempts[1]["request_options"] == {"max_retries": 0}
    assert attempts[0]["model"] == "bulbul:v4-flash"
    assert attempts[0]["speaker"] == "simran_enhi_customer"


def test_synthesize_speech_retries_connect_timeout_once(monkeypatch):
    attempts = []
    audio = base64.b64encode(b"connected").decode("ascii")

    def convert(**_):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectTimeout("connect timed out")
        return SimpleNamespace(audios=[audio])

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    assert sarvam.synthesize_speech("Hello from DoIt") == b"connected"
    assert len(attempts) == 2


def test_synthesize_speech_both_timeouts_raise_after_two_attempts(monkeypatch):
    attempts = []

    def convert(**_):
        attempts.append(1)
        raise httpx.ReadTimeout("read timed out")

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    with pytest.raises(httpx.ReadTimeout):
        sarvam.synthesize_speech("Hello from DoIt")
    assert len(attempts) == 2


def test_synthesize_speech_does_not_retry_authentication_failure(monkeypatch):
    attempts = []

    def convert(**_):
        attempts.append(1)
        raise ApiError(status_code=401, body="unauthorized")

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    with pytest.raises(ApiError) as error:
        sarvam.synthesize_speech("Hello from DoIt")
    assert error.value.status_code == 401
    assert len(attempts) == 1


def test_synthesize_speech_does_not_retry_invalid_request(monkeypatch):
    attempts = []

    def convert(**_):
        attempts.append(1)
        raise ApiError(status_code=400, body="invalid request")

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    with pytest.raises(ApiError) as error:
        sarvam.synthesize_speech("Hello from DoIt")
    assert error.value.status_code == 400
    assert len(attempts) == 1


def test_synthesize_speech_retries_server_error_once(monkeypatch):
    attempts = []
    audio = base64.b64encode(b"server recovered").decode("ascii")

    def convert(**_):
        attempts.append(1)
        if len(attempts) == 1:
            raise ApiError(status_code=503, headers={"x-request-id": "req-123"})
        return SimpleNamespace(audios=[audio])

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    assert sarvam.synthesize_speech("Hello from DoIt") == b"server recovered"
    assert len(attempts) == 2


def test_tts_error_logging_uses_only_safe_diagnostics(monkeypatch, caplog):
    attempts = []

    def convert(**_):
        attempts.append(1)
        raise ApiError(
            status_code=503,
            headers={"x-request-id": "request-55", "authorization": "secret-header"},
            body="secret-body",
        )

    monkeypatch.setattr(
        sarvam, "get_tts_client",
        lambda: SimpleNamespace(text_to_speech=SimpleNamespace(convert=convert)),
    )
    monkeypatch.setattr(sarvam.time, "sleep", lambda _: None)

    with pytest.raises(ApiError):
        sarvam.synthesize_speech("Hello from DoIt")
    assert len(attempts) == 2
    assert "InternalServerError" not in caplog.text
    assert "ApiError" in caplog.text
    assert "503" in caplog.text
    assert "request-55" in caplog.text
    assert "secret-header" not in caplog.text
    assert "secret-body" not in caplog.text


def test_tts_http_client_uses_separate_connect_and_read_timeouts(monkeypatch):
    captured = {}

    def fake_request(self, *args, **kwargs):
        captured.update(kwargs)
        return httpx.Response(200)

    monkeypatch.setattr(httpx.Client, "request", fake_request)
    client = sarvam._SarvamTTSHttpClient(connect_timeout=7, read_timeout=60)
    try:
        client.request("GET", "https://sarvam.invalid")
    finally:
        client.close()

    assert captured["timeout"].connect == 7
    assert captured["timeout"].read == 60
    assert captured["timeout"].write == sarvam.SARVAM_WRITE_TIMEOUT_SECONDS
    assert captured["timeout"].pool == sarvam.SARVAM_POOL_TIMEOUT_SECONDS
    assert client._transport._pool._max_connections == sarvam.SARVAM_MAX_CONNECTIONS
    assert client._transport._pool._max_keepalive_connections == min(
        sarvam.SARVAM_MAX_KEEPALIVE_CONNECTIONS, sarvam.SARVAM_MAX_CONNECTIONS
    )


def test_synthesize_speech_rejects_empty_text(monkeypatch):
    def unexpected_client_call():
        pytest.fail("Sarvam client should not be initialized.")

    monkeypatch.setattr(
        sarvam,
        "get_sarvam_client",
        unexpected_client_call,
    )

    with pytest.raises(ValueError, match="Speech text cannot be empty"):
        sarvam.synthesize_speech("   ")


def test_synthesize_speech_rejects_unsupported_language_without_provider_call(monkeypatch):
    monkeypatch.setattr(
        sarvam,
        "get_tts_client",
        lambda: pytest.fail("unsupported language must not call Sarvam"),
    )
    with pytest.raises(ValueError, match="not supported"):
        sarvam.synthesize_speech("اردو متن", language_code="ur-IN")
