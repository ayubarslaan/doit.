from datetime import datetime, timedelta, timezone

import pytest

from app.database import store
from app.database import recommendation_store as recommendations


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


def create_recommendation(task_id="task-1", event_type="task_overdue"):
    return recommendations.create_or_get_recommendation(
        task_id=task_id,
        event_type=event_type,
        title="Task overdue",
        message="Your task deadline has passed.",
        priority="high",
    )


def test_create_recommendation(isolated_db):
    item = create_recommendation()

    assert item["task_id"] == "task-1"
    assert item["event_type"] == "task_overdue"
    assert item["status"] == "pending"
    assert item["priority"] == "high"


def test_duplicate_active_recommendation_is_prevented(isolated_db):
    first = create_recommendation()
    second = create_recommendation()

    assert first["id"] == second["id"]
    assert len(recommendations.list_recommendations()) == 1


def test_different_event_types_can_have_separate_recommendations(isolated_db):
    overdue = create_recommendation(event_type="task_overdue")
    upcoming = create_recommendation(event_type="task_upcoming")

    assert overdue["id"] != upcoming["id"]
    assert len(recommendations.list_recommendations()) == 2


def test_dismissed_recommendation_allows_new_recommendation(isolated_db):
    first = create_recommendation()

    dismissed = recommendations.dismiss_recommendation(first["id"])

    assert dismissed["status"] == "dismissed"

    second = create_recommendation()

    assert second["id"] != first["id"]
    assert second["status"] == "pending"


def test_approve_pending_recommendation(isolated_db):
    item = create_recommendation()

    approved = recommendations.approve_recommendation(item["id"])

    assert approved["status"] == "approved"
    assert approved["decided_at"] is not None


def test_dismiss_pending_recommendation(isolated_db):
    item = create_recommendation()

    dismissed = recommendations.dismiss_recommendation(item["id"])

    assert dismissed["status"] == "dismissed"


def test_defer_pending_recommendation(isolated_db):
    item = create_recommendation()
    future = datetime.now(timezone.utc) + timedelta(hours=2)

    deferred = recommendations.defer_recommendation(item["id"], future)

    assert deferred["status"] == "deferred"
    assert datetime.fromisoformat(deferred["available_at"]) == future


def test_deferral_requires_future_timestamp(isolated_db):
    item = create_recommendation()
    past = datetime.now(timezone.utc) - timedelta(hours=1)

    with pytest.raises(ValueError):
        recommendations.defer_recommendation(item["id"], past)


def test_deferral_rejects_naive_timestamp(isolated_db):
    item = create_recommendation()
    naive = datetime.now() + timedelta(hours=1)

    with pytest.raises(ValueError):
        recommendations.defer_recommendation(item["id"], naive)


def test_deferred_recommendation_can_be_approved(isolated_db):
    item = create_recommendation()

    recommendations.defer_recommendation(
        item["id"],
        datetime.now(timezone.utc) + timedelta(hours=1),
    )

    approved = recommendations.approve_recommendation(item["id"])

    assert approved["status"] == "approved"


def test_approved_recommendation_cannot_be_dismissed(isolated_db):
    item = create_recommendation()
    recommendations.approve_recommendation(item["id"])

    assert recommendations.dismiss_recommendation(item["id"]) is None


def test_only_approved_recommendations_can_be_completed(isolated_db):
    item = create_recommendation()

    assert recommendations.complete_recommendation(item["id"]) is None

    recommendations.approve_recommendation(item["id"])

    completed = recommendations.complete_recommendation(item["id"])

    assert completed["status"] == "completed"


def test_unknown_recommendation_returns_none(isolated_db):
    assert recommendations.approve_recommendation("missing-id") is None


def test_list_recommendations_by_status(isolated_db):
    first = create_recommendation()
    second = create_recommendation(task_id="task-2")

    recommendations.approve_recommendation(first["id"])

    pending = recommendations.list_recommendations("pending")
    approved = recommendations.list_recommendations("approved")

    assert len(pending) == 1
    assert pending[0]["id"] == second["id"]
    assert len(approved) == 1
    assert approved[0]["id"] == first["id"]


def test_invalid_event_type_is_rejected(isolated_db):
    with pytest.raises(ValueError):
        create_recommendation(event_type="unknown_event")


def test_invalid_priority_is_rejected(isolated_db):
    with pytest.raises(ValueError):
        recommendations.create_or_get_recommendation(
            task_id="task-1",
            event_type="task_overdue",
            title="Title",
            message="Message",
            priority="critical",
        )
