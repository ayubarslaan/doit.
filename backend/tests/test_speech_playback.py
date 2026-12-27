from pathlib import Path

import pytest

from app.services import speech_playback


def test_empty_audio_is_rejected():
    with pytest.raises(ValueError, match="Audio data cannot be empty"):
        speech_playback.play_audio(b"")


def test_play_audio_uses_ducking_and_removes_temp_file(monkeypatch):
    playback_calls = []
    ducking_calls = []

    class FakeDucking:
        def __enter__(self):
            ducking_calls.append("entered")

        def __exit__(self, exc_type, exc_value, traceback):
            ducking_calls.append("exited")

    def fake_play_sound(path, flags):
        playback_calls.append((path, flags))
        assert Path(path).read_bytes() == b"fake wav audio"

    monkeypatch.setattr(speech_playback, "_LOCAL_PLAYBACK_AVAILABLE", True)
    monkeypatch.setattr(speech_playback, "_LOCAL_PLAYBACK_AVAILABLE", True)
    monkeypatch.setattr(speech_playback, "_LOCAL_PLAYBACK_AVAILABLE", True)
    monkeypatch.setattr(
        speech_playback,
        "audio_ducking",
        lambda: FakeDucking(),
    )
    monkeypatch.setattr(
        speech_playback.winsound,
        "PlaySound",
        fake_play_sound,
    )

    result = speech_playback.play_audio(b"fake wav audio")

    assert result is True
    assert ducking_calls == ["entered", "exited"]
    assert len(playback_calls) == 1
    assert not Path(playback_calls[0][0]).exists()


def test_temp_file_removed_when_playback_fails(monkeypatch):
    created_paths = []

    class FakeDucking:
        def __enter__(self):
            pass

        def __exit__(self, exc_type, exc_value, traceback):
            pass

    def fake_play_sound(path, flags):
        created_paths.append(Path(path))
        raise RuntimeError("Simulated playback failure")

    monkeypatch.setattr(
        speech_playback,
        "audio_ducking",
        lambda: FakeDucking(),
    )
    monkeypatch.setattr(
        speech_playback.winsound,
        "PlaySound",
        fake_play_sound,
    )

    with pytest.raises(RuntimeError, match="Simulated playback failure"):
        speech_playback.play_audio(b"fake wav audio")

    assert len(created_paths) == 1
    assert not created_paths[0].exists()


def test_speak_text_connects_generation_to_playback(monkeypatch):
    calls = []

    def fake_synthesize_speech(text, language_code, speaker):
        calls.append(("generate", text, language_code, speaker))
        return b"fake wav audio"

    def fake_play_audio(audio_bytes):
        calls.append(("play", audio_bytes))
        return True

    monkeypatch.setattr(
        speech_playback,
        "synthesize_speech",
        fake_synthesize_speech,
    )
    monkeypatch.setattr(
        speech_playback,
        "play_audio",
        fake_play_audio,
    )

    result = speech_playback.speak_text("Hello from DoIt")

    assert result is True
    assert calls == [
        ("generate", "Hello from DoIt", "en-IN", "simran_enhi_customer"),
        ("play", b"fake wav audio"),
    ]
    