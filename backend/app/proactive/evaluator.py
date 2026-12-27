from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.proactive.event_detector import TaskEvent


VALID_PRIORITIES = {"low", "medium", "high", "urgent"}
VALID_EVENT_TYPES = {"task_overdue", "task_upcoming"}


@dataclass(frozen=True)
class RecommendationDraft:
    task_id: str
    event_type: str
    title: str
    message: str
    priority: str
    urgency: str
    intervention_type: str
    suggested_action: str


def evaluate_task_event(
    event: TaskEvent,
    now: datetime | None = None,
) -> RecommendationDraft:
    """
    Convert a detected task event into a deterministic intervention.

    This function does not persist recommendations, execute actions,
    or infer psychological causes of procrastination.
    """

    if event.event_type not in VALID_EVENT_TYPES:
        raise ValueError("Unsupported task event type.")

    if event.priority not in VALID_PRIORITIES:
        raise ValueError("Invalid task priority.")

    if not event.task_id or not event.description.strip():
        raise ValueError("Task ID and description are required.")

    current_time = now or event.detected_at

    if current_time.tzinfo is None:
        raise ValueError("Current time must include timezone information.")

    if event.due_at.tzinfo is None:
        raise ValueError("Task deadline must include timezone information.")

    current_time = current_time.astimezone(timezone.utc)
    due_at = event.due_at.astimezone(timezone.utc)

    if event.event_type == "task_overdue":
        if due_at >= current_time:
            raise ValueError("Overdue event must have a past deadline.")

        urgency = (
            "high"
            if event.priority in {"high", "urgent"}
            else "medium"
        )

        intervention_type = "two_minute_start"
        suggested_action = "start_task"

        title = "Let's restart this task"

        message = (
            f'"{event.description}" is overdue. '
            "Start with just two minutes of work. "
            "You don't need to finish everything right now."
        )

    else:
        remaining = due_at - current_time

        if remaining <= timedelta(0):
            raise ValueError("Upcoming event must have a future deadline.")

        if (
            remaining <= timedelta(hours=2)
            or event.priority in {"high", "urgent"}
        ):
            urgency = "high"
            intervention_type = "two_minute_start"
            suggested_action = "start_task"

            title = "Start before the deadline"

            message = (
                f'"{event.description}" is approaching its deadline. '
                "Take two minutes to get started."
            )

        else:
            urgency = event.priority
            intervention_type = "plan_next_step"
            suggested_action = "break_down_task"

            title = "Prepare for your upcoming task"

            message = (
                f'"{event.description}" is coming up. '
                "Identify one small action you can complete next."
            )

    return RecommendationDraft(
        task_id=event.task_id,
        event_type=event.event_type,
        title=title,
        message=message,
        priority=event.priority,
        urgency=urgency,
        intervention_type=intervention_type,
        suggested_action=suggested_action,
    )
