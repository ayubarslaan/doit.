from concurrent.futures import ThreadPoolExecutor
import sqlite3

from fastapi.testclient import TestClient

from app.database import store
from app.main import app
from app.agent.workflow_state import begin_checkpoint, finish_checkpoint, get_workflow, list_checkpoints, recover_interrupted_workflows
from app.execution.plan_store import recover_interrupted_plans

client = TestClient(app)


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "resume.sqlite")
    store.initialize_database()


def create_read_plan():
    response = client.post("/api/executions/plans", json={"plan_version": 2,
        "steps": [{"tool_name": "list_tasks_tool", "arguments": {"limit": 4}},
                  {"tool_name": "list_reminders_tool", "arguments": {}}]})
    assert response.status_code == 200
    execution_id = response.json()["plan"]["execution_id"]
    assert client.post(f"/api/executions/plans/{execution_id}/approve").status_code == 200
    return execution_id


def interrupt(execution_id):
    from app.execution.plan_store import claim_plan
    claim_plan(execution_id, "local-demo-user")
    recover_interrupted_plans()
    recover_interrupted_workflows()


def test_checkpoint_survives_database_reinitialization_and_resume_reuses_prefix(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    execution_id = create_read_plan()
    plan = client.get(f"/api/executions/plans/{execution_id}").json()["plan"]
    checkpoint = begin_checkpoint(execution_id=execution_id, user_id="local-demo-user", plan_version=2,
                                  step_index=0, tool_name="list_tasks_tool", arguments={"limit": 4})
    finish_checkpoint(checkpoint_id=checkpoint["checkpoint_id"], user_id="local-demo-user",
                      status="completed", result={"step_index": 0, "tool_name": "list_tasks_tool",
                      "success": True, "result": {"success": True, "tasks": []}, "error": None,
                      "error_type": None, "verification_status": "not_verified", "verification_evidence": None})
    store.initialize_database()
    assert list_checkpoints(execution_id, "local-demo-user")[0]["status"] == "completed"
    interrupt(execution_id)
    response = client.post(f"/api/executions/plans/{execution_id}/resume")
    assert response.status_code == 200, response.text
    assert response.json()["plan_status"] == "COMPLETED"
    checkpoints = client.get(f"/api/executions/plans/{execution_id}").json()["checkpoints"]
    assert [item["status"] for item in checkpoints] == ["completed", "completed"]
    assert get_workflow(execution_id, "local-demo-user")["execution_status"] == "completed"


def test_mutating_plan_and_stale_approval_are_not_resumable(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    response = client.post("/api/executions/plans", json={"steps": [{"tool_name": "create_task_tool", "arguments": {"description": "Do it"}}]})
    execution_id = response.json()["plan"]["execution_id"]
    client.post(f"/api/executions/plans/{execution_id}/approve")
    interrupt(execution_id)
    denied = client.post(f"/api/executions/plans/{execution_id}/resume")
    assert denied.status_code == 409
    assert "mutations" in denied.json()["detail"]

    read_id = create_read_plan()
    interrupt(read_id)
    with sqlite3.connect(store.DATABASE_PATH) as db:
        db.execute("UPDATE execution_plans SET plan_version=plan_version+1 WHERE execution_id=?", (read_id,))
    mismatch = client.post(f"/api/executions/plans/{read_id}/resume")
    assert mismatch.status_code == 409
    assert "approval" in mismatch.json()["detail"].lower()


def test_workflow_inspection_is_user_scoped(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    execution_id = create_read_plan()
    from app.execution.plan_store import get_plan
    assert get_plan(execution_id, "another-user") is None
    assert client.get(f"/api/executions/plans/{execution_id}").status_code == 200


def test_concurrent_resume_claim_has_one_winner(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    execution_id = create_read_plan()
    interrupt(execution_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(f"/api/executions/plans/{execution_id}/resume"), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]


def test_completed_read_step_is_checkpointed_by_normal_execution(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    response = client.post("/api/executions/plans", json={"steps": [{"tool_name": "list_tasks_tool", "arguments": {"limit": 4}}]})
    execution_id = response.json()["plan"]["execution_id"]
    client.post(f"/api/executions/plans/{execution_id}/approve")
    executed = client.post(f"/api/executions/plans/{execution_id}/execute")
    assert executed.status_code == 200, executed.text
    checkpoints = client.get(f"/api/executions/plans/{execution_id}").json()["checkpoints"]
    assert len(checkpoints) == 1
    assert checkpoints[0]["status"] == "completed"
    assert checkpoints[0]["input_hash"]
    assert checkpoints[0]["result_hash"]


def test_tampered_checkpoint_result_is_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    execution_id = create_read_plan()
    checkpoint = begin_checkpoint(execution_id=execution_id, user_id="local-demo-user", plan_version=2,
                                  step_index=0, tool_name="list_tasks_tool", arguments={"limit": 4})
    finish_checkpoint(checkpoint_id=checkpoint["checkpoint_id"], user_id="local-demo-user",
                      status="completed", result={"step_index": 0, "tool_name": "list_tasks_tool", "success": True, "result": {"success": True}})
    interrupt(execution_id)
    with sqlite3.connect(store.DATABASE_PATH) as db:
        db.execute("UPDATE workflow_checkpoints SET result_json=? WHERE checkpoint_id=?", ('{"success":false}', checkpoint["checkpoint_id"]))
    response = client.post(f"/api/executions/plans/{execution_id}/resume")
    assert response.status_code == 409
    assert "integrity" in response.json()["detail"].lower()
