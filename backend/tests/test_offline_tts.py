import base64
import subprocess

import pytest

from app.services import offline_tts


def test_empty_text_is_rejected():
    with pytest.raises(ValueError, match="Speech text cannot be empty"):
        offline_tts.speak_offline("   ")


def test_speak_offline_uses_encoded_windows_speech(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(
            args=command,
            returncode=0,
        )

    monkeypatch.setattr(
        offline_tts.subprocess,
        "run",
        fake_run,
    )

    result = offline_tts.speak_offline("Hello from DoIt")

    assert result is True

    command = calls[0][0]

    assert command[0] == "powershell.exe"
    assert "-EncodedCommand" in command

    encoded_script = command[-1]
    script = base64.b64decode(encoded_script).decode("utf-16le")

    assert "System.Speech" in script
    assert "SelectVoice" in script

    voice_b64 = base64.b64encode(
        b"Microsoft Zira Desktop"
    ).decode("ascii")

    text_b64 = base64.b64encode(
        b"Hello from DoIt"
    ).decode("ascii")

    assert voice_b64 in script
    assert text_b64 in script

    assert "Microsoft Zira Desktop" not in script
    assert "Hello from DoIt" not in script

    assert calls[0][1]["capture_output"] is True
    assert calls[0][1]["timeout"] == 120
    assert calls[0][1]["check"] is True


def test_speak_offline_propagates_execution_failure(monkeypatch):
    def fake_run(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(
        offline_tts.subprocess,
        "run",
        fake_run,
    )

    with pytest.raises(subprocess.CalledProcessError):
        offline_tts.speak_offline("Hello from DoIt")


