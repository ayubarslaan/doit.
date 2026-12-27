"""Unified lightweight capability entry point for the existing conversation UI."""
import base64
import logging
import re
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.database.store import (
    add_conversation_message,
    get_conversation,
    initialize_database,
    list_conversation_messages,
)
from app.database.store import get_social_draft, get_social_conversation, update_social_draft
from app.services.social_evaluation import evaluate_social_draft
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.integrations.sarvam import synthesize_speech
from app.services.assistant_capabilities import handle_capability_request
from app.services.conversation import (
    language_code_for_name,
    language_name_for_code,
    response_tts_language,
    select_response_language,
)
from app.services.intelligence import observe_user_facts, observe_user_outcome

router = APIRouter(prefix="/api/assistant", tags=["Assistant capabilities"])
logger = logging.getLogger(__name__)


class CapabilityRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    request_id: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=4000)
    language_code: str | None = Field(default=None, min_length=2, max_length=20)
    transcript: str | None = Field(default=None, max_length=30000)


class DraftEditRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    request_id: str = Field(min_length=1, max_length=100)
    message_id: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=12000)
    draft_id: str | None = Field(default=None, max_length=100)


@router.post("/message")
async def capability_message(request: CapabilityRequest):
    try:
        UUID(request.request_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid request ID.") from exc

    initialize_database()
    if get_conversation(request.conversation_id, LOCAL_DEMO_USER_ID) is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    history = list_conversation_messages(request.conversation_id, LOCAL_DEMO_USER_ID) or []
    for message in reversed(history):
        metadata = message.get("metadata") or {}
        if metadata.get("capability_request_id") == request.request_id and message.get("role") == "assistant":
            return {"handled": True, "assistant_message": message, "speech": {"audio_base64": None, "error": None}}
    previous_user = next((item for item in reversed(history) if item.get("role") == "user"), None)
    previous_meta = (previous_user or {}).get("metadata") or {}
    previous_assistant = next((item for item in reversed(history) if item.get("role") == "assistant"), None)
    previous_capability = ((previous_assistant or {}).get("metadata") or {}).get("capability")
    if previous_capability and previous_capability.get("type") == "email_summary":
        previous_capability = {
            **previous_capability,
            "email_reply_confirmation": bool(re.search(
                r"\b(?:would you like|want me to|should i)\b.{0,50}\b(?:draft|write|prepare)\b.{0,30}\b(?:reply|response)\b",
                str((previous_assistant or {}).get("content", "")), re.I,
            )),
        }
    previous_language = previous_meta.get("response_language") or language_name_for_code(previous_meta.get("language_code"))
    response_language = select_response_language(request.content, request.language_code, previous_language)

    try:
        result = await run_in_threadpool(
            handle_capability_request,
            message=request.content.strip(),
            response_language=response_language,
            transcript=request.transcript,
            previous_capability=previous_capability,
        )
    except PermissionError as exc:
        # Do not return provider or message content in diagnostics.
        logger.warning("assistant capability failed exception_type=%s", type(exc).__name__)
        result = {"content": "Gmail read access is unavailable. Reconnect Google and grant Gmail read access, then try again.", "capability": {"type": "integration_error"}}
    except ValueError as exc:
        logger.warning("assistant capability failed exception_type=%s", type(exc).__name__)
        result = {"content": "I couldn’t find the connected Google account. Connect Gmail and try again.", "capability": {"type": "integration_error"}}
    except RuntimeError as exc:
        logger.warning("assistant capability failed exception_type=%s", type(exc).__name__)
        result = {"content": "The connected Google account needs to be reconnected. Please reconnect it and try again.", "capability": {"type": "integration_error"}}
    except Exception as exc:
        logger.warning("assistant capability failed exception_type=%s", type(exc).__name__)
        result = {"content": "I couldn’t complete that request right now. Please try again.", "capability": {"type": "integration_error"}}

    if result is None:
        return {"handled": False}

    user_message = add_conversation_message(
        request.conversation_id, LOCAL_DEMO_USER_ID, "user", request.content.strip(),
        metadata={
            "language_code": request.language_code or language_code_for_name(response_language),
            "response_language": response_language,
            "capability_request_id": request.request_id,
        },
    )
    observe_user_outcome(LOCAL_DEMO_USER_ID, request.content.strip(), user_message.get("id"))
    observe_user_facts(LOCAL_DEMO_USER_ID, request.content.strip(), user_message.get("id"))
    assistant_message = add_conversation_message(
        request.conversation_id, LOCAL_DEMO_USER_ID, "assistant", result["content"],
        metadata={
            "response_language": response_language,
            "capability_request_id": request.request_id,
            "capability": result.get("capability"),
        },
    )
    tts_language = response_tts_language(result["content"], request.language_code, response_language)
    speech = {"audio_base64": None, "language_code": tts_language, "error": None}
    if tts_language:
        try:
            audio = await run_in_threadpool(synthesize_speech, result["content"], tts_language)
            speech["audio_base64"] = base64.b64encode(audio).decode("ascii")
        except Exception as exc:
            logger.warning("assistant capability speech failed exception_type=%s", type(exc).__name__)
            speech["error"] = "Spoken audio is temporarily unavailable."
    else:
        speech["error"] = "Spoken audio is unavailable for this language."
    return {"handled": True, "user_message": user_message, "assistant_message": assistant_message, "speech": speech}


@router.patch("/draft")
async def edit_capability_draft(request: DraftEditRequest):
    try:
        UUID(request.request_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid request ID.") from exc
    initialize_database()
    if get_conversation(request.conversation_id, LOCAL_DEMO_USER_ID) is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    history = list_conversation_messages(request.conversation_id, LOCAL_DEMO_USER_ID) or []
    for item in history:
        metadata = item.get("metadata") or {}
        if item.get("role") == "assistant" and metadata.get("capability_request_id") == request.request_id:
            return {"success": True, "assistant_message": item}
    source = next((item for item in history if item.get("id") == request.message_id and item.get("role") == "assistant"), None)
    capability = ((source or {}).get("metadata") or {}).get("capability")
    if not capability or capability.get("type") not in {"email_draft", "social_drafts"}:
        raise HTTPException(status_code=404, detail="Draft not found.")
    if capability.get("type") == "email_draft":
        capability = {**capability, "draft": request.content.strip(), "sent": False}
    else:
        draft = get_social_draft(request.draft_id or "")
        social_conversation = get_social_conversation(draft["conversation_id"], LOCAL_DEMO_USER_ID) if draft else None
        if not draft or not social_conversation:
            raise HTTPException(status_code=404, detail="Draft not found.")
        capability = {**capability}
        changed = update_social_draft(draft["id"], request.content.strip(), status="draft")
        changed["evaluation"] = evaluate_social_draft(platform=changed["platform"], content=changed["content"])
        capability["drafts"] = [changed if item.get("id") == changed["id"] else item for item in capability.get("drafts", [])]
    assistant = add_conversation_message(
        request.conversation_id, LOCAL_DEMO_USER_ID, "assistant", "Draft updated.",
        metadata={"capability": capability, "capability_request_id": request.request_id},
    )
    return {"success": True, "assistant_message": assistant}
