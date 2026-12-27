from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


ACTIVE_STATUSES = {"pending", "in_progress"}


@dataclass(frozen=True)
class TaskEvent:
    event_type: str
    task_id: str
    description: str
    priority: str
    due_at: datetime
    detected_at: datetime


def detect_task_events(
    tasks: list[dict[str, Any]],
    now: datetime | None = None,
    upcoming_window: timedelta = timedelta(hours=24),
) -> list[TaskEvent]:
    """
    Detect overdue and upcoming events for active tasks.

    This function is deterministic and has no persistence or execution
    side effects. All comparisons are performed in UTC.
    """

    current_time = now or datetime.now(timezone.utc)

    if current_time.tzinfo is None:
        raise ValueError("now must include timezone information.")

    current_time = current_time.astimezone(timezone.utc)

    if upcoming_window < timedelta(0):
        raise ValueError("upcoming_window cannot be negative.")

    events = []

    for task in tasks:
        if task.get("status") not in ACTIVE_STATUSES:
            continue

        raw_due_at = task.get("due_at")

        if not raw_due_at:
            continue

        try:
            due_at = datetime.fromisoformat(
                raw_due_at.replace("Z", "+00:00")
            )
        except (ValueError, AttributeError):
            continue

        if due_at.tzinfo is None:
            continue

        due_at = due_at.astimezone(timezone.utc)

        if due_at < current_time:
            event_type = "task_overdue"
        elif due_at <= current_time + upcoming_window:
            event_type = "task_upcoming"
        else:
            continue

        events.append(
            TaskEvent(
                event_type=event_type,
                task_id=task["id"],
                description=task["description"],
                priority=task.get("priority", "medium"),
                due_at=due_at,
                detected_at=current_time,
            )
        )

    return events
