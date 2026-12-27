import logging
import os
import tempfile
from pathlib import Path

try:
    import winsound
except ImportError:
    class _UnavailableWinSound:
        SND_FILENAME = 0
        @staticmethod
        def PlaySound(*args, **kwargs):
            raise OSError("Local Windows audio playback is unavailable.")
    winsound = _UnavailableWinSound()
_LOCAL_PLAYBACK_AVAILABLE = os.name == "nt" and winsound.__class__.__name__ != "_UnavailableWinSound"

from app.core.config import SARVAM_TTS_SPEAKER
from app.integrations.sarvam import synthesize_speech
from app.services.audio_ducking import audio_ducking

logger = logging.getLogger(__name__)


def speak_text(text: str, language_code: str = "en-IN", speaker: str = SARVAM_TTS_SPEAKER) -> bool:
    audio_bytes = synthesize_speech(text=text, language_code=language_code, speaker=speaker)
    return play_audio(audio_bytes)


def play_audio(audio_bytes: bytes) -> bool:
    """Play locally on Windows; cloud deployments return audio to the browser."""
    if not audio_bytes:
        raise ValueError("Audio data cannot be empty.")
    if not _LOCAL_PLAYBACK_AVAILABLE:
        logger.info("Local playback unavailable; use browser audio playback.")
        return False
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            handle.write(audio_bytes)
            temporary_path = Path(handle.name)
        with audio_ducking():
            winsound.PlaySound(str(temporary_path), winsound.SND_FILENAME)
        return True
    except Exception:
        logger.exception("Speech playback failed.")
        raise
    finally:
        if temporary_path and temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                logger.exception("Could not remove temporary audio file.")
