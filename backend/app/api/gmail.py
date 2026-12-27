import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.integrations.gmail import (
    list_gmail_messages,
    get_gmail_message,
)
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.database.google_accounts import list_google_accounts
from app.services.email_drafting import generate_email_reply
from app.services.contextual_intelligence import analyze_information
from app.database.store import initialize_database, get_conversation, add_conversation_message
from app.services.contextual_intelligence import record_context_event
from app.services.suggestion_orchestration import decide_suggestion
from app.integrations.sarvam import synthesize_speech
from app.services.conversation import response_tts_language

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gmail", tags=["Gmail"])


class EmailReplyRequest(BaseModel):
    email: str
    message_id: str = Field(min_length=1, max_length=500)
    instruction: str = Field(default="", max_length=2000)
    tone: str = Field(default="professional", min_length=1, max_length=50)


class SuggestionDecision(BaseModel):
    status: str = Field(pattern="^(approved|dismissed)$")


@router.post("/messages/{message_id}/analyze")
async def analyze_email(message_id: str, email: str | None = None, conversation_id: str | None = None):
    """Interpret one email in relevant user context and propose, never execute, a next step."""
    initialize_database()
    accounts = list_google_accounts(LOCAL_DEMO_USER_ID)
    if not accounts:
        raise HTTPException(status_code=404, detail="No Google account is connected.")
    email = email if email in [account["email"] for account in accounts] else accounts[0]["email"]
    try:
        message = get_gmail_message(email=email, message_id=message_id)
        analysis = analyze_information(source_type="email", information=message, user_id=LOCAL_DEMO_USER_ID)
        record_context_event(LOCAL_DEMO_USER_ID, "email_analyzed", {"source_id": message_id, "suggestion_generated": bool(analysis.get("id"))}, analysis.get("id"))
        result = {"success": True, "analysis": analysis}
        if conversation_id:
            if get_conversation(conversation_id, LOCAL_DEMO_USER_ID) is None:
                raise HTTPException(status_code=404, detail="Conversation not found.")
            related = analysis.get("related_context_records") or []
            context_lines = [f'{item.get("type", "context").title()}: {item.get("text", "")}' for item in related[:3]]
            if analysis.get("id"):
                companion_text = " ".join(part for part in [
                    f"I noticed: {analysis.get('significance') or analysis.get('about') or message.get('subject', 'an email update')}.",
                    f"It may matter because {analysis.get('relevance') or analysis.get('needs_attention') or 'it could affect your plans'}.",
                    ("It connects with " + "; ".join(context_lines) + ".") if context_lines else (f"The email says: {message.get('snippet') or message.get('subject', '')}."),
                    f"I suggest: {analysis.get('proposed_action') or analysis.get('suggestion')}.",
                    f"Would you like to discuss it or approve this suggestion? {analysis.get('approval_effect') or 'Approval records the suggestion; it does not perform an external action.'}",
                ] if part)
                analysis["companion_message"] = companion_text
            else:
                analysis["companion_message"] = f"I reviewed {message.get('subject', 'this email')}. {analysis.get('about') or 'I did not find a useful next step to suggest.'}"
            language = response_tts_language(analysis["companion_message"])
            assistant_message = add_conversation_message(
                conversation_id, LOCAL_DEMO_USER_ID, "assistant", analysis["companion_message"],
                metadata={"model": "contextual-intelligence", "context_type": "contextual_suggestion" if analysis.get("id") else "email_analysis", "contextual_suggestion": analysis if analysis.get("id") else None, "language_code": language},
            )
            record_context_event(LOCAL_DEMO_USER_ID, "suggestion_presented" if analysis.get("id") else "email_analysis_presented", {"conversation_id": conversation_id}, analysis.get("id"))
            speech = {"audio_base64": None, "content_type": "audio/wav", "language_code": language, "error": None}
            try:
                import base64
                speech["audio_base64"] = base64.b64encode(synthesize_speech(text=analysis["companion_message"], language_code=language)).decode("ascii")
            except Exception:
                speech["error"] = "Spoken audio is temporarily unavailable."
            result["assistant_message"] = assistant_message
            result["speech"] = speech
        return result
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.warning("Contextual email analysis failed exception_type=%s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Unable to analyze this email.")


@router.post("/suggestions/{suggestion_id}/decision")
async def decide_email_suggestion(suggestion_id: str, request: SuggestionDecision):
    """Compatibility route; orchestration and domain routing are source-neutral."""
    initialize_database()
    try:
        result = decide_suggestion(suggestion_id, LOCAL_DEMO_USER_ID, request.status)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    return {"success": True, **result, "action_executed": False}


@router.get("/messages")
async def get_messages(
    email: str | None = None,
    max_results: int = Query(default=10, ge=1, le=20),
    q: str = Query(default="", max_length=500),
):
    """Retrieve recent messages from a connected Gmail account."""

    accounts = list_google_accounts(LOCAL_DEMO_USER_ID)
    if not accounts:
        raise HTTPException(status_code=404, detail="No Google account is connected.")
    email = email if email in [account["email"] for account in accounts] else accounts[0]["email"]

    if email not in [account["email"] for account in accounts]:
        raise HTTPException(
            status_code=404,
            detail="This Google account is not connected.",
        )

    try:
        messages = list_gmail_messages(
            email=email,
            max_results=max_results,
            query=q,
        )

        return {
            "success": True,
            "email": email,
            "count": len(messages),
            "messages": messages,
        }

    except Exception as exc:
        logger.warning("Gmail message retrieval failed exception_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve Gmail messages.",
        )


@router.post("/draft-reply")
async def draft_email_reply(request: EmailReplyRequest):
    """Generate an editable email reply without saving or sending it."""

    accounts = list_google_accounts(LOCAL_DEMO_USER_ID)

    if request.email not in [account["email"] for account in accounts]:
        raise HTTPException(
            status_code=404,
            detail="This Google account is not connected.",
        )

    try:
        message = get_gmail_message(
            email=request.email,
            message_id=request.message_id,
        )

        result = generate_email_reply(
            sender=message["sender"],
            subject=message["subject"],
            email_body=message["body"],
            instruction=request.instruction,
            tone=request.tone,
        )

        return {
            "success": True,
            "message_id": message["id"],
            "thread_id": message["thread_id"],
            "original_subject": message["subject"],
            "draft": result["draft"],
            "model": result["model"],
            "saved_to_gmail": False,
            "sent": False,
        }

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except Exception as exc:
        logger.warning("Email reply generation failed exception_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unable to generate an email reply.",
        )
