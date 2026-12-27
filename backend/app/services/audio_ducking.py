import logging
import threading
from contextlib import contextmanager

try:
    from pycaw.pycaw import AudioUtilities
except ImportError:
    class _UnavailableAudioUtilities:
        @staticmethod
        def GetAllSessions():
            return []
    AudioUtilities = _UnavailableAudioUtilities()

logger = logging.getLogger(__name__)
DUCK_VOLUME = 0.25
EXCLUDED_PROCESSES = {"python.exe", "powershell.exe", "pwsh.exe", "rtkauduservice64.exe"}
_lock = threading.RLock()
_saved_sessions = {}
_ducking_active = False


def duck_audio(volume: float = DUCK_VOLUME) -> bool:
    global _ducking_active
    if not 0.0 <= volume <= 1.0:
        raise ValueError("Volume must be between 0.0 and 1.0.")
    if AudioUtilities is None:
        return False
    with _lock:
        if _ducking_active:
            return False
        _saved_sessions.clear()
        try:
            for session in AudioUtilities.GetAllSessions():
                process = session.Process
                if process is None or process.name().lower() in EXCLUDED_PROCESSES:
                    continue
                try:
                    control = session.SimpleAudioVolume
                    original = control.GetMasterVolume()
                    if original <= volume:
                        continue
                    _saved_sessions[id(session)] = (control, original)
                    control.SetMasterVolume(volume, None)
                except Exception as exc:
                    logger.warning("Could not duck audio session exception_type=%s", type(exc).__name__)
            _ducking_active = True
            return True
        except Exception as exc:
            logger.warning("Audio ducking failed exception_type=%s", type(exc).__name__)
            restore_audio()
            return False


def restore_audio() -> bool:
    global _ducking_active
    with _lock:
        if not _saved_sessions:
            _ducking_active = False
            return False
        restored = 0
        for control, original in list(_saved_sessions.values()):
            try:
                control.SetMasterVolume(original, None)
                restored += 1
            except Exception as exc:
                logger.warning("Could not restore audio session exception_type=%s", type(exc).__name__)
        _saved_sessions.clear()
        _ducking_active = False
        return restored > 0


@contextmanager
def audio_ducking(volume: float = DUCK_VOLUME):
    with _lock:
        duck_audio(volume)
        try:
            yield
        finally:
            restore_audio()
