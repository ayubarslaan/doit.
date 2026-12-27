import base64
import logging
from functools import lru_cache
from pathlib import Path
import re
import threading
import time
from typing import Any

import httpx
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from app.core.config import (
    SARVAM_CONNECT_TIMEOUT_SECONDS,
    SARVAM_LLM_READ_TIMEOUT_SECONDS,
    SARVAM_WRITE_TIMEOUT_SECONDS,
    SARVAM_POOL_TIMEOUT_SECONDS,
    SARVAM_MAX_CONNECTIONS,
    SARVAM_MAX_KEEPALIVE_CONNECTIONS,
    SARVAM_STT_LANGUAGE_CODE,
    SARVAM_STT_MODEL,
    SARVAM_STT_READ_TIMEOUT_SECONDS,
    SARVAM_TTS_CODEC,
    SARVAM_TTS_CONNECT_TIMEOUT_SECONDS,
    SARVAM_TTS_MODEL,
    SARVAM_TTS_READ_TIMEOUT_SECONDS,
    SARVAM_TTS_SPEAKER,
    get_sarvam_api_key,
)

logger = logging.getLogger(__name__)
TTS_MAX_ATTEMPTS = 2
TTS_RETRY_BACKOFF_SECONDS = 0.25

_SUFFIX_TO_STT_CODEC = {
    ".webm": "webm",
    ".wav": "wav",
    ".ogg": "ogg",
    ".mp4": "mp4",
    ".mp3": "mp3",
}

SARVAM_STT_MODE = "codemix"
SARVAM_TTS_SUPPORTED_LANGUAGES = frozenset({
    "en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN",
    "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN",
})


class _SarvamTTSHttpClient(httpx.Client):
    """Retain distinct connect/read budgets despite the SDK's scalar timeout."""

    def __init__(
        self,
        connect_timeout: float,
        read_timeout: float,
        write_timeout: float = SARVAM_WRITE_TIMEOUT_SECONDS,
        pool_timeout: float = SARVAM_POOL_TIMEOUT_SECONDS,
    ):
        self._sarvam_timeout = httpx.Timeout(
            connect=connect_timeout,
            read=read_timeout,
            write=write_timeout,
            pool=pool_timeout,
        )
        super().__init__(
            timeout=self._sarvam_timeout,
            limits=httpx.Limits(
                max_connections=SARVAM_MAX_CONNECTIONS,
                max_keepalive_connections=min(
                    SARVAM_MAX_KEEPALIVE_CONNECTIONS, SARVAM_MAX_CONNECTIONS
                ),
            ),
        )

    def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
        # Sarvam SDK 0.1.52 passes its scalar timeout on each request.
        kwargs["timeout"] = self._sarvam_timeout
        return super().request(*args, **kwargs)


@lru_cache(maxsize=1)
def get_sarvam_client() -> SarvamAI:
    """Create the Sarvam LLM client with explicit connect/read limits."""
    return SarvamAI(
        api_subscription_key=get_sarvam_api_key(),
        timeout=SARVAM_LLM_READ_TIMEOUT_SECONDS,
        httpx_client=_SarvamTTSHttpClient(
            connect_timeout=SARVAM_CONNECT_TIMEOUT_SECONDS,
            read_timeout=SARVAM_LLM_READ_TIMEOUT_SECONDS,
        ),
    )


@lru_cache(maxsize=1)
def get_stt_client() -> SarvamAI:
    """Create the Sarvam STT client with explicit connect/read limits."""
    return SarvamAI(
        api_subscription_key=get_sarvam_api_key(),
        timeout=SARVAM_STT_READ_TIMEOUT_SECONDS,
        httpx_client=_SarvamTTSHttpClient(
            connect_timeout=SARVAM_CONNECT_TIMEOUT_SECONDS,
            read_timeout=SARVAM_STT_READ_TIMEOUT_SECONDS,
        ),
    )


@lru_cache(maxsize=1)
def get_tts_client() -> SarvamAI:
    """Create the TTS client with separate configurable connect/read limits."""
    return SarvamAI(
        api_subscription_key=get_sarvam_api_key(),
        timeout=SARVAM_TTS_READ_TIMEOUT_SECONDS,
        httpx_client=_SarvamTTSHttpClient(
            connect_timeout=SARVAM_TTS_CONNECT_TIMEOUT_SECONDS,
            read_timeout=SARVAM_TTS_READ_TIMEOUT_SECONDS,
        ),
    )


def transcribe_audio(
    audio_path: str | Path,
    language_code: str = SARVAM_STT_LANGUAGE_CODE,
) -> dict[str, Any]:
    """
    Transcribe audio using Sarvam Saaras.

    Returns the transcript and language detection metadata.
    """
    path = Path(audio_path)

    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")

    client = get_stt_client()
    started = time.perf_counter()
    codec = _SUFFIX_TO_STT_CODEC.get(path.suffix.lower())
    kwargs: dict[str, Any] = {
        "model": SARVAM_STT_MODEL,
        # Saaras v4 codemix preserves Indic script while keeping English terms
        # in Latin script, which is useful to both the user and the LLM.
        "mode": SARVAM_STT_MODE,
        "language_code": language_code,
        "request_options": {"max_retries": 0},
    }
    if codec:
        kwargs["input_audio_codec"] = codec

    try:
        with path.open("rb") as audio_file:
            response = client.speech_to_text.transcribe(
                file=audio_file,
                **kwargs,
            )
    except Exception as exc:
        log_sarvam_failure("sarvam_stt", exc)
        raise

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    detected_language = getattr(response, "language_code", None)
    logger.info(
        "voice.stage=sarvam_stt duration_ms=%.1f codec=%s language_code=%s",
        elapsed_ms,
        codec or "auto",
        detected_language or "unknown",
    )

    return {
        "transcript": response.transcript,
        "language_code": detected_language,
        "language_probability": getattr(
            response,
            "language_probability",
            None,
        ),
    }


def synthesize_speech(
    text: str,
    language_code: str = "en-IN",
    speaker: str | None = None,
    cancel_event: threading.Event | None = None,
) -> bytes:
    """Generate speech using the centralized Sarvam voice configuration."""
    if not text or not text.strip():
        raise ValueError("Speech text cannot be empty.")

    if language_code not in SARVAM_TTS_SUPPORTED_LANGUAGES:
        raise ValueError("Speech language is not supported by Sarvam Bulbul v4.")

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Speech synthesis cancelled.")

    client = get_tts_client()
    started = time.perf_counter()
    for attempt in range(1, TTS_MAX_ATTEMPTS + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Speech synthesis cancelled.")
        try:
            response = client.text_to_speech.convert(
                text=text,
                language_code=language_code,
                speaker=speaker or SARVAM_TTS_SPEAKER,
                model=SARVAM_TTS_MODEL,
                output_audio_codec=SARVAM_TTS_CODEC,
                # The SDK otherwise retries retryable status codes twice.
                # DoIt owns the single bounded retry for timeouts and 5xx.
                request_options={"max_retries": 0},
            )

            if not response.audios:
                raise RuntimeError("Sarvam returned no audio.")
            audio_bytes = base64.b64decode(response.audios[0], validate=True)
            if not audio_bytes:
                raise RuntimeError("Sarvam returned empty audio data.")
            logger.info(
                "voice.stage=sarvam_tts duration_ms=%.1f attempt=%d language_code=%s text_chars=%d audio_bytes=%d",
                round((time.perf_counter() - started) * 1000, 1),
                attempt,
                language_code,
                len(text),
                len(audio_bytes),
            )
            return audio_bytes
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Speech synthesis cancelled.") from exc
            retryable = _is_retryable_tts_error(exc)
            will_retry = retryable and attempt < TTS_MAX_ATTEMPTS
            _log_tts_failure(exc, attempt=attempt, will_retry=will_retry)
            if not will_retry:
                raise
            if cancel_event is not None:
                if cancel_event.wait(TTS_RETRY_BACKOFF_SECONDS):
                    raise RuntimeError("Speech synthesis cancelled.")
            else:
                time.sleep(TTS_RETRY_BACKOFF_SECONDS)

    raise RuntimeError("Sarvam TTS attempts exhausted.")


def _is_retryable_tts_error(exc: Exception) -> bool:
    if isinstance(exc, (httpx.ReadTimeout, httpx.ConnectTimeout)):
        return True
    return isinstance(exc, ApiError) and (exc.status_code or 0) >= 500


def _extract_safe_request_id(exc: Exception) -> str | None:
    headers = getattr(exc, "headers", None) or {}
    request_id = headers.get("x-request-id") or headers.get("request-id")
    if request_id is None:
        return None
    return re.sub(r"[^A-Za-z0-9._-]", "", str(request_id))[:100] or None


def log_sarvam_failure(stage: str, exc: Exception) -> None:
    """Log safe Sarvam failure metadata without prompts, transcripts, or bodies."""
    status_code = getattr(exc, "status_code", None)
    request_id = _extract_safe_request_id(exc)
    logger.warning(
        "Sarvam call failed: stage=%s exception_type=%s status_code=%s request_id=%s",
        stage,
        type(exc).__name__,
        status_code,
        request_id,
    )


def _log_tts_failure(exc: Exception, *, attempt: int, will_retry: bool) -> None:
    status_code = getattr(exc, "status_code", None)
    request_id = _extract_safe_request_id(exc)
    logger.warning(
        "Sarvam TTS attempt failed: exception_type=%s status_code=%s request_id=%s attempt=%s retrying=%s",
        type(exc).__name__,
        status_code,
        request_id,
        attempt,
        will_retry,
    )
