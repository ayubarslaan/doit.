from datetime import datetime, timedelta, timezone

import pytest

from app.database import store
from app.database import recommendation_store
from app.proactive.service import scan_for_recommendations


NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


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


def test_overdue_task_generates_recommendation(isolated_db):
    task = make_task(
        due_at=(NOW - timedelta(hours=1)).isoformat(),
    )

    results = scan_for_recommendations(tasks=[task], now=NOW)

    assert len(results) == 1
    assert results[0]["event_type"] == "task_overdue"
    assert results[0]["task_id"] == "task-1"
    assert results[0]["status"] == "pending"


def test_upcoming_task_generates_recommendation(isolated_db):
    task = make_task(
        due_at=(NOW + timedelta(hours=12)).isoformat(),
    )

    results = scan_for_recommendations(tasks=[task], now=NOW)

    assert len(results) == 1
    assert results[0]["event_type"] == "task_upcoming"
    assert results[0]["intervention_type"] == "plan_next_step"
    assert results[0]["suggested_action"] == "break_down_task"


def test_urgent_upcoming_task_preserves_intervention_metadata(isolated_db):
    task = make_task(
        due_at=(NOW + timedelta(hours=1)).isoformat(),
        priority="high",
    )

    results = scan_for_recommendations(tasks=[task], now=NOW)

    assert len(results) == 1
    assert results[0]["priority"] == "high"
    assert results[0]["urgency"] == "high"
    assert results[0]["intervention_type"] == "two_minute_start"
    assert results[0]["suggested_action"] == "start_task"


def test_overdue_task_uses_two_minute_intervention(isolated_db):
    task = make_task(
        due_at=(NOW - timedelta(hours=2)).isoformat(),
    )

    results = scan_for_recommendations(tasks=[task], now=NOW)

    assert results[0]["intervention_type"] == "two_minute_start"
    assert results[0]["suggested_action"] == "start_task"


def test_task_without_deadline_generates_nothing(isolated_db):
    task = make_task(due_at=None)

    results = scan_for_recommendations(tasks=[task], now=NOW)

    assert results == []
    assert recommendation_store.list_recommendations() == []


def test_empty_task_list_generates_nothing(isolated_db):
    results = scan_for_recommendations(tasks=[], now=NOW)

    assert results == []
    assert recommendation_store.list_recommendations() == []


def test_completed_task_generates_nothing(isolated_db):
    task = make_task(
        status="completed",
        due_at=(NOW - timedelta(hours=1)).isoformat(),
    )

    assert scan_for_recommendations(tasks=[task], now=NOW) == []


def test_repeated_scans_do_not_duplicate_recommendations(isolated_db):
    task = make_task(
        due_at=(NOW - timedelta(hours=1)).isoformat(),
    )

    first = scan_for_recommendations(tasks=[task], now=NOW)
    second = scan_for_recommendations(tasks=[task], now=NOW)

    assert len(first) == 1
    assert len(second) == 1
    assert first[0]["id"] == second[0]["id"]
    assert len(recommendation_store.list_recommendations()) == 1


def test_service_loads_tasks_from_database_when_not_provided(
    isolated_db,
    monkeypatch,
):
    task = make_task(
        due_at=(NOW + timedelta(hours=12)).isoformat(),
    )

    monkeypatch.setattr(
        store,
        "list_tasks",
        lambda limit=50: [task],
    )

    results = scan_for_recommendations(now=NOW)

    assert len(results) == 1
    assert results[0]["task_id"] == "task-1"


def test_naive_current_time_is_rejected():
    with pytest.raises(ValueError):
        scan_for_recommendations(
            tasks=[],
            now=datetime(2026, 12, 24, 12, 0),
        )


def test_invalid_task_limit_is_rejected():
    with pytest.raises(ValueError):
        scan_for_recommendations(tasks=[], task_limit=0)
