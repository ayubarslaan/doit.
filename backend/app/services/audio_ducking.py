import logging
import threading
from contextlib import contextmanager

from pycaw.pycaw import AudioUtilities


logger = logging.getLogger(__name__)

DUCK_VOLUME = 0.25

# Processes that may be responsible for DoIt's own audio.
EXCLUDED_PROCESSES = {
    "python.exe",
    "powershell.exe",
    "pwsh.exe",
    "rtkauduservice64.exe",
}

_lock = threading.RLock()
_saved_sessions = {}
_ducking_active = False


def duck_audio(volume: float = DUCK_VOLUME) -> bool:
    """
    Temporarily lower other identifiable application audio sessions.

    Original volumes are saved for exact restoration.
    Windows master volume is never modified.
    """
    global _ducking_active

    if not 0.0 <= volume <= 1.0:
        raise ValueError("Volume must be between 0.0 and 1.0.")

    with _lock:
        if _ducking_active:
            return False

        _saved_sessions.clear()

        try:
            for session in AudioUtilities.GetAllSessions():
                process = session.Process

                if process is None:
                    continue

                process_name = process.name().lower()

                if process_name in EXCLUDED_PROCESSES:
                    continue

                try:
                    control = session.SimpleAudioVolume
                    original_volume = control.GetMasterVolume()

                    if original_volume <= volume:
                        continue

                    _saved_sessions[id(session)] = (
                        control,
                        original_volume,
                    )

                    control.SetMasterVolume(volume, None)

                except Exception as exc:
                    logger.warning("Could not duck an audio session exception_type=%s", type(exc).__name__)

            _ducking_active = True
            logger.info(
                "Audio ducking activated for %d sessions.",
                len(_saved_sessions),
            )
            return True

        except Exception as exc:
            logger.warning("Audio ducking failed exception_type=%s", type(exc).__name__)
            restore_audio()
            return False


def restore_audio() -> bool:
    """Restore every captured session to its original volume."""
    global _ducking_active

    with _lock:
        if not _saved_sessions:
            _ducking_active = False
            return False

        restored = 0

        for control, original_volume in list(_saved_sessions.values()):
            try:
                control.SetMasterVolume(original_volume, None)
                restored += 1
            except Exception as exc:
                logger.warning("Could not restore an audio session exception_type=%s", type(exc).__name__)

        _saved_sessions.clear()
        _ducking_active = False

        logger.info("Restored %d audio sessions.", restored)
        return restored > 0


@contextmanager
def audio_ducking(volume: float = DUCK_VOLUME):
    """
    Serialize speech audio operations and safely restore volumes.
    """
    with _lock:
        duck_audio(volume)

        try:
            yield
        finally:
            restore_audio()
            
