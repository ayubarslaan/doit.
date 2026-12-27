from app.database.google_accounts import list_google_accounts
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.integrations.gmail import (
    list_gmail_messages,
    get_gmail_message,
)
from app.services.email_drafting import generate_email_reply


def _verify_connected_account(email: str) -> bool:
    """Verify that the Gmail account belongs to the local application user."""

    if not email or not email.strip():
        return False

    accounts = list_google_accounts(LOCAL_DEMO_USER_ID)

    return any(
        account["email"].lower() == email.strip().lower()
        for account in accounts
    )


def list_emails_tool(
    *,
    email: str,
    max_results: int = 10,
    query: str = "",
) -> dict:
    """Retrieve recent emails from a connected Gmail account."""

    if not 1 <= max_results <= 20:
        return {
            "success": False,
            "error": "Maximum results must be between 1 and 20.",
        }

    if not _verify_connected_account(email):
        return {
            "success": False,
            "error": "Google account is not connected.",
        }

    try:
        messages = list_gmail_messages(
            email=email,
            max_results=max_results,
            query=query,
        )

        return {
            "success": True,
            "messages": messages,
            "count": len(messages),
        }

    except (ValueError, PermissionError, RuntimeError) as exc:
        return {"success": False, "error": str(exc)}


def get_email_tool(
    *,
    email: str,
    message_id: str,
) -> dict:
    """Retrieve one email from a connected Gmail account."""

    if not _verify_connected_account(email):
        return {
            "success": False,
            "error": "Google account is not connected.",
        }

    try:
        message = get_gmail_message(
            email=email,
            message_id=message_id,
        )

        return {
            "success": True,
            "message": message,
        }

    except (ValueError, PermissionError, RuntimeError) as exc:
        return {"success": False, "error": str(exc)}


def draft_email_reply_tool(
    *,
    email: str,
    message_id: str,
    instruction: str = "",
    tone: str = "professional",
) -> dict:
    """Generate an editable reply without sending or saving it to Gmail."""

    if not _verify_connected_account(email):
        return {
            "success": False,
            "error": "Google account is not connected.",
        }

    try:
        original = get_gmail_message(
            email=email,
            message_id=message_id,
        )

        generated = generate_email_reply(
            sender=original["sender"],
            subject=original["subject"],
            email_body=original["body"],
            instruction=instruction,
            tone=tone,
        )

        return {
            "success": True,
            "message_id": message_id,
            "draft": generated["draft"],
            "model": generated["model"],
            "saved_to_gmail": False,
            "sent": False,
        }

    except (ValueError, PermissionError, RuntimeError) as exc:
        return {"success": False, "error": str(exc)}
    