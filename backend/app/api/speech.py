import base64
import logging
import time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.integrations.sarvam import synthesize_speech


router = APIRouter(prefix="/api/speech", tags=["Speech"])
logger = logging.getLogger(__name__)


class SpeechSynthesisRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    language_code: Literal[
        "en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN",
        "ml-IN", "mr-IN", "gu-IN", "pa-IN", "od-IN",
    ]


@router.post("/synthesize")
async def synthesize(request: SpeechSynthesisRequest):
    """Return Sarvam audio without creating or modifying conversation history."""
    started = time.perf_counter()
    try:
        audio = await run_in_threadpool(
            synthesize_speech,
            text=request.text,
            language_code=request.language_code,
        )
        logger.info(
            "voice.endpoint=speech_synthesize duration_ms=%.1f language_code=%s text_chars=%d audio_bytes=%d success=true",
            round((time.perf_counter() - started) * 1000, 1),
            request.language_code,
            len(request.text),
            len(audio),
        )
        return {"success": True, "audio_base64": base64.b64encode(audio).decode("ascii"), "error": None}
    except Exception as speech_error:
        logger.warning(
            "voice.endpoint=speech_synthesize duration_ms=%.1f language_code=%s text_chars=%d success=false exception_type=%s",
            round((time.perf_counter() - started) * 1000, 1),
            request.language_code,
            len(request.text),
            type(speech_error).__name__,
        )
        return {"success": False, "audio_base64": None, "error": "Spoken audio is temporarily unavailable."}
