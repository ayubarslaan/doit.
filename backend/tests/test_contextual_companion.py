from fastapi.testclient import TestClient
import sqlite3
import json

from app.main import app
from app.api import conversations, gmail
from app.services import contextual_intelligence, suggestion_orchestration
from app.api import contextual as contextual_api


client = TestClient(app)


def install_conversation(monkeypatch, prior=None):
    messages = list(prior or [])
    conversation = {"id": "context-conversation", "user_id": "local-demo-user"}
    monkeypatch.setattr(conversations, "initialize_database", lambda: None)
    monkeypatch.setattr(conversations, "get_conversation", lambda cid, _: conversation if cid == conversation["id"] else None)
    monkeypatch.setattr(conversations, "list_conversation_messages", lambda cid, _, limit=50: list(messages) if cid == conversation["id"] else None)
    monkeypatch.setattr(conversations, "list_tasks", lambda limit=100: [])
    def add(conversation_id, user_id, role, content, metadata=None):
        item = {"id": f"m{len(messages)}", "conversation_id": conversation_id, "role": role, "content": content, "metadata": metadata or {}}
        messages.append(item)
        return item
    monkeypatch.setattr(conversations, "add_conversation_message", add)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")
    return messages


def test_email_suggestion_is_presented_in_existing_companion_conversation(monkeypatch):
    messages = []
    monkeypatch.setattr(gmail, "initialize_database", lambda: None)
    monkeypatch.setattr(gmail, "list_google_accounts", lambda _: [{"email": "me@example.com"}])
    monkeypatch.setattr(gmail, "get_gmail_message", lambda **_: {"id": "email-1", "subject": "Scholarship deadline", "snippet": "Apply by Friday"})
    monkeypatch.setattr(gmail, "get_conversation", lambda *_: {"id": "context-conversation"})
    monkeypatch.setattr(gmail, "analyze_information", lambda **_: {"id": "suggestion-1", "status": "proposed", "significance": "The deadline is Friday", "relevance": "It matches your scholarship plan", "proposed_action": "prepare the application", "approval_effect": "I would help prepare it", "related_context_records": [{"type": "plan", "text": "Scholarship application"}]})
    monkeypatch.setattr(gmail, "add_conversation_message", lambda cid, uid, role, content, metadata=None: messages.append({"id": "a1", "role": role, "content": content, "metadata": metadata}) or messages[-1])
    monkeypatch.setattr(gmail, "synthesize_speech", lambda **_: b"wav")
    monkeypatch.setattr(gmail, "record_context_event", lambda *args, **kwargs: None)
    response = client.post("/api/gmail/messages/email-1/analyze?email=me%40example.com&conversation_id=context-conversation")
    assert response.status_code == 200
    data = response.json()
    assert "deadline is Friday" in data["assistant_message"]["content"]
    assert "Scholarship application" in data["assistant_message"]["content"]
    assert data["assistant_message"]["metadata"]["contextual_suggestion"]["id"] == "suggestion-1"
    assert data["speech"]["audio_base64"]


def test_no_suggestion_is_presented_as_actionable(monkeypatch):
    monkeypatch.setattr(gmail, "initialize_database", lambda: None)
    monkeypatch.setattr(gmail, "list_google_accounts", lambda _: [{"email": "me@example.com"}])
    monkeypatch.setattr(gmail, "get_gmail_message", lambda **_: {"id": "email-2", "subject": "Newsletter"})
    monkeypatch.setattr(gmail, "get_conversation", lambda *_: {"id": "context-conversation"})
    monkeypatch.setattr(gmail, "analyze_information", lambda **_: {"id": None, "about": "A general newsletter", "status": "no_suggestion", "companion_message": "No action suggested."})
    monkeypatch.setattr(gmail, "add_conversation_message", lambda cid, uid, role, content, metadata=None: {"id": "a2", "content": content, "metadata": metadata})
    monkeypatch.setattr(gmail, "synthesize_speech", lambda **_: b"wav")
    monkeypatch.setattr(gmail, "record_context_event", lambda *args, **kwargs: None)
    response = client.post("/api/gmail/messages/email-2/analyze?email=me%40example.com&conversation_id=context-conversation")
    assert response.status_code == 200
    assert response.json()["assistant_message"]["metadata"]["contextual_suggestion"] is None


def test_follow_up_question_keeps_suggestion_evidence_in_conversation(monkeypatch):
    suggestion = {"id": "s1", "status": "proposed", "significance": "A deadline is near", "related_context_records": [{"text": "Apply for scholarship"}]}
    history = [{"role": "assistant", "content": "A deadline is near. It connects with Apply for scholarship.", "metadata": {"contextual_suggestion": suggestion}}]
    install_conversation(monkeypatch, history)
    captured = {}
    monkeypatch.setattr(conversations, "generate_conversation_response", lambda history, task_context=None, response_language=None: captured.update(history=history, language=response_language) or {"response": "It matches your scholarship plan.", "model": "mock"})
    result = client.post("/api/conversations/context-conversation/messages", json={"content": "Why is this relevant?"})
    assert result.status_code == 200
    assert any("apply for scholarship" in item["content"].lower() for item in captured["history"])
    assert result.json()["assistant_message"]["metadata"]["contextual_suggestion"]["id"] == "s1"


def test_not_now_dismisses_suggestion_in_english_hindi_and_hinglish(monkeypatch):
    cases = [("Not now", "English"), ("अभी नहीं", "Hindi"), ("abhi nahi", "Hinglish")]
    for index, (content, _) in enumerate(cases):
        suggestion = {"id": f"s{index}", "status": "proposed"}
        install_conversation(monkeypatch, [{"role": "assistant", "content": "Suggestion?", "metadata": {"contextual_suggestion": suggestion}}])
        decisions = []
        monkeypatch.setattr(conversations, "decide_suggestion", lambda sid, uid, decision: decisions.append((sid, decision)) or {"suggestion": {"status": decision}, "action_proposal": None})
        response = client.post("/api/conversations/context-conversation/messages", json={"content": content})
        assert response.status_code == 200
        assert decisions == [(f"s{index}", "dismissed")]
        assert response.json()["assistant_message"]["metadata"]["contextual_suggestion"]["status"] == "dismissed"


def test_approval_alone_never_executes_and_unsupported_action_is_honest(monkeypatch):
    monkeypatch.setattr(gmail, "initialize_database", lambda: None)
    monkeypatch.setattr(gmail, "decide_suggestion", lambda *_: {"suggestion": {"status": "approved"}, "action_proposal": {"status": "unsupported", "proposal": {"unsupported_reason": "DoIt has no authorized capability for this external action."}}})
    monkeypatch.setattr("app.execution.orchestrator.ExecutionOrchestrator.execute", lambda *args: (_ for _ in ()).throw(AssertionError("must not execute")))
    response = client.post("/api/gmail/suggestions/s1/decision", json={"status": "approved"})
    assert response.status_code == 200
    data = response.json()
    assert data["action_executed"] is False
    assert data["action_proposal"]["status"] == "unsupported"
    assert "no authorized capability" in data["action_proposal"]["proposal"]["unsupported_reason"]


def test_conflicting_duplicate_decision_returns_conflict(monkeypatch):
    monkeypatch.setattr(gmail, "initialize_database", lambda: None)
    monkeypatch.setattr(gmail, "decide_suggestion", lambda *_: (_ for _ in ()).throw(ValueError("Suggestion is already dismissed.")))
    response = client.post("/api/gmail/suggestions/s1/decision", json={"status": "approved"})
    assert response.status_code == 409


def test_suggestion_decision_is_persisted_and_idempotent(monkeypatch):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("CREATE TABLE contextual_suggestions (id TEXT PRIMARY KEY,user_id TEXT,source_type TEXT,source_id TEXT,payload_json TEXT,status TEXT,created_at TEXT,updated_at TEXT)")
    connection.execute("INSERT INTO contextual_suggestions VALUES ('s1','local-demo-user','email','e1',?,'proposed','now','now')", (json.dumps({"id": "s1"}),))
    connection.execute("INSERT INTO contextual_suggestions VALUES ('s2','local-demo-user','email','e2',?,'proposed','now','now')", (json.dumps({"id": "s2"}),))
    monkeypatch.setattr(contextual_intelligence, "get_connection", lambda: connection)
    monkeypatch.setattr(contextual_intelligence, "record_context_event", lambda *args, **kwargs: None)
    first = contextual_intelligence.resolve_suggestion("s1", "local-demo-user", "approved")
    second = contextual_intelligence.resolve_suggestion("s1", "local-demo-user", "approved")
    assert first["decision_changed"] is True
    assert first["status"] == "approved"
    assert second["decision_changed"] is False
    assert contextual_intelligence.get_suggestion_status("s1", "local-demo-user") == "approved"
    dismissed = contextual_intelligence.resolve_suggestion("s2", "local-demo-user", "dismissed")
    assert dismissed["decision_changed"] is True
    assert contextual_intelligence.get_suggestion_status("s2", "local-demo-user") == "dismissed"


def test_orchestration_routes_to_real_task_capability_and_separates_authorization(monkeypatch):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("CREATE TABLE contextual_suggestions (id TEXT PRIMARY KEY,user_id TEXT,source_type TEXT,source_id TEXT,payload_json TEXT,status TEXT,created_at TEXT,updated_at TEXT)")
    connection.execute("CREATE TABLE contextual_action_proposals (id TEXT PRIMARY KEY,user_id TEXT,suggestion_id TEXT UNIQUE,source_type TEXT,source_id TEXT,domain TEXT,capability_id TEXT,status TEXT,proposal_json TEXT,created_at TEXT,updated_at TEXT)")
    connection.execute("CREATE TABLE contextual_events (id TEXT PRIMARY KEY,user_id TEXT,suggestion_id TEXT,event_type TEXT,details_json TEXT,created_at TEXT)")
    payload = {"proposed_action": "Create a task to review the scholarship application", "related_context_records": [{"type": "plan", "id": "quest-1"}]}
    connection.execute("INSERT INTO contextual_suggestions VALUES ('s-task','local-demo-user','email','mail-1',?,'proposed','now','now')", (json.dumps(payload),))
    monkeypatch.setattr(contextual_intelligence, "get_connection", lambda: connection)
    monkeypatch.setattr(suggestion_orchestration, "get_connection", lambda: connection)
    result = suggestion_orchestration.decide_suggestion("s-task", "local-demo-user", "approved")
    proposal = result["action_proposal"]
    assert proposal["domain"] == "tasks"
    assert proposal["capability_id"] == "task.create"
    assert proposal["status"] == "proposed"
    assert proposal["proposal"]["source"] == {"type": "email", "id": "mail-1"}
    assert proposal["proposal"]["related_context"][0]["id"] == "quest-1"
    assert proposal["proposal"]["execution_status"] == "not_started"
    authorized = suggestion_orchestration.authorize_action_proposal(proposal["id"], "local-demo-user")
    assert authorized["status"] == "authorized"
    assert authorized["proposal"]["execution_status"] == "not_started"


def test_orchestration_requests_missing_reminder_details_and_does_not_route_research_to_fake_tool(monkeypatch):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("CREATE TABLE contextual_suggestions (id TEXT PRIMARY KEY,user_id TEXT,source_type TEXT,source_id TEXT,payload_json TEXT,status TEXT,created_at TEXT,updated_at TEXT)")
    connection.execute("CREATE TABLE contextual_action_proposals (id TEXT PRIMARY KEY,user_id TEXT,suggestion_id TEXT UNIQUE,source_type TEXT,source_id TEXT,domain TEXT,capability_id TEXT,status TEXT,proposal_json TEXT,created_at TEXT,updated_at TEXT)")
    connection.execute("CREATE TABLE contextual_events (id TEXT PRIMARY KEY,user_id TEXT,suggestion_id TEXT,event_type TEXT,details_json TEXT,created_at TEXT)")
    for sid, action in (("s-remind", "Remind me to review the scholarship application"), ("s-research", "Research scholarship options")):
        connection.execute("INSERT INTO contextual_suggestions VALUES (?,?,?,NULL,?,'approved','now','now')", (sid, "local-demo-user", "email", json.dumps({"proposed_action": action})))
    monkeypatch.setattr(contextual_intelligence, "get_connection", lambda: connection)
    monkeypatch.setattr(suggestion_orchestration, "get_connection", lambda: connection)
    reminder = suggestion_orchestration.route_suggestion("s-remind", "local-demo-user")
    assert reminder["capability_id"] == "reminder.create"
    assert reminder["status"] == "needs_clarification"
    assert reminder["proposal"]["required_clarification"]
    clarified = suggestion_orchestration.submit_clarification(reminder["id"], "local-demo-user", {"scheduled_at": "2027-01-02T09:00:00+05:30"})
    assert clarified["status"] == "proposed"
    assert clarified["proposal"]["arguments"]["scheduled_at"] == "2027-01-02T09:00:00+05:30"
    research = suggestion_orchestration.route_suggestion("s-research", "local-demo-user")
    assert research["capability_id"] == "research.propose"
    assert research["status"] == "unsupported"
    assert research["capability"]["implemented"] is False


def test_action_authorization_endpoint_requires_a_supported_proposal(monkeypatch):
    monkeypatch.setattr(contextual_api, "initialize_database", lambda: None)
    monkeypatch.setattr(contextual_api, "authorize_action_proposal", lambda *_: (_ for _ in ()).throw(ValueError("Only a complete, supported proposal can receive action authorization.")))
    response = client.post("/api/contextual/action-proposals/p1/authorize")
    assert response.status_code == 409
