from datetime import datetime, timezone
from typing import Any

from app.database import recommendation_store, store
from app.proactive.event_detector import detect_task_events
from app.proactive.evaluator import evaluate_task_event


def scan_for_recommendations(
    tasks: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
    task_limit: int = 100,
) -> list[dict[str, Any]]:
    """
    Detect task events, evaluate interventions, and persist recommendations.

    This service does not execute tasks, send notifications, or modify
    task status. Repeated scans are deduplicated by the recommendation store.
    """

    current_time = now or datetime.now(timezone.utc)

    if current_time.tzinfo is None:
        raise ValueError("Current time must include timezone information.")

    if not 1 <= task_limit <= 500:
        raise ValueError("Task limit must be between 1 and 500.")

    if tasks is None:
        store.initialize_database()
        tasks = store.list_tasks(limit=task_limit)

    events = detect_task_events(
        tasks=tasks,
        now=current_time,
    )

    recommendations = []

    for event in events:
        draft = evaluate_task_event(
            event=event,
            now=current_time,
        )

        recommendation = (
            recommendation_store.create_or_get_recommendation(
                task_id=draft.task_id,
                event_type=draft.event_type,
                title=draft.title,
                message=draft.message,
                priority=draft.priority,
                detected_at=event.detected_at,
                urgency=draft.urgency,
                intervention_type=draft.intervention_type,
                suggested_action=draft.suggested_action,
            )
        )

        if recommendation is not None:
            recommendations.append(recommendation)

    return recommendations
