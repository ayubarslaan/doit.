from app.integrations.google_oauth import LOCAL_DEMO_USER_ID

from app.tools.task_tools import (
    create_task_tool,
    get_task_tool,
    list_tasks_tool,
)

from app.tools.reminder_tools import (
    create_reminder_tool,
    list_reminders_tool,
    cancel_reminder_tool,
    acknowledge_reminder_tool,
)

from app.tools.social_tools import (
    create_social_content_tool,
    list_social_drafts_tool,
    evaluate_social_draft_tool,
    edit_social_draft_tool,
)

from app.tools.email_tools import (
    list_emails_tool,
    get_email_tool,
    draft_email_reply_tool,
)


# Social wrappers bind identity from the application,
# rather than accepting user_id from the LLM.

def create_social_content(message: str, conversation_id: str | None = None) -> dict:
    """Generate platform-specific social media drafts from a user message."""

    return create_social_content_tool(
        user_id=LOCAL_DEMO_USER_ID,
        message=message,
        conversation_id=conversation_id,
    )


def list_social_drafts(conversation_id: str) -> dict:
    """Retrieve all social media drafts belonging to a conversation."""

    return list_social_drafts_tool(
        user_id=LOCAL_DEMO_USER_ID,
        conversation_id=conversation_id,
    )


def evaluate_social_draft(draft_id: str) -> dict:
    """Evaluate a social media draft for platform constraints and content issues."""

    return evaluate_social_draft_tool(
        user_id=LOCAL_DEMO_USER_ID,
        draft_id=draft_id,
    )


def edit_social_draft(draft_id: str, content: str) -> dict:
    """Update a social media draft and evaluate the revised content."""

    return edit_social_draft_tool(
        user_id=LOCAL_DEMO_USER_ID,
        draft_id=draft_id,
        content=content,
    )



def get_application_tools() -> list:
    """Return the application tools available to ADK agents."""

    return [
        # Task tools
        create_task_tool,
        get_task_tool,
        list_tasks_tool,

        # Reminder tools
        create_reminder_tool,
        list_reminders_tool,
        cancel_reminder_tool,
        acknowledge_reminder_tool,

        # Social content tools
        create_social_content,
        list_social_drafts,
        evaluate_social_draft,
        edit_social_draft,

        # Email tools
        list_emails_tool,
        get_email_tool,
        draft_email_reply_tool,
    ]


# Execution-boundary policy. Plan approval permits these app-local operations;
# external delivery actions remain blocked until a separate workflow exists.
TOOL_PERMISSIONS = {
    "create_task_tool": "internal_mutation",
    "get_task_tool": "read_only",
    "list_tasks_tool": "read_only",
    "create_reminder_tool": "internal_mutation",
    "list_reminders_tool": "read_only",
    "cancel_reminder_tool": "internal_mutation",
    "acknowledge_reminder_tool": "internal_mutation",
    "create_social_content": "internal_mutation",
    "list_social_drafts": "read_only",
    "evaluate_social_draft": "read_only",
    "edit_social_draft": "internal_mutation",
    "list_emails_tool": "read_only",
    "get_email_tool": "read_only",
    "draft_email_reply_tool": "internal_mutation",
    "send_email_tool": "external_approval_required",
    "publish_social_content": "external_approval_required",
}
