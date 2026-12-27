from app.database.store import (
    initialize_database,
    get_social_conversation,
    get_social_draft,
    list_social_drafts,
    update_social_draft,
)

from app.services.social_conversation import process_social_message
from app.services.social_evaluation import evaluate_social_draft


def create_social_content_tool(
    *,
    user_id: str,
    message: str,
    conversation_id: str | None = None,
) -> dict:
    """Generate platform-specific social drafts conversationally."""

    if not user_id or not user_id.strip():
        return {"success": False, "error": "User ID is required."}

    try:
        initialize_database()

        result = process_social_message(
            user_id=user_id,
            message=message,
            conversation_id=conversation_id,
        )

        return {
            "success": True,
            **result,
        }

    except (ValueError, RuntimeError) as exc:
        return {"success": False, "error": str(exc)}


def list_social_drafts_tool(
    *,
    user_id: str,
    conversation_id: str,
) -> dict:
    """Retrieve drafts only from a conversation owned by the user."""

    initialize_database()

    conversation = get_social_conversation(
        conversation_id,
        user_id,
    )

    if conversation is None:
        return {
            "success": False,
            "error": "Conversation not found.",
        }

    drafts = list_social_drafts(conversation_id)

    return {
        "success": True,
        "drafts": drafts,
        "count": len(drafts),
    }


def evaluate_social_draft_tool(
    *,
    user_id: str,
    draft_id: str,
) -> dict:
    """Evaluate an existing draft without modifying it."""

    initialize_database()

    draft = get_social_draft(draft_id)

    if draft is None:
        return {"success": False, "error": "Draft not found."}

    conversation = get_social_conversation(
        draft["conversation_id"],
        user_id,
    )

    if conversation is None:
        return {"success": False, "error": "Draft not found."}

    evaluation = evaluate_social_draft(
        platform=draft["platform"],
        content=draft["content"],
    )

    return {
        "success": True,
        "draft_id": draft_id,
        "evaluation": evaluation,
    }


def edit_social_draft_tool(
    *,
    user_id: str,
    draft_id: str,
    content: str,
) -> dict:
    """Edit a draft after verifying ownership."""

    if not content or not content.strip():
        return {"success": False, "error": "Draft content cannot be empty."}

    if len(content) > 12000:
        return {"success": False, "error": "Draft content is too long."}

    initialize_database()

    draft = get_social_draft(draft_id)

    if draft is None:
        return {"success": False, "error": "Draft not found."}

    conversation = get_social_conversation(
        draft["conversation_id"],
        user_id,
    )

    if conversation is None:
        return {"success": False, "error": "Draft not found."}

    updated = update_social_draft(
        draft_id=draft_id,
        content=content.strip(),
        status="draft",
    )

    evaluation = evaluate_social_draft(
        platform=updated["platform"],
        content=updated["content"],
    )

    return {
        "success": True,
        "draft": updated,
        "evaluation": evaluation,
        "message": "Draft updated. Review it before publishing.",
    }
