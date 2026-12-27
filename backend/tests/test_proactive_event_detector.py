from datetime import datetime, timedelta, timezone

import pytest

from app.proactive.event_detector import detect_task_events


NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def make_task(
    task_id="task-1",
    status="pending",
    due_at=None,
    priority="medium",
):
    return {
        "id": task_id,
        "description": "Complete project work",
        "status": status,
        "due_at": due_at,
        "priority": priority,
    }


def test_detects_overdue_task():
    task = make_task(
        due_at=(NOW - timedelta(hours=1)).isoformat()
    )

    events = detect_task_events([task], now=NOW)

    assert len(events) == 1
    assert events[0].event_type == "task_overdue"
    assert events[0].task_id == "task-1"


def test_detects_upcoming_task():
    task = make_task(
        due_at=(NOW + timedelta(hours=12)).isoformat()
    )

    events = detect_task_events([task], now=NOW)

    assert len(events) == 1
    assert events[0].event_type == "task_upcoming"


def test_detects_task_exactly_at_upcoming_window_boundary():
    task = make_task(
        due_at=(NOW + timedelta(hours=24)).isoformat()
    )

    events = detect_task_events([task], now=NOW)

    assert len(events) == 1
    assert events[0].event_type == "task_upcoming"


def test_task_outside_upcoming_window_is_ignored():
    task = make_task(
        due_at=(NOW + timedelta(hours=25)).isoformat()
    )

    assert detect_task_events([task], now=NOW) == []


def test_completed_task_is_ignored():
    task = make_task(
        status="completed",
        due_at=(NOW - timedelta(hours=1)).isoformat(),
    )

    assert detect_task_events([task], now=NOW) == []


def test_cancelled_task_is_ignored():
    task = make_task(
        status="cancelled",
        due_at=(NOW - timedelta(hours=1)).isoformat(),
    )

    assert detect_task_events([task], now=NOW) == []


def test_task_without_deadline_is_ignored():
    assert detect_task_events(
        [make_task(due_at=None)],
        now=NOW,
    ) == []


def test_naive_deadline_is_ignored():
    task = make_task(
        due_at="2026-12-24T13:00:00"
    )

    assert detect_task_events([task], now=NOW) == []


def test_invalid_deadline_is_ignored():
    task = make_task(due_at="not-a-date")

    assert detect_task_events([task], now=NOW) == []


def test_utc_offset_is_normalized():
    task = make_task(
        due_at="2026-12-24T19:00:00+05:30"
    )

    events = detect_task_events([task], now=NOW)

    assert len(events) == 1
    assert events[0].event_type == "task_upcoming"
    assert events[0].due_at == datetime(
        2026, 12, 24, 13, 30, tzinfo=timezone.utc
    )


def test_in_progress_task_is_detected():
    task = make_task(
        status="in_progress",
        due_at=(NOW - timedelta(minutes=30)).isoformat(),
    )

    events = detect_task_events([task], now=NOW)

    assert len(events) == 1
    assert events[0].event_type == "task_overdue"


def test_naive_current_time_is_rejected():
    with pytest.raises(ValueError):
        detect_task_events(
            [],
            now=datetime(2026, 12, 24, 12, 0),
        )


def test_negative_upcoming_window_is_rejected():
    with pytest.raises(ValueError):
        detect_task_events(
            [],
            now=NOW,
            upcoming_window=timedelta(hours=-1),
        )


def test_event_preserves_task_priority_and_detection_time():
    task = make_task(
        priority="urgent",
        due_at=(NOW + timedelta(hours=2)).isoformat(),
    )

    events = detect_task_events([task], now=NOW)

    assert events[0].priority == "urgent"
    assert events[0].detected_at == NOW
