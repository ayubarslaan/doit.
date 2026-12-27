import asyncio
import base64
import json
import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from datetime import datetime
from typing import Literal

from app.database.store import (
    add_conversation_message,
    create_conversation,
    get_conversation,
    initialize_database,
    list_conversation_messages,
    list_tasks,
    approve_quest as save_approved_quest,
    dismiss_quest_proposal as dismiss_saved_quest_proposal,
)
from app.database.world_store import ensure_world_for_quest
from app.core.config import (
    SSE_LLM_CHUNK_TIMEOUT_SECONDS,
    SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS,
    SSE_TTS_SEGMENT_TIMEOUT_SECONDS,
)
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.integrations.google_calendar import list_upcoming_calendar_events
from app.database.google_accounts import list_google_accounts
from app.integrations.sarvam import log_sarvam_failure, synthesize_speech
from app.services.conversation import (
    generate_conversation_response,
    stream_conversation_response,
    select_response_language,
    language_code_for_name,
    language_name_for_code,
    response_tts_language,
    infer_orb_expression,
    is_task_list_request,
    task_list_response,
    explicit_objective,
    has_time_availability,
    make_quest_proposal,
    recent_explicit_objective,
    recent_time_availability,
    QUEST_REQUEST,
)
from app.services.worlds import generate_world
from app.services.contextual_intelligence import get_suggestion_status
from app.services.suggestion_orchestration import decide_suggestion, get_proposal_for_suggestion
from app.services.intelligence import (
    confirm_task_completion,
    extract_task_due_at,
    extract_task_objective,
    intent_dict,
    match_task,
    memory_context,
    observe_user_facts,
    observe_user_outcome,
    recognize_intent,
    retrieve_relevant_memories,
    task_quality_findings,
)
from app.services.calendar import format_calendar_response


router = APIRouter(prefix="/api/conversations", tags=["Conversations"])
logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_MIN_TTS_SEGMENT_CHARS = 24
_TTS_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="doit-tts")


def _intel_response(kind: str, language: str, **values: str) -> str:
    templates = {
        "task_duplicate": {
            "English": "You already have a similar task: ‘{existing}’. Should I keep that one or prepare a separate task? I haven’t changed anything.",
            "Hinglish": "Aapke paas milta-julta task pehle se hai: ‘{existing}’. Kya isi ko rakhein ya alag task plan karun? Maine abhi kuch change nahi kiya.",
            "Hindi": "आपके पास मिलता-जुलता काम पहले से है: ‘{existing}’। क्या इसे ही रखें या अलग काम की योजना बनाऊँ? मैंने अभी कुछ नहीं बदला।",
        },
        "task_proposal": {
            "English": "I prepared an editable task plan for ‘{objective}’. Review and approve it before I add it.",
            "Hinglish": "‘{objective}’ ke liye editable task plan taiyaar hai. Add karne se pehle aap ise review aur approve kar sakte hain.",
            "Hindi": "‘{objective}’ के लिए संपादन योग्य कार्य-योजना तैयार है। इसे जोड़ने से पहले आप इसकी समीक्षा और मंज़ूरी दे सकते हैं।",
        },
        "task_complete": {
            "English": "I’ve marked ‘{objective}’ complete based on your confirmation. This is user-confirmed, not independently verified.",
            "Hinglish": "Aapki confirmation ke basis par ‘{objective}’ complete mark kar diya. Yeh user-confirmed hai, independently verify nahi hua.",
            "Hindi": "आपकी पुष्टि के आधार पर ‘{objective}’ को पूरा चिह्नित किया है। यह आपकी पुष्टि है, स्वतंत्र रूप से सत्यापित नहीं हुआ।",
        },
        "task_not_found": {
            "English": "I couldn’t identify one clear task to complete. Tell me the task name and I’ll check again.",
            "Hinglish": "Kaunsa task complete karna hai, yeh clear nahi hua. Task ka naam batayein, main phir check karunga.",
            "Hindi": "कौन-सा काम पूरा करना है, यह स्पष्ट नहीं हुआ। काम का नाम बताएँ, मैं फिर से देखूँगा।",
        },
        "task_ask": {
            "English": "What would you like the task to be about?",
            "Hinglish": "Task kis baare mein hona chahiye?",
            "Hindi": "काम किस बारे में होना चाहिए?",
        },
        "web_unavailable": {
            "English": "I don’t have a live web-search service connected, so I can’t verify current sources yet. I won’t use training knowledge as a substitute.",
            "Hinglish": "Mere paas abhi live web search connected nahi hai, isliye main current sources verify nahi kar sakta. Main purani jaankari ko latest nahi bataunga.",
            "Hindi": "मेरे पास अभी live web search उपलब्ध नहीं है, इसलिए मैं ताज़ा स्रोतों की पुष्टि नहीं कर सकता। मैं पुरानी जानकारी को ताज़ा बताकर पेश नहीं करूँगा।",
        },
        "calendar_unavailable": {
            "English": "I don’t have a calendar integration connected yet, so I can’t verify your meetings.",
            "Hinglish": "Abhi calendar integration connected nahi hai, isliye main aapki meetings verify nahi kar sakta.",
            "Hindi": "अभी calendar integration जुड़ा नहीं है, इसलिए मैं आपकी meetings की पुष्टि नहीं कर सकता।",
        },
        "calendar_empty": {
            "English": "I checked your connected calendar. There are no upcoming events in the next seven days.",
            "Hinglish": "Connected calendar check kiya. Agle saat din mein koi upcoming event nahi hai.",
            "Hindi": "आपका जुड़ा हुआ कैलेंडर देखा। अगले सात दिनों में कोई आने वाला कार्यक्रम नहीं है।",
        },
        "calendar_events": {
            "English": "Here are the upcoming events I found:",
            "Hinglish": "Yeh aapke upcoming events hain:",
            "Hindi": "आपके आने वाले कार्यक्रम:",
        },
    }
    localized = templates.get(kind, {}).get(language, templates.get(kind, {}).get("English", "I couldn’t complete that request."))
    return localized.format(**values)


def _calendar_response(language: str) -> tuple[str, list[dict]]:
    """Read upcoming events only from an account that already granted Calendar scope."""
    return format_calendar_response(
        language,
        list_google_accounts(LOCAL_DEMO_USER_ID),
        list_upcoming_calendar_events,
    )


class MessageRequest(BaseModel):
    content: str = Field(
        min_length=1,
        max_length=4000,
        description="User's conversational message",
    )
    language_code: str | None = Field(default=None, min_length=2, max_length=20)
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


def _message_for_request(history: list[dict], role: str, request_id: str | None) -> dict | None:
    if not request_id:
        return None
    return next((
        item for item in reversed(history)
        if item.get("role") == role
        and (item.get("metadata") or {}).get("request_id") == request_id
    ), None)


class QuestApprovalRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    objective: str = Field(min_length=4, max_length=2000)
    steps: list[str] = Field(min_length=1, max_length=12)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    due_at: datetime | None = None
    # Retained for old clients and SQLite compatibility; XP is no longer used.
    suggested_xp: int = Field(default=0, ge=0, le=1000)


@router.post("/")
async def start_conversation():
    initialize_database()
    conversation = create_conversation(LOCAL_DEMO_USER_ID)
    return {
        "success": True,
        "message": "Conversation created successfully",
        "conversation": conversation,
    }


@router.post("/{conversation_id}/messages")
async def send_message(conversation_id: str, request: MessageRequest):
    request_started = time.perf_counter()
    db_started = time.perf_counter()
    initialize_database()
    conversation = get_conversation(conversation_id, LOCAL_DEMO_USER_ID)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    user_message = request.content.strip()
    prior_history = list_conversation_messages(
        conversation_id,
        LOCAL_DEMO_USER_ID,
        limit=50,
    ) or []
    previous_user = next(
        (message for message in reversed(prior_history) if message.get("role") == "user"),
        None,
    )
    previous_metadata = (previous_user or {}).get("metadata") or {}
    previous_language = previous_metadata.get("response_language") or language_name_for_code(
        previous_metadata.get("language_code")
    )
    response_language = select_response_language(
        user_message, request.language_code, previous_language
    )
    cached_assistant = _message_for_request(prior_history, "assistant", request.request_id)
    if cached_assistant:
        return {
            "success": True,
            "user_message": _message_for_request(prior_history, "user", request.request_id),
            "assistant_message": cached_assistant,
            "speech": {"audio_base64": None, "language_code": None, "error": "Audio is not replayed for a retried request."},
        }
    last_assistant = next(
        (
            message for message in reversed(prior_history)
            if message.get("role") == "assistant"
        ),
        None,
    )
    previous_metadata = (last_assistant or {}).get("metadata") or {}
    previous_capability = previous_metadata.get("capability") or {}
    structured_intent = recognize_intent(user_message, previous_capability=previous_capability)
    prior_contextual = previous_metadata.get("contextual_suggestion") or {}
    if prior_contextual.get("id"):
        persisted_status = get_suggestion_status(prior_contextual["id"], LOCAL_DEMO_USER_ID)
        if persisted_status:
            prior_contextual = {**prior_contextual, "status": persisted_status}
    pending_intake = previous_metadata.get("quest_intake")
    answering_task_follow_up = bool(
        previous_metadata.get("context_type") == "task_list"
        and previous_metadata.get("awaiting_follow_up")
    )
    task_request = is_task_list_request(user_message) or structured_intent.intent in {"task.retrieve", "task.prioritize"}
    llm_ms = 0.0
    tts_ms = 0.0

    try:
        active_tasks = None
        all_tasks = list_tasks(limit=100) if task_request or answering_task_follow_up or structured_intent.intent in {"task.create.propose", "task.complete.confirm"} else []
        if task_request or answering_task_follow_up:
            active_tasks = [
                task for task in all_tasks
                if task.get("status") in {"pending", "in_progress"}
            ]

        saved_message = _message_for_request(prior_history, "user", request.request_id) or add_conversation_message(
            conversation_id=conversation_id,
            user_id=LOCAL_DEMO_USER_ID,
            role="user",
            content=user_message,
            metadata={
                "language_code": request.language_code or language_code_for_name(response_language),
                "response_language": response_language,
                **({"request_id": request.request_id} if request.request_id else {}),
            },
        )
        if saved_message is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        # Reuse prior_history instead of executing a redundant second SELECT.
        history = (
            list(prior_history)
            if any(item.get("id") == saved_message.get("id") for item in prior_history)
            else [*prior_history, saved_message]
        )[-50:]
        observe_user_outcome(LOCAL_DEMO_USER_ID, user_message, saved_message.get("id"))
        observe_user_facts(LOCAL_DEMO_USER_ID, user_message, saved_message.get("id"))
        relevant_memories = retrieve_relevant_memories(LOCAL_DEMO_USER_ID, "" if task_request else user_message)
        verified_context = memory_context(relevant_memories)
        db_ms = round((time.perf_counter() - db_started) * 1000, 1)

        quest_proposal = None
        contextual_action_proposal = None
        calendar_events = []
        objective = None
        completed_by_user = False
        if prior_contextual.get("id") and prior_contextual.get("status") == "proposed" and re.search(
            r"\b(not now|no thanks|dismiss|skip|later|leave it|don.t|decline)\b|(?:अभी नहीं|नहीं चाहिए|बाद में|छोड़ दो|rehne do|abhi nahi|baad mein)",
            user_message, re.IGNORECASE,
        ):
            resolved = decide_suggestion(prior_contextual["id"], LOCAL_DEMO_USER_ID, "dismissed")
            response_text = (
                "ठीक है, मैंने इस सुझाव को अभी के लिए खारिज कर दिया है।" if response_language == "Hindi" else
                "Theek hai, maine is suggestion ko abhi ke liye dismiss kar diya." if response_language == "Hinglish" else
                "Okay, I’ve dismissed this suggestion for now. I won’t create a task or reminder from it."
            )
            result = {"response": response_text, "model": "contextual-suggestion-decision"}
            awaiting_follow_up = False
            if resolved:
                prior_contextual = {**prior_contextual, "status": "dismissed"}
        elif prior_contextual.get("id") and prior_contextual.get("status") == "proposed" and re.search(
            r"\b(approve|yes|sounds good|do that|go ahead|help me do it)\b|(?:हाँ|हां|ठीक है|कर दो|haan|theek hai|kar do)",
            user_message, re.IGNORECASE,
        ):
            resolved = decide_suggestion(prior_contextual["id"], LOCAL_DEMO_USER_ID, "approved")
            contextual_action_proposal = (resolved or {}).get("action_proposal")
            if contextual_action_proposal and contextual_action_proposal["status"] == "unsupported":
                response_text = contextual_action_proposal["proposal"].get("unsupported_reason") or "DoIt Buddy does not have a capability for that action. Nothing was executed."
            elif contextual_action_proposal and contextual_action_proposal["status"] == "needs_clarification":
                response_text = "I can prepare a " + contextual_action_proposal["domain"].replace("_", " ") + " proposal. " + " ".join(contextual_action_proposal["proposal"].get("required_clarification", []))
            elif contextual_action_proposal and contextual_action_proposal["status"] == "proposed":
                response_text = "I’ve prepared a task action proposal for your review. Approving the suggestion did not create the task."
            else:
                response_text = "The suggestion is approved for discussion. No domain record or external action was changed."
            result = {"response": response_text, "model": "contextual-suggestion-decision"}
            awaiting_follow_up = False
            if resolved:
                prior_contextual = {**prior_contextual, "status": "approved"}
        elif pending_intake:
            available_time = user_message
            quest_proposal = make_quest_proposal(
                pending_intake["objective"], available_time
            )
            response_text = (
                "Thanks, that helps. I’ve drafted a quest around the goal you "
                "shared. Please review or edit it before I add anything."
            )
            result = {"response": response_text, "model": "quest-proposal"}
            awaiting_follow_up = False
        elif structured_intent.intent == "research.current":
            result = await run_in_threadpool(
                generate_conversation_response,
                history,
                task_context=active_tasks if answering_task_follow_up else None,
                response_language=response_language,
            )
            response_text = result["response"]
            llm_ms = round((time.perf_counter() - request_started) * 1000, 1)
            awaiting_follow_up = False
        elif structured_intent.intent == "calendar.retrieve":
            response_text, calendar_events = await run_in_threadpool(_calendar_response, response_language)
            result = {"response": response_text, "model": "calendar-read" if calendar_events else "capability-unavailable"}
            awaiting_follow_up = False
        elif structured_intent.intent == "task.complete.confirm":
            task = confirm_task_completion(LOCAL_DEMO_USER_ID, all_tasks, user_message)
            if task:
                response_text = _intel_response("task_complete", response_language, objective=str(task.get("description", "that task")))
                completed_by_user = True
            else:
                response_text = _intel_response("task_not_found", response_language)
                awaiting_follow_up = True
            result = {"response": response_text, "model": "task-user-confirmation"}
        elif previous_metadata.get("duplicate_task_candidate") and re.search(r"\b(?:another|separate|new one|create it anyway)\b|(?:الگ|نیا کام)", user_message, re.I):
            objective = previous_metadata["duplicate_task_candidate"]
            quest_proposal = make_quest_proposal(objective)
            quest_proposal["due_at"] = previous_metadata.get("duplicate_task_due_at")
            result = {"response": _intel_response("task_proposal", response_language, objective=objective), "model": "task-proposal"}
            awaiting_follow_up = False
        elif structured_intent.intent == "task.create.propose":
            objective = extract_task_objective(user_message)
            duplicate = match_task([task for task in all_tasks if task.get("status") in {"pending", "in_progress"}], objective)
            if duplicate:
                response_text = _intel_response("task_duplicate", response_language, existing=str(duplicate.get("description", "")))
                awaiting_follow_up = True
                result = {"response": response_text, "model": "task-duplicate-check"}
            elif len(objective) < 4:
                response_text = _intel_response("task_ask", response_language)
                awaiting_follow_up = True
                result = {"response": response_text, "model": "task-clarification"}
            else:
                quest_proposal = make_quest_proposal(objective)
                quest_proposal["due_at"] = extract_task_due_at(user_message)
                result = {"response": _intel_response("task_proposal", response_language, objective=objective), "model": "task-proposal"}
                awaiting_follow_up = False
        elif task_request:
            response_text, awaiting_follow_up = task_list_response(
                user_message,
                active_tasks or [],
                conversation_history=prior_history,
                response_language=response_language,
                memories=relevant_memories,
            )
            result = {"response": response_text, "model": "task-list-context"}
        else:
            objective = explicit_objective(user_message)
            if not objective and QUEST_REQUEST.search(user_message):
                objective = recent_explicit_objective(prior_history)
            if objective:
                available_time = (
                    user_message if has_time_availability(user_message)
                    else recent_time_availability(prior_history)
                )
                if available_time:
                    quest_proposal = make_quest_proposal(objective, available_time)
                    response_text = (
                        "I’ve drafted a quest from the goal you shared. "
                        "Please review or edit it before I add anything."
                    )
                    result = {"response": response_text, "model": "quest-proposal"}
                    awaiting_follow_up = False
                else:
                    response_text = (
                        "I can shape that into a quest. How much time can you "
                        "usually dedicate to it?"
                    )
                    result = {"response": response_text, "model": "quest-intake"}
                    awaiting_follow_up = True
            else:
                llm_started = time.perf_counter()
                result = await run_in_threadpool(
                    generate_conversation_response,
                    history,
                    task_context=active_tasks if answering_task_follow_up else None,
                    response_language=response_language,
                    **({"additional_context": verified_context} if verified_context else {}),
                )
                llm_ms = round((time.perf_counter() - llm_started) * 1000, 1)
                awaiting_follow_up = False

        language_code = response_tts_language(
            result["response"], request.language_code, response_language
        )
        orb_expression = infer_orb_expression(
            user_message,
            awaiting_follow_up=awaiting_follow_up,
        )
        assistant_message = add_conversation_message(
            conversation_id=conversation_id,
            user_id=LOCAL_DEMO_USER_ID,
            role="assistant",
            content=result["response"],
            metadata={
                "model": result["model"],
                "context_type": (
                    "task_list" if task_request or answering_task_follow_up else None
                ),
                "awaiting_follow_up": awaiting_follow_up,
                "language_code": language_code,
                "response_language": response_language,
                "orb_expression": orb_expression,
                "quest_intake": {"objective": objective} if result["model"] == "quest-intake" else None,
                "quest_proposal": quest_proposal,
                "contextual_suggestion": prior_contextual or None,
                "contextual_action_proposal": contextual_action_proposal,
                "intent": intent_dict(structured_intent),
                "completed_by_user": completed_by_user,
                "calendar_events": calendar_events,
                "duplicate_task_candidate": objective if result["model"] == "task-duplicate-check" else None,
                "duplicate_task_due_at": extract_task_due_at(user_message) if result["model"] == "task-duplicate-check" else None,
                **({"request_id": request.request_id} if request.request_id else {}),
            },
        )

        speech = {
            "audio_base64": None,
            "content_type": "audio/wav",
            "language_code": language_code,
            "error": None,
        }
        audio_size = 0
        tts_started = time.perf_counter()
        try:
            if language_code is None:
                raise ValueError("Sarvam Bulbul v4 does not support this response language.")
            audio_bytes = await run_in_threadpool(
                synthesize_speech,
                text=result["response"],
                language_code=language_code,
            )
            audio_size = len(audio_bytes)
            speech["audio_base64"] = base64.b64encode(audio_bytes).decode("ascii")
        except Exception as speech_error:
            logger.warning(
                "Sarvam response speech generation failed: exception_type=%s",
                type(speech_error).__name__,
            )
            speech["error"] = "Spoken audio is temporarily unavailable."
        tts_ms = round((time.perf_counter() - tts_started) * 1000, 1)

        total_ms = round((time.perf_counter() - request_started) * 1000, 1)
        logger.info(
            "voice.endpoint=conversation_message db_ms=%.1f llm_ms=%.1f tts_ms=%.1f total_ms=%.1f model=%s response_chars=%d audio_bytes=%d language_code=%s",
            db_ms,
            llm_ms,
            tts_ms,
            total_ms,
            result["model"],
            len(result["response"]),
            audio_size,
            language_code,
        )

        return {
            "success": True,
            "user_message": saved_message,
            "assistant_message": assistant_message,
            "speech": speech,
        }

    except HTTPException:
        raise
    except Exception as exc:
        log_sarvam_failure("conversation_message", exc)
        raise HTTPException(
            status_code=502,
            detail="DoIt Buddy could not generate a response. Please try again.",
        ) from exc


def _sse_event(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _pop_tts_segments(buffer: str, *, flush: bool = False) -> tuple[list[str], str]:
    """Extract ready-to-speak sentence segments from a streaming buffer."""
    parts = _SENTENCE_SPLIT_RE.split(buffer)
    if flush:
        segments = [part.strip() for part in parts if part.strip()]
        return segments, ""
    if len(parts) <= 1:
        return [], buffer

    complete = parts[:-1]
    remainder = parts[-1]
    segments: list[str] = []
    pending = ""
    for part in complete:
        cleaned = part.strip()
        if not cleaned:
            continue
        candidate = f"{pending} {cleaned}".strip() if pending else cleaned
        if len(candidate) >= _MIN_TTS_SEGMENT_CHARS:
            segments.append(candidate)
            pending = ""
        else:
            pending = candidate
    if pending:
        remainder = f"{pending} {remainder}" if remainder else pending
    return segments, remainder


def _synthesize_segment_safe(
    text: str,
    language_code: str,
    cancel_event: threading.Event | None = None,
) -> tuple[str | None, int, str | None, float]:
    if cancel_event is not None and cancel_event.is_set():
        logger.info("voice.stage=sarvam_tts_skipped reason=cancelled")
        return None, 0, None, 0.0
    started = time.perf_counter()
    try:
        if cancel_event is not None:
            audio_bytes = synthesize_speech(
                text=text,
                language_code=language_code,
                cancel_event=cancel_event,
            )
        else:
            audio_bytes = synthesize_speech(text=text, language_code=language_code)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return base64.b64encode(audio_bytes).decode("ascii"), len(audio_bytes), None, elapsed_ms
    except Exception as speech_error:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        if cancel_event is not None and cancel_event.is_set():
            logger.info("voice.stage=sarvam_tts_cancelled duration_ms=%.1f", elapsed_ms)
            return None, 0, None, elapsed_ms
        log_sarvam_failure("sarvam_tts_segment", speech_error)
        return None, 0, "Spoken audio is temporarily unavailable.", elapsed_ms


@router.post("/{conversation_id}/messages/stream")
async def stream_message(conversation_id: str, request: MessageRequest, raw_request: Request):
    """Stream Sarvam 105B text deltas and overlapped Sarvam Bulbul TTS segments as SSE."""
    request_started = time.perf_counter()
    db_started = time.perf_counter()
    initialize_database()
    conversation = get_conversation(conversation_id, LOCAL_DEMO_USER_ID)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    user_message = request.content.strip()
    prior_history = list_conversation_messages(conversation_id, LOCAL_DEMO_USER_ID, limit=50) or []
    previous_user = next(
        (message for message in reversed(prior_history) if message.get("role") == "user"),
        None,
    )
    previous_metadata = (previous_user or {}).get("metadata") or {}
    previous_language = previous_metadata.get("response_language") or language_name_for_code(
        previous_metadata.get("language_code")
    )
    response_language = select_response_language(
        user_message, request.language_code, previous_language
    )
    cached_assistant = _message_for_request(prior_history, "assistant", request.request_id)
    last_assistant = next(
        (message for message in reversed(prior_history) if message.get("role") == "assistant"),
        None,
    )
    previous_metadata = (last_assistant or {}).get("metadata") or {}
    previous_capability = previous_metadata.get("capability") or {}
    structured_intent = recognize_intent(user_message, previous_capability=previous_capability)
    prior_contextual = previous_metadata.get("contextual_suggestion") or {}
    if prior_contextual.get("id"):
        persisted_status = get_suggestion_status(prior_contextual["id"], LOCAL_DEMO_USER_ID)
        if persisted_status:
            prior_contextual = {**prior_contextual, "status": persisted_status}
    pending_intake = previous_metadata.get("quest_intake")
    answering_task_follow_up = bool(
        previous_metadata.get("context_type") == "task_list"
        and previous_metadata.get("awaiting_follow_up")
    )
    task_request = is_task_list_request(user_message) or structured_intent.intent in {"task.retrieve", "task.prioritize"}

    all_tasks = list_tasks(limit=100) if task_request or answering_task_follow_up or structured_intent.intent in {"task.create.propose", "task.complete.confirm"} else []
    active_tasks = None
    if task_request or answering_task_follow_up:
        active_tasks = [
            task for task in all_tasks
            if task.get("status") in {"pending", "in_progress"}
        ]

    saved_message = _message_for_request(prior_history, "user", request.request_id) or add_conversation_message(
        conversation_id=conversation_id,
        user_id=LOCAL_DEMO_USER_ID,
        role="user",
        content=user_message,
        metadata={
            "language_code": request.language_code or language_code_for_name(response_language),
            "response_language": response_language,
            **({"request_id": request.request_id} if request.request_id else {}),
        },
    )
    if saved_message is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    history = (
        list(prior_history)
        if any(item.get("id") == saved_message.get("id") for item in prior_history)
        else [*prior_history, saved_message]
    )[-50:]
    observe_user_outcome(LOCAL_DEMO_USER_ID, user_message, saved_message.get("id"))
    observe_user_facts(LOCAL_DEMO_USER_ID, user_message, saved_message.get("id"))
    relevant_memories = retrieve_relevant_memories(LOCAL_DEMO_USER_ID, "" if task_request else user_message)
    verified_context = memory_context(relevant_memories)
    db_ms = round((time.perf_counter() - db_started) * 1000, 1)

    async def event_generator():
        yield _sse_event("meta", {"user_message": saved_message, "db_ms": db_ms})
        if cached_assistant:
            yield _sse_event("done", {
                "success": True,
                "user_message": saved_message,
                "assistant_message": cached_assistant,
                "speech": {
                    "content_type": "audio/wav",
                    "language_code": (cached_assistant.get("metadata") or {}).get("language_code"),
                    "segments": 0,
                    "error": "Audio is not replayed for a retried request.",
                },
                "timings": {},
            })
            return

        loop = asyncio.get_running_loop()
        cancel_event = threading.Event()
        quest_proposal = None
        contextual_action_proposal = None
        calendar_events = []
        objective = None
        completed_by_user = False
        awaiting_follow_up = False
        model_name = "unknown"
        response_parts: list[str] = []
        tts_buffer = ""
        tts_futures: list[tuple[int, str, Future]] = []
        next_audio_emit_index = 0
        next_audio_submit_index = 0
        llm_first_token_ms: float | None = None
        llm_ms = 0.0
        first_audio_ms: float | None = None
        total_audio_bytes = 0
        speech_error_message: str | None = None

        def submit_segment(segment_text: str, lang_hint: str | None) -> None:
            nonlocal next_audio_submit_index
            if cancel_event.is_set() or not segment_text.strip():
                return
            if lang_hint is None:
                return
            seg_index = next_audio_submit_index
            next_audio_submit_index += 1
            future = _TTS_EXECUTOR.submit(
                _synthesize_segment_safe,
                segment_text,
                lang_hint,
                cancel_event,
            )
            tts_futures.append((seg_index, lang_hint, future))

        try:
            deterministic_text: str | None = None
            nonlocal prior_contextual

            if prior_contextual.get("id") and prior_contextual.get("status") == "proposed" and re.search(
                r"\b(not now|no thanks|dismiss|skip|later|leave it|don.t|decline)\b|(?:अभी नहीं|नहीं चाहिए|बाद में|छोड़ दो|rehne do|abhi nahi|baad mein)",
                user_message, re.IGNORECASE,
            ):
                resolved = decide_suggestion(prior_contextual["id"], LOCAL_DEMO_USER_ID, "dismissed")
                deterministic_text = (
                    "ठीक है, मैंने इस सुझाव को अभी के लिए खारिज कर दिया है।" if response_language == "Hindi" else
                    "Theek hai, maine is suggestion ko abhi ke liye dismiss kar diya." if response_language == "Hinglish" else
                    "Okay, I’ve dismissed this suggestion for now. I won’t create a task or reminder from it."
                )
                model_name = "contextual-suggestion-decision"
                if resolved:
                    prior_contextual = {**prior_contextual, "status": "dismissed"}
            elif prior_contextual.get("id") and prior_contextual.get("status") == "proposed" and re.search(
                r"\b(approve|yes|sounds good|do that|go ahead|help me do it)\b|(?:हाँ|हां|ठीक है|कर दो|haan|theek hai|kar do)",
                user_message, re.IGNORECASE,
            ):
                resolved = decide_suggestion(prior_contextual["id"], LOCAL_DEMO_USER_ID, "approved")
                contextual_action_proposal = (resolved or {}).get("action_proposal")
                if contextual_action_proposal and contextual_action_proposal["status"] == "unsupported":
                    deterministic_text = contextual_action_proposal["proposal"].get("unsupported_reason") or "DoIt Buddy does not have a capability for that action. Nothing was executed."
                elif contextual_action_proposal and contextual_action_proposal["status"] == "needs_clarification":
                    deterministic_text = "I can prepare a " + contextual_action_proposal["domain"].replace("_", " ") + " proposal. " + " ".join(contextual_action_proposal["proposal"].get("required_clarification", []))
                elif contextual_action_proposal and contextual_action_proposal["status"] == "proposed":
                    deterministic_text = "I’ve prepared a task action proposal for your review. Approving the suggestion did not create the task."
                else:
                    deterministic_text = "The suggestion is approved for discussion. No domain record or external action was changed."
                model_name = "contextual-suggestion-decision"
                if resolved:
                    prior_contextual = {**prior_contextual, "status": "approved"}
            elif pending_intake:
                quest_proposal = make_quest_proposal(pending_intake["objective"], user_message)
                deterministic_text = (
                    "Thanks, that helps. I’ve drafted a quest around the goal you "
                    "shared. Please review or edit it before I add anything."
                )
                model_name = "quest-proposal"
            elif structured_intent.intent == "research.current":
                async for delta, model in _stream_conversation(
                    history,
                    task_context=active_tasks if answering_task_follow_up else None,
                    response_language=response_language,
                    cancel_event=cancel_event,
                ):
                    yield _sse("delta", {"text": delta})
                    model_name = model or model_name
            elif structured_intent.intent == "calendar.retrieve":
                deterministic_text, calendar_events = await run_in_threadpool(_calendar_response, response_language)
                model_name = "calendar-read" if calendar_events else "capability-unavailable"
            elif structured_intent.intent == "task.complete.confirm":
                task = confirm_task_completion(LOCAL_DEMO_USER_ID, all_tasks, user_message)
                if task:
                    deterministic_text = _intel_response("task_complete", response_language, objective=str(task.get("description", "that task")))
                    completed_by_user = True
                else:
                    deterministic_text = _intel_response("task_not_found", response_language)
                    awaiting_follow_up = True
                model_name = "task-user-confirmation"
            elif previous_metadata.get("duplicate_task_candidate") and re.search(r"\b(?:another|separate|new one|create it anyway)\b|(?:الگ|نیا کام)", user_message, re.I):
                objective = previous_metadata["duplicate_task_candidate"]
                quest_proposal = make_quest_proposal(objective)
                quest_proposal["due_at"] = previous_metadata.get("duplicate_task_due_at")
                deterministic_text = _intel_response("task_proposal", response_language, objective=objective)
                model_name = "task-proposal"
            elif structured_intent.intent == "task.create.propose":
                objective = extract_task_objective(user_message)
                duplicate = match_task([task for task in all_tasks if task.get("status") in {"pending", "in_progress"}], objective)
                if duplicate:
                    deterministic_text = _intel_response("task_duplicate", response_language, existing=str(duplicate.get("description", "")))
                    awaiting_follow_up = True
                    model_name = "task-duplicate-check"
                elif len(objective) < 4:
                    deterministic_text = _intel_response("task_ask", response_language)
                    awaiting_follow_up = True
                    model_name = "task-clarification"
                else:
                    quest_proposal = make_quest_proposal(objective)
                    quest_proposal["due_at"] = extract_task_due_at(user_message)
                    deterministic_text = _intel_response("task_proposal", response_language, objective=objective)
                    model_name = "task-proposal"
            elif task_request:
                deterministic_text, awaiting_follow_up = task_list_response(
                    user_message,
                    active_tasks or [],
                    conversation_history=prior_history,
                    response_language=response_language,
                    memories=relevant_memories,
                )
                model_name = "task-list-context"
            else:
                objective = explicit_objective(user_message)
                if not objective and QUEST_REQUEST.search(user_message):
                    objective = recent_explicit_objective(prior_history)
                if objective:
                    available_time = (
                        user_message if has_time_availability(user_message)
                        else recent_time_availability(prior_history)
                    )
                    if available_time:
                        quest_proposal = make_quest_proposal(objective, available_time)
                        deterministic_text = (
                            "I’ve drafted a quest from the goal you shared. "
                            "Please review or edit it before I add anything."
                        )
                        model_name = "quest-proposal"
                    else:
                        deterministic_text = (
                            "I can shape that into a quest. How much time can you "
                            "usually dedicate to it?"
                        )
                        model_name = "quest-intake"
                        awaiting_follow_up = True

            if deterministic_text is not None:
                response_parts.append(deterministic_text)
                yield _sse_event("delta", {"text": deterministic_text})
                lang_code = response_tts_language(
                    deterministic_text, request.language_code, response_language
                )
                if lang_code is None:
                    speech_error_message = "Spoken audio is unavailable for this language."
                else:
                    submit_segment(deterministic_text, lang_code)
            else:
                # Bound pending deltas so a fast provider cannot grow memory while
                # the client is slow to receive SSE frames.
                queue: asyncio.Queue[tuple[str, str | None, str | None]] = asyncio.Queue(maxsize=8)
                llm_started = time.perf_counter()

                def enqueue_from_provider(item: tuple[str, str | None, str | None]) -> bool:
                    if cancel_event.is_set():
                        return False
                    try:
                        put_future = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
                    except RuntimeError:
                        return False
                    try:
                        while not cancel_event.is_set():
                            try:
                                put_future.result(timeout=0.25)
                                return True
                            except asyncio.TimeoutError:
                                continue
                            except Exception:
                                return False
                        return False
                    finally:
                        if not put_future.done():
                            put_future.cancel()

                def producer() -> None:
                    try:
                        stream_options = {}
                        if verified_context:
                            stream_options["additional_context"] = verified_context
                        for delta_text, chunk_model in stream_conversation_response(
                            history,
                            task_context=active_tasks if answering_task_follow_up else None,
                            response_language=response_language,
                            cancel_event=cancel_event,
                            **stream_options,
                        ):
                            if not enqueue_from_provider(("delta", delta_text, chunk_model)):
                                break
                        enqueue_from_provider(("end", None, None))
                    except Exception as exc:
                        log_sarvam_failure("conversation_stream_producer", exc)
                        enqueue_from_provider(("error", type(exc).__name__, None))

                producer_thread = threading.Thread(target=producer, daemon=True, name="doit-llm-stream")
                producer_thread.start()

                while True:
                    if await raw_request.is_disconnected():
                        cancel_event.set()
                        return
                    try:
                        kind, value, chunk_model = await asyncio.wait_for(
                            queue.get(),
                            timeout=(
                                SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS
                                if llm_first_token_ms is None
                                else SSE_LLM_CHUNK_TIMEOUT_SECONDS
                            ),
                        )
                    except asyncio.TimeoutError:
                        cancel_event.set()
                        logger.warning(
                            "voice.endpoint=conversation_message_stream timeout=%s timeout_s=%.1f",
                            "llm_first_token" if llm_first_token_ms is None else "llm_inter_token",
                            SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS
                            if llm_first_token_ms is None
                            else SSE_LLM_CHUNK_TIMEOUT_SECONDS,
                        )
                        raise TimeoutError("LLM response timed out.")
                    if kind == "error":
                        raise RuntimeError(f"LLM stream failed: {value}")
                    if kind == "end":
                        break
                    assert value is not None
                    if chunk_model:
                        model_name = chunk_model
                    if llm_first_token_ms is None:
                        llm_first_token_ms = round((time.perf_counter() - llm_started) * 1000, 1)
                    response_parts.append(value)
                    tts_buffer += value
                    yield _sse_event("delta", {"text": value})

                    ready_segments, tts_buffer = _pop_tts_segments(tts_buffer, flush=False)
                    for segment in ready_segments:
                        segment_language = response_tts_language(
                            segment, request.language_code, response_language
                        )
                        if segment_language is None:
                            speech_error_message = "Spoken audio is unavailable for this language."
                        else:
                            submit_segment(segment, segment_language)

                    # Emit any already-completed audio segment immediately while LLM keeps streaming.
                    while next_audio_emit_index < len(tts_futures):
                        seg_index, seg_lang, fut = tts_futures[next_audio_emit_index]
                        if not fut.done():
                            break
                        audio_b64, audio_bytes, seg_err, _ = fut.result()
                        next_audio_emit_index += 1
                        if audio_b64:
                            total_audio_bytes += audio_bytes
                            if first_audio_ms is None:
                                first_audio_ms = round((time.perf_counter() - request_started) * 1000, 1)
                            yield _sse_event("audio", {"index": seg_index, "audio_base64": audio_b64, "language_code": seg_lang})
                        elif seg_err:
                            speech_error_message = seg_err

                llm_ms = round((time.perf_counter() - llm_started) * 1000, 1)
                remaining_segments, _ = _pop_tts_segments(tts_buffer, flush=True)
                for segment in remaining_segments:
                    segment_language = response_tts_language(
                        segment, request.language_code, response_language
                    )
                    if segment_language is None:
                        speech_error_message = "Spoken audio is unavailable for this language."
                    else:
                        submit_segment(segment, segment_language)

            full_text = "".join(response_parts).strip()
            language_code = response_tts_language(
                full_text, request.language_code, response_language
            )
            orb_expression = infer_orb_expression(user_message, awaiting_follow_up=awaiting_follow_up)

            assistant_message = add_conversation_message(
                conversation_id=conversation_id,
                user_id=LOCAL_DEMO_USER_ID,
                role="assistant",
                content=full_text,
                metadata={
                    "model": model_name,
                    "context_type": (
                        "task_list" if task_request or answering_task_follow_up else None
                    ),
                    "awaiting_follow_up": awaiting_follow_up,
                    "language_code": language_code,
                    "response_language": response_language,
                    "orb_expression": orb_expression,
                    "quest_intake": {"objective": objective} if model_name == "quest-intake" else None,
                    "quest_proposal": quest_proposal,
                    "contextual_suggestion": prior_contextual or None,
                    "contextual_action_proposal": contextual_action_proposal,
                    "intent": intent_dict(structured_intent),
                    "completed_by_user": completed_by_user,
                    "calendar_events": calendar_events,
                    "duplicate_task_candidate": objective if model_name == "task-duplicate-check" else None,
                    "duplicate_task_due_at": extract_task_due_at(user_message) if model_name == "task-duplicate-check" else None,
                    **({"request_id": request.request_id} if request.request_id else {}),
                },
            )

            if language_code is None and speech_error_message is None:
                speech_error_message = "Spoken audio is unavailable for this language."

            # Drain remaining audio segments in order with bounded timeouts.
            while next_audio_emit_index < len(tts_futures):
                if await raw_request.is_disconnected():
                    cancel_event.set()
                    return
                seg_index, seg_lang, fut = tts_futures[next_audio_emit_index]
                try:
                    audio_b64, audio_bytes, seg_err, _ = await asyncio.wait_for(
                        asyncio.wrap_future(fut),
                        timeout=SSE_TTS_SEGMENT_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    cancel_event.set()
                    fut.cancel()
                    logger.warning(
                        "voice.endpoint=conversation_message_stream timeout=tts_segment index=%d timeout_s=%.1f",
                        seg_index,
                        SSE_TTS_SEGMENT_TIMEOUT_SECONDS,
                    )
                    speech_error_message = "Spoken audio is temporarily unavailable."
                    next_audio_emit_index += 1
                    break
                next_audio_emit_index += 1
                if audio_b64:
                    total_audio_bytes += audio_bytes
                    if first_audio_ms is None:
                        first_audio_ms = round((time.perf_counter() - request_started) * 1000, 1)
                    yield _sse_event("audio", {"index": seg_index, "audio_base64": audio_b64, "language_code": seg_lang})
                elif seg_err:
                    speech_error_message = seg_err

            total_ms = round((time.perf_counter() - request_started) * 1000, 1)
            timings = {
                "db_ms": db_ms,
                "llm_first_token_ms": llm_first_token_ms,
                "llm_ms": llm_ms,
                "first_audio_ms": first_audio_ms,
                "total_ms": total_ms,
            }
            logger.info(
                "voice.endpoint=conversation_message_stream db_ms=%.1f llm_first_token_ms=%s llm_ms=%.1f first_audio_ms=%s total_ms=%.1f model=%s response_chars=%d audio_bytes=%d audio_segments=%d language_code=%s",
                db_ms,
                llm_first_token_ms,
                llm_ms,
                first_audio_ms,
                total_ms,
                model_name,
                len(full_text),
                total_audio_bytes,
                next_audio_emit_index,
                language_code,
            )

            yield _sse_event(
                "done",
                {
                    "success": True,
                    "user_message": saved_message,
                    "assistant_message": assistant_message,
                    "speech": {
                        "content_type": "audio/wav",
                        "language_code": language_code,
                        "segments": next_audio_emit_index,
                        "error": speech_error_message,
                    },
                    "timings": timings,
                },
            )
        except Exception as exc:
            cancel_event.set()
            log_sarvam_failure("conversation_message_stream", exc)
            yield _sse_event(
                "error",
                {"detail": "DoIt Buddy could not generate a response. Please try again."},
            )
        finally:
            cancel_event.set()
            if "producer_thread" in locals() and producer_thread.is_alive():
                producer_thread.join(timeout=0.1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{conversation_id}/quests/{proposal_id}/approve")
async def approve_quest(
    conversation_id: str,
    proposal_id: str,
    request: QuestApprovalRequest,
    background_tasks: BackgroundTasks,
):
    initialize_database()
    conversation = get_conversation(conversation_id, LOCAL_DEMO_USER_ID)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = list_conversation_messages(conversation_id, LOCAL_DEMO_USER_ID)
    proposal = next(
        (message.get("metadata", {}).get("quest_proposal")
         for message in reversed(messages or [])
         if message.get("metadata", {}).get("quest_proposal", {}).get("id") == proposal_id),
        None,
    )
    if proposal is None:
        raise HTTPException(status_code=404, detail="Quest proposal not found")
    if proposal.get("status") == "dismissed":
        raise HTTPException(status_code=409, detail="A dismissed proposal cannot be approved")
    if not any(step.strip() for step in request.steps):
        raise HTTPException(status_code=422, detail="At least one non-empty quest step is required")
    try:
        quest = save_approved_quest(
            conversation_id=conversation_id,
            proposal_id=proposal_id,
            title=request.title.strip(),
            objective=request.objective.strip(),
            steps=[step.strip() for step in request.steps if step.strip()],
            priority=request.priority,
            due_at=request.due_at.isoformat() if request.due_at else None,
            suggested_xp=request.suggested_xp,
            user_id=LOCAL_DEMO_USER_ID,
        )
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="This quest was already approved") from exc
        raise
    world = ensure_world_for_quest(LOCAL_DEMO_USER_ID, quest["id"])
    if world["generation_status"] == "pending":
        background_tasks.add_task(generate_world, world["id"])
    return {"success": True, "quest": quest, "world": world}


@router.post("/{conversation_id}/quests/{proposal_id}/dismiss")
async def dismiss_quest(conversation_id: str, proposal_id: str):
    initialize_database()
    if get_conversation(conversation_id, LOCAL_DEMO_USER_ID) is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not dismiss_saved_quest_proposal(conversation_id, proposal_id):
        raise HTTPException(status_code=404, detail="Quest proposal not found or already resolved")
    return {"success": True, "status": "dismissed"}


@router.get("/{conversation_id}/messages")
async def get_messages(conversation_id: str):
    initialize_database()
    messages = list_conversation_messages(
        conversation_id,
        LOCAL_DEMO_USER_ID,
    )
    if messages is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    for message in messages:
        suggestion = (message.get("metadata") or {}).get("contextual_suggestion") or {}
        if suggestion.get("id"):
            persisted_status = get_suggestion_status(suggestion["id"], LOCAL_DEMO_USER_ID)
            if persisted_status:
                suggestion["status"] = persisted_status
            proposal = get_proposal_for_suggestion(suggestion["id"], LOCAL_DEMO_USER_ID)
            if proposal:
                message.setdefault("metadata", {})["contextual_action_proposal"] = proposal
    return {
        "success": True,
        "conversation_id": conversation_id,
        "messages": messages,
    }
