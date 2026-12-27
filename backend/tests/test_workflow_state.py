from app.database import store
from app.agent.workflow_state import create_workflow, get_workflow, list_workflow_events, transition_workflow


def test_workflow_state_persists_approval_execution_and_evaluation(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "workflow.db")
    workflow = create_workflow(execution_id="exec-1", user_id="user-1",
                               steps=[{"tool_name": "create_task_tool", "arguments": {"description": "Prepare"}}],
                               conversation_id="conv-1", user_request="Prepare task",
                               detected_intent="task.create.propose", context={"source": "conversation"})
    assert workflow["execution_status"] == "waiting_for_approval"
    transition_workflow("exec-1", "user-1", node="approval_checkpoint", status="approved", approval_status="approved", execution_status="ready")
    transition_workflow("exec-1", "user-1", node="verify", status="completed", execution_status="completed",
                        results=[{"success": True}], evaluation={"passed": True}, verification_status="passed")
    saved = get_workflow("exec-1", "user-1")
    assert saved["context"] == {"source": "conversation"}
    assert saved["selected_tools"] == ["create_task_tool"]
    assert saved["approval_status"] == "approved"
    assert saved["results"] == [{"success": True}]
    assert saved["verification_status"] == "passed"
    assert [event["node"] for event in list_workflow_events("exec-1", "user-1")] == ["plan", "approval_checkpoint", "verify"]


def test_workflow_state_is_user_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "workflow.db")
    create_workflow(execution_id="private-exec", user_id="owner", steps=[{"tool_name": "list_tasks_tool", "arguments": {}}])
    assert get_workflow("private-exec", "other") is None
    assert list_workflow_events("private-exec", "other") == []
