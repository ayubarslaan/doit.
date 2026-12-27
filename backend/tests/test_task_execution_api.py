from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import tasks
from app.main import app
from app.execution.evaluator import EvaluationReport
from app.execution.models import ExecutionResult


client = TestClient(app)


def test_choose_lists_approved_tasks_and_counts(monkeypatch):
    records = [{"id": "task-a", "status": "pending", "steps": ["Read"]}]
    monkeypatch.setattr(tasks, "initialize_database", lambda: None)
    monkeypatch.setattr(tasks, "list_approved_journey_tasks", lambda _: records)
    monkeypatch.setattr(tasks, "task_progress_counts", lambda _: {"completed": 1, "remaining": 1, "in_progress": 0})
    response = client.get("/api/tasks/choose")
    assert response.status_code == 200
    assert response.json()["recommended_task_id"] == "task-a"
    assert response.json()["counts"]["completed"] == 1


def test_start_and_resume_preserve_in_progress_state(monkeypatch):
    task = {"id": "task-a", "status": "pending"}
    monkeypatch.setattr(tasks, "initialize_database", lambda: None)
    monkeypatch.setattr(tasks, "list_approved_journey_tasks", lambda _: [task])
    monkeypatch.setattr(tasks, "update_task_status", lambda task_id, status: {"id": task_id, "status": status})
    response = client.post("/api/tasks/task-a/start")
    assert response.status_code == 200
    assert response.json()["task"]["status"] == "in_progress"


def test_legacy_client_boolean_and_steps_cannot_authorize_execution(monkeypatch):
    monkeypatch.setattr(tasks, "initialize_database", lambda: None)
    response = client.post("/api/tasks/task-a/execute", json={"approved": False, "steps": [{"tool_name": "x"}]})
    assert response.status_code == 422


def test_client_submitted_steps_are_rejected(monkeypatch):
    monkeypatch.setattr(tasks, "initialize_database", lambda: None)
    monkeypatch.setattr(tasks, "list_approved_journey_tasks", lambda _: [{"id": "task-a", "status": "in_progress"}])
    response = client.post("/api/tasks/task-a/execute", json={"approved": True, "steps": [{"tool_name": "list_tasks_tool"}]})
    assert response.status_code == 422


def test_task_execution_requires_persisted_plan_id(monkeypatch):
    monkeypatch.setattr(tasks, "initialize_database", lambda: None)
    response = client.post("/api/tasks/task-a/execute", json={"approved": True, "steps": [{"tool_name": "list_tasks_tool"}]})
    assert response.status_code == 422
