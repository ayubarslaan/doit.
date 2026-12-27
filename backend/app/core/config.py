import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = PROJECT_ROOT / ".env"

load_dotenv(ENV_FILE, override=False)


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer.") from exc
    if value < 1:
        raise RuntimeError(f"{name} must be a positive integer.")
    return value


def _money(name: str, default: str = "0") -> Decimal:
    try:
        value = Decimal(os.getenv(name, default))
    except InvalidOperation as exc:
        raise RuntimeError(f"{name} must be a non-negative decimal amount.") from exc
    if not value.is_finite() or value < 0:
        raise RuntimeError(f"{name} must be a non-negative decimal amount.")
    return value


SARVAM_DOC_MAX_FILE_MB = _positive_int("SARVAM_DOC_MAX_FILE_MB", 20)
SARVAM_DOC_MAX_PAGES = _positive_int("SARVAM_DOC_MAX_PAGES", 50)
SARVAM_DOC_MAX_SESSION_FILES = _positive_int("SARVAM_DOC_MAX_SESSION_FILES", 5)
SARVAM_DOC_DAILY_PAGE_LIMIT = _positive_int("SARVAM_DOC_DAILY_PAGE_LIMIT", 100)
SARVAM_DOC_MAX_CONCURRENT_JOBS = _positive_int("SARVAM_DOC_MAX_CONCURRENT_JOBS", 2)
SARVAM_DOC_MAX_RETRIES = _positive_int("SARVAM_DOC_MAX_RETRIES", 1)
SARVAM_DOC_REQUIRE_COST_APPROVAL = os.getenv("SARVAM_DOC_REQUIRE_COST_APPROVAL", "true").lower() in {"1", "true", "yes"}
SARVAM_DOC_MONTHLY_BUDGET = _money("SARVAM_DOC_MONTHLY_BUDGET")
SARVAM_DOC_COSTS_PER_PAGE = {
    op: _money(f"SARVAM_DOC_COST_{op.upper()}_PER_PAGE")
    for op in ("parse", "extract", "classify", "split", "translate")
}


# Sarvam Speech Configuration
SARVAM_STT_MODEL = "saaras:v4"
SARVAM_STT_LANGUAGE_CODE = "unknown"

SARVAM_TTS_MODEL = "bulbul:v4-flash"
SARVAM_TTS_SPEAKER = os.getenv(
    "SARVAM_TTS_SPEAKER",
    "simran_enhi_customer",
)
SARVAM_TTS_CODEC = "wav"


def _positive_timeout(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive number of seconds.") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive number of seconds.")
    return value


SARVAM_CONNECT_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_CONNECT_TIMEOUT_SECONDS", 10.0
)
SARVAM_WRITE_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_WRITE_TIMEOUT_SECONDS", 20.0
)
SARVAM_POOL_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_POOL_TIMEOUT_SECONDS", 5.0
)
SARVAM_MAX_CONNECTIONS = int(os.getenv("SARVAM_MAX_CONNECTIONS", "20"))
SARVAM_MAX_KEEPALIVE_CONNECTIONS = int(os.getenv("SARVAM_MAX_KEEPALIVE_CONNECTIONS", "10"))
if SARVAM_MAX_CONNECTIONS < 1 or SARVAM_MAX_KEEPALIVE_CONNECTIONS < 1:
    raise RuntimeError("Sarvam connection limits must be positive integers.")
SARVAM_STT_READ_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_STT_READ_TIMEOUT_SECONDS", 20.0
)
SARVAM_LLM_READ_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_LLM_READ_TIMEOUT_SECONDS", 25.0
)
SARVAM_TTS_CONNECT_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_TTS_CONNECT_TIMEOUT_SECONDS", 10.0
)
SARVAM_TTS_READ_TIMEOUT_SECONDS = _positive_timeout(
    "SARVAM_TTS_READ_TIMEOUT_SECONDS", 20.0
)

# Bounded waits inside SSE streaming endpoints so stalled providers fail cleanly.
SSE_LLM_CHUNK_TIMEOUT_SECONDS = _positive_timeout(
    "SSE_LLM_CHUNK_TIMEOUT_SECONDS", 25.0
)
SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS = _positive_timeout(
    "SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS", 35.0
)
SSE_TTS_SEGMENT_TIMEOUT_SECONDS = _positive_timeout(
    "SSE_TTS_SEGMENT_TIMEOUT_SECONDS", 25.0
)


def get_sarvam_api_key() -> str:
    api_key = os.getenv("SARVAM_API_KEY")

    if not api_key:
        raise RuntimeError(
            "SARVAM_API_KEY is missing from the project environment."
        )

    return api_key
