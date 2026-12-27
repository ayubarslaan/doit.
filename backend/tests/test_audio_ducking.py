from types import SimpleNamespace

import pytest

from app.services import audio_ducking


class FakeVolumeControl:
    def __init__(self, volume=1.0):
        self.volume = volume

    def GetMasterVolume(self):
        return self.volume

    def SetMasterVolume(self, volume, event_context):
        self.volume = volume


class FakeProcess:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class FakeSession:
    def __init__(self, name, volume=1.0):
        self.Process = FakeProcess(name)
        self.SimpleAudioVolume = FakeVolumeControl(volume)


@pytest.fixture(autouse=True)
def reset_ducking_state():
    audio_ducking._saved_sessions.clear()
    audio_ducking._ducking_active = False
    yield
    audio_ducking.restore_audio()


def test_duck_and_restore_audio(monkeypatch):
    chrome = FakeSession("chrome.exe", 1.0)

    monkeypatch.setattr(
        audio_ducking.AudioUtilities,
        "GetAllSessions",
        lambda: [chrome],
    )

    assert audio_ducking.duck_audio()

    assert chrome.SimpleAudioVolume.volume == 0.25

    assert audio_ducking.restore_audio()

    assert chrome.SimpleAudioVolume.volume == 1.0


def test_excluded_process_is_not_modified(monkeypatch):
    powershell = FakeSession("powershell.exe", 1.0)

    monkeypatch.setattr(
        audio_ducking.AudioUtilities,
        "GetAllSessions",
        lambda: [powershell],
    )

    audio_ducking.duck_audio()

    assert powershell.SimpleAudioVolume.volume == 1.0


def test_context_manager_restores_after_exception(monkeypatch):
    chrome = FakeSession("chrome.exe", 0.8)

    monkeypatch.setattr(
        audio_ducking.AudioUtilities,
        "GetAllSessions",
        lambda: [chrome],
    )

    with pytest.raises(RuntimeError):
        with audio_ducking.audio_ducking():
            assert chrome.SimpleAudioVolume.volume == 0.25
            raise RuntimeError("Simulated speech failure")

    assert chrome.SimpleAudioVolume.volume == 0.8


def test_invalid_volume_is_rejected():
    with pytest.raises(ValueError):
        audio_ducking.duck_audio(1.5)
        