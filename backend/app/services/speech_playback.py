import logging
import tempfile
import winsound

from pathlib import Path

from app.core.config import SARVAM_TTS_SPEAKER
from app.integrations.sarvam import synthesize_speech
from app.services.audio_ducking import audio_ducking


logger = logging.getLogger(__name__)


def speak_text(
    text: str,
    language_code: str = "en-IN",
    speaker: str = SARVAM_TTS_SPEAKER,
) -> bool:
    """Generate speech and play it through DoIt's local audio service."""
    audio_bytes = synthesize_speech(
        text=text,
        language_code=language_code,
        speaker=speaker,
    )

    return play_audio(audio_bytes)


def play_audio(audio_bytes: bytes) -> bool:
    """
    Play WAV audio bytes synchronously while ducking other applications.

    Original application volumes are restored after playback,
    including when playback raises an exception.
    """
    if not audio_bytes:
        raise ValueError("Audio data cannot be empty.")

    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            suffix=".wav",
            delete=False,
        ) as temporary_file:
            temporary_file.write(audio_bytes)
            temporary_path = Path(temporary_file.name)

        with audio_ducking():
            winsound.PlaySound(
                str(temporary_path),
                winsound.SND_FILENAME,
            )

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
                