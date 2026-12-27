import tempfile
import time
from pathlib import Path
import logging
from fastapi import APIRouter, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.integrations.sarvam import transcribe_audio

router = APIRouter(prefix="/api/voice", tags=["Voice"])
logger = logging.getLogger(__name__)

MAX_AUDIO_SIZE = 10 * 1024 * 1024  # 10 MB

SUPPORTED_AUDIO_TYPES = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/mp4": ".mp4",
    "audio/x-m4a": ".mp4",
    "audio/aac": ".aac",
    "audio/mpeg": ".mp3",
}

SUPPORTED_EXTENSIONS = {".webm", ".wav", ".ogg", ".mp4", ".mp3"}


@router.post("/transcribe")
async def transcribe_voice(file: UploadFile = File(...)):
    request_started = time.perf_counter()
    content_type = (file.content_type or "").split(";")[0].strip().lower()

    extension = SUPPORTED_AUDIO_TYPES.get(content_type)
    if not extension and content_type in {"", "application/octet-stream"} and file.filename:
        suffix = Path(file.filename).suffix.lower()
        if suffix in SUPPORTED_EXTENSIONS:
            extension = suffix
    if not extension:
        logger.warning(
            "voice.endpoint=transcribe rejected=unsupported_format content_type=%s",
            content_type or "unknown",
        )
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported audio format: {content_type or 'unknown'}",
        )

    temp_path = None

    try:
        upload_started = time.perf_counter()
        with tempfile.NamedTemporaryFile(
            suffix=extension,
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)

            total_size = 0

            while chunk := await file.read(1024 * 1024):
                total_size += len(chunk)

                if total_size > MAX_AUDIO_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="Audio file exceeds the 10 MB limit.",
                    )

                temp_file.write(chunk)
        upload_ms = round((time.perf_counter() - upload_started) * 1000, 1)

        if total_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Audio file is empty.",
            )

        stt_started = time.perf_counter()
        result = await run_in_threadpool(transcribe_audio, temp_path)
        stt_ms = round((time.perf_counter() - stt_started) * 1000, 1)
        total_ms = round((time.perf_counter() - request_started) * 1000, 1)
        logger.info(
            "voice.endpoint=transcribe upload_ms=%.1f stt_ms=%.1f total_ms=%.1f audio_bytes=%d content_type=%s language_code=%s",
            upload_ms,
            stt_ms,
            total_ms,
            total_size,
            content_type,
            result.get("language_code") or "unknown",
        )

        return result

    except HTTPException:
        raise

    except RuntimeError as exc:
        if "SARVAM_API_KEY is missing" in str(exc):
            raise HTTPException(
                status_code=503,
                detail="Sarvam API is not configured.",
            ) from exc

        logger.warning("Sarvam transcription failed exception_type=%s", type(exc).__name__)

        raise HTTPException(
            status_code=502,
            detail="Speech transcription provider failed.",
        ) from exc

    except Exception as exc:
        logger.warning("Speech transcription failed exception_type=%s", type(exc).__name__)

        raise HTTPException(
            status_code=502,
            detail="Speech transcription failed.",
        ) from exc

    finally:
        await file.close()

        if temp_path and temp_path.exists():
            temp_path.unlink()
            
