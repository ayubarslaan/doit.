from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.database import recommendation_store, store
from app.main import app


client = TestClient(app)


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


def create_recommendation():
    return recommendation_store.create_or_get_recommendation(
        task_id="task-1",
        event_type="task_overdue",
        title="Task overdue",
        message="Your task deadline has passed.",
        priority="high",
        urgency="high",
        intervention_type="two_minute_start",
        suggested_action="start_task",
    )


def test_list_recommendations(isolated_db):
    create_recommendation()

    response = client.get("/api/recommendations/")

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    assert len(data["recommendations"]) == 1
    assert data["recommendations"][0]["status"] == "pending"


def test_filter_recommendations_by_status(isolated_db):
    item = create_recommendation()
    recommendation_store.approve_recommendation(item["id"])

    response = client.get("/api/recommendations/?status=approved")

    assert response.status_code == 200
    assert len(response.json()["recommendations"]) == 1
    assert response.json()["recommendations"][0]["status"] == "approved"


def test_list_recommendations_rejects_invalid_status(isolated_db):
    response = client.get("/api/recommendations/?status=unknown")

    assert response.status_code == 422


def test_approve_recommendation(isolated_db):
    item = create_recommendation()

    response = client.post(
        f"/api/recommendations/{item['id']}/approve"
    )

    assert response.status_code == 200
    assert response.json()["recommendation"]["status"] == "approved"


def test_dismiss_recommendation(isolated_db):
    item = create_recommendation()

    response = client.post(
        f"/api/recommendations/{item['id']}/dismiss"
    )

    assert response.status_code == 200
    assert response.json()["recommendation"]["status"] == "dismissed"


def test_defer_recommendation(isolated_db):
    item = create_recommendation()
    future_time = datetime.now(timezone.utc) + timedelta(hours=2)

    response = client.post(
        f"/api/recommendations/{item['id']}/defer",
        json={"until": future_time.isoformat()},
    )

    assert response.status_code == 200
    assert response.json()["recommendation"]["status"] == "deferred"


def test_defer_rejects_timezone_naive_timestamp(isolated_db):
    item = create_recommendation()

    response = client.post(
        f"/api/recommendations/{item['id']}/defer",
        json={"until": "2030-01-01T12:00:00"},
    )

    assert response.status_code == 422


def test_defer_rejects_past_timestamp(isolated_db):
    item = create_recommendation()
    past_time = datetime.now(timezone.utc) - timedelta(hours=1)

    response = client.post(
        f"/api/recommendations/{item['id']}/defer",
        json={"until": past_time.isoformat()},
    )

    assert response.status_code == 422


def test_approve_missing_recommendation_returns_404(isolated_db):
    response = client.post(
        "/api/recommendations/nonexistent/approve"
    )

    assert response.status_code == 404


def test_dismiss_missing_recommendation_returns_404(isolated_db):
    response = client.post(
        "/api/recommendations/nonexistent/dismiss"
    )

    assert response.status_code == 404


def test_defer_missing_recommendation_returns_404(isolated_db):
    future_time = datetime.now(timezone.utc) + timedelta(hours=1)

    response = client.post(
        "/api/recommendations/nonexistent/defer",
        json={"until": future_time.isoformat()},
    )

    assert response.status_code == 404


def test_approved_recommendation_cannot_be_dismissed(isolated_db):
    item = create_recommendation()
    recommendation_store.approve_recommendation(item["id"])

    response = client.post(
        f"/api/recommendations/{item['id']}/dismiss"
    )

    assert response.status_code == 409


def test_dismissed_recommendation_cannot_be_approved(isolated_db):
    item = create_recommendation()
    recommendation_store.dismiss_recommendation(item["id"])

    response = client.post(
        f"/api/recommendations/{item['id']}/approve"
    )

    assert response.status_code == 409


def test_approved_recommendation_cannot_be_deferred(isolated_db):
    item = create_recommendation()
    recommendation_store.approve_recommendation(item["id"])
    future_time = datetime.now(timezone.utc) + timedelta(hours=1)

    response = client.post(
        f"/api/recommendations/{item['id']}/defer",
        json={"until": future_time.isoformat()},
    )

    assert response.status_code == 409
    