from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.database.reminder_store import (
    create_reminder,
    list_reminders,
    get_reminder,
    cancel_reminder,
    mark_reminder_acknowledged,
)

from app.services.reminder_scheduler import (
    scheduler,
    schedule_reminder,
    stop_alarm_sound,
)


VALID_REPEAT_RULES = {
    "daily",
    "weekdays",
    "weekly",
    "monthly",
}


def create_reminder_tool(
    title: str,
    scheduled_at: str,
    timezone_name: str = "Asia/Kolkata",
    repeat_rule: str | None = None,
) -> dict:
    """Create and schedule a reminder."""

    if not title or not title.strip():
        return {"success": False, "error": "Reminder title is required."}

    try:
        scheduled_time = datetime.fromisoformat(scheduled_at)
    except (TypeError, ValueError):
        return {
            "success": False,
            "error": "Invalid scheduled_at. Provide an ISO 8601 datetime.",
        }

    if scheduled_time.tzinfo is None:
        return {
            "success": False,
            "error": "Reminder time must include a timezone.",
        }

    if scheduled_time <= datetime.now(timezone.utc):
        return {
            "success": False,
            "error": "Reminder time must be in the future.",
        }

    try:
        ZoneInfo(timezone_name)
    except (TypeError, ValueError):
        return {"success": False, "error": "Invalid timezone."}

    if repeat_rule is not None and repeat_rule not in VALID_REPEAT_RULES:
        return {
            "success": False,
            "error": "Unsupported repeat rule.",
        }

    reminder = create_reminder(
        title=title.strip(),
        scheduled_at=scheduled_time.isoformat(),
        timezone_name=timezone_name,
        repeat_rule=repeat_rule,
    )

    if scheduler.running:
        try:
            schedule_reminder(reminder)
        except Exception:
            cancel_reminder(reminder["id"])
            raise

    return {
        "success": True,
        "message": "Reminder created successfully.",
        "reminder": reminder,
    }


def list_reminders_tool(status: str | None = None) -> dict:
    """List reminders, optionally filtered by status."""

    reminders = list_reminders(status=status)

    return {
        "success": True,
        "reminders": reminders,
        "count": len(reminders),
    }


def cancel_reminder_tool(reminder_id: str) -> dict:
    """Cancel a scheduled reminder."""

    reminder = get_reminder(reminder_id)

    if reminder is None:
        return {"success": False, "error": "Reminder not found."}

    if not cancel_reminder(reminder_id):
        return {
            "success": False,
            "error": "Reminder cannot be cancelled.",
        }

    if scheduler.running:
        job = scheduler.get_job(reminder_id)

        if job:
            scheduler.remove_job(reminder_id)

    return {
        "success": True,
        "message": "Reminder cancelled.",
        "reminder_id": reminder_id,
    }


def acknowledge_reminder_tool(reminder_id: str) -> dict:
    """Stop an active reminder alarm and acknowledge the reminder."""

    reminder = get_reminder(reminder_id)

    if reminder is None:
        return {"success": False, "error": "Reminder not found."}

    if reminder["status"] != "triggered":
        return {
            "success": False,
            "error": "Reminder has not been triggered.",
        }

    stopped = stop_alarm_sound(reminder_id)

    acknowledged = mark_reminder_acknowledged(reminder_id)

    if not acknowledged:
        return {
            "success": False,
            "error": "Reminder could not be acknowledged.",
        }

    return {
        "success": True,
        "message": "Reminder acknowledged.",
        "alarm_stopped": stopped,
        "reminder_id": reminder_id,
    }
