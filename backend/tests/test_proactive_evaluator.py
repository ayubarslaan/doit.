from datetime import datetime, timedelta, timezone

import pytest

from app.proactive.event_detector import TaskEvent
from app.proactive.evaluator import evaluate_task_event


NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def make_event(
    event_type="task_upcoming",
    priority="medium",
    due_at=None,
    description="Complete project report",
):
    return TaskEvent(
        event_type=event_type,
        task_id="task-1",
        description=description,
        priority=priority,
        due_at=due_at or NOW + timedelta(hours=12),
        detected_at=NOW,
    )


def test_overdue_task_gets_two_minute_restart():
    event = make_event(
        event_type="task_overdue",
        due_at=NOW - timedelta(hours=2),
    )

    result = evaluate_task_event(event)

    assert result.intervention_type == "two_minute_start"
    assert result.suggested_action == "start_task"
    assert result.urgency == "medium"


def test_high_priority_overdue_task_gets_high_urgency():
    event = make_event(
        event_type="task_overdue",
        priority="high",
        due_at=NOW - timedelta(hours=1),
    )

    result = evaluate_task_event(event)

    assert result.urgency == "high"


def test_urgent_overdue_task_gets_high_urgency():
    event = make_event(
        event_type="task_overdue",
        priority="urgent",
        due_at=NOW - timedelta(hours=1),
    )

    result = evaluate_task_event(event)

    assert result.urgency == "high"


def test_upcoming_task_within_two_hours_gets_two_minute_start():
    event = make_event(
        due_at=NOW + timedelta(hours=1),
    )

    result = evaluate_task_event(event)

    assert result.intervention_type == "two_minute_start"
    assert result.suggested_action == "start_task"
    assert result.urgency == "high"


def test_high_priority_upcoming_task_gets_two_minute_start():
    event = make_event(
        priority="high",
        due_at=NOW + timedelta(hours=12),
    )

    result = evaluate_task_event(event)

    assert result.intervention_type == "two_minute_start"
    assert result.urgency == "high"


def test_normal_upcoming_task_gets_next_step_planning():
    event = make_event(
        priority="medium",
        due_at=NOW + timedelta(hours=12),
    )

    result = evaluate_task_event(event)

    assert result.intervention_type == "plan_next_step"
    assert result.suggested_action == "break_down_task"
    assert result.urgency == "medium"


def test_low_priority_upcoming_task_gets_low_urgency():
    event = make_event(
        priority="low",
        due_at=NOW + timedelta(hours=12),
    )

    result = evaluate_task_event(event)

    assert result.urgency == "low"


def test_recommendation_preserves_task_information():
    event = make_event(description="Prepare hackathon demo")

    result = evaluate_task_event(event)

    assert result.task_id == "task-1"
    assert result.event_type == "task_upcoming"
    assert "Prepare hackathon demo" in result.message


def test_invalid_event_type_is_rejected():
    event = make_event()
    invalid_event = TaskEvent(
        event_type="unknown",
        task_id=event.task_id,
        description=event.description,
        priority=event.priority,
        due_at=event.due_at,
        detected_at=event.detected_at,
    )

    with pytest.raises(ValueError):
        evaluate_task_event(invalid_event)


def test_invalid_priority_is_rejected():
    event = make_event(priority="critical")

    with pytest.raises(ValueError):
        evaluate_task_event(event)


def test_upcoming_event_with_past_deadline_is_rejected():
    event = make_event(
        due_at=NOW - timedelta(hours=1),
    )

    with pytest.raises(ValueError):
        evaluate_task_event(event)


def test_overdue_event_with_future_deadline_is_rejected():
    event = make_event(
        event_type="task_overdue",
        due_at=NOW + timedelta(hours=1),
    )

    with pytest.raises(ValueError):
        evaluate_task_event(event)


def test_naive_current_time_is_rejected():
    event = make_event()

    with pytest.raises(ValueError):
        evaluate_task_event(
            event,
            now=datetime(2026, 12, 24, 12, 0),
        )
