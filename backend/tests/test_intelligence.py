import json

from app.database import store
from app.services import intelligence


def test_intent_recognizes_task_email_web_calendar_and_follow_up_categories():
    assert intelligence.recognize_intent("What should I focus on today?").intent == "task.prioritize"
    assert intelligence.recognize_intent("Add DSA practice for tomorrow").requires_approval is True
    assert intelligence.recognize_intent("Show me my draft emails").intent == "email.drafts.retrieve"
    assert intelligence.recognize_intent("Bring me the latest AI news").intent == "research.current"
    assert intelligence.recognize_intent("What meetings are on my calendar?").intent == "calendar.retrieve"
    follow_up = intelligence.recognize_intent(
        "Tell me more about the second one",
        previous_capability={"type": "email_summary"},
    )
    assert follow_up.intent == "email.message.follow_up"
    assert follow_up.context_required is True
    affirmative = intelligence.recognize_intent(
        "Yes",
        previous_capability={"type": "email_summary", "email_reply_confirmation": True},
    )
    assert affirmative.intent == "email.reply.draft"


def test_intent_preserves_multilingual_task_and_email_intent():
    assert intelligence.recognize_intent("कल के लिए DSA practice जोड़ो").intent == "task.create.propose"
    assert intelligence.recognize_intent("میرے draft emails دکھاؤ").intent == "email.drafts.retrieve"


def test_outcome_memory_upserts_without_storing_full_transcript(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "intelligence-test.db")
    store.initialize_database()

    user_memory = intelligence.remember_outcome(
        user_id="user-1",
        entity="TreeHacks account verification",
        status="completed",
        source="user_confirmation",
        details={"confirmation": "explicit user statement"},
    )
    updated = intelligence.remember_outcome(
        user_id="user-1",
        entity="treehacks ACCOUNT verification",
        status="completed",
        source="system_verified",
        source_id="execution-1",
    )

    assert user_memory["source"] == "user_confirmation"
    assert updated["source"] == "system_verified"
    with store.get_connection() as connection:
        rows = connection.execute("SELECT * FROM outcome_memories").fetchall()
    assert len(rows) == 1
    assert "full transcript" not in json.dumps(dict(rows[0])).lower()


def test_user_outcome_parser_distinguishes_completed_and_still_pending(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "outcome-test.db")
    completed = intelligence.observe_user_outcome("user-1", "I already verified my TreeHacks account")
    pending = intelligence.observe_user_outcome("user-1", "I haven't verified my TreeHacks account yet")
    assert completed["status"] == "completed"
    assert completed["source"] == "user_confirmation"
    assert pending["status"] == "pending"


def test_generic_pending_question_retrieves_completed_outcomes_as_negative_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "pending-test.db")
    intelligence.remember_outcome(
        user_id="user-1", entity="TreeHacks account verification", status="completed",
        source="user_confirmation",
    )

    memories = intelligence.retrieve_relevant_memories("user-1", "What is still pending?")

    assert len(memories) == 1
    assert memories[0]["status"] == "completed"


def test_goal_preference_and_commitment_memories_are_short_structured_facts(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "facts-test.db")
    facts = intelligence.observe_user_facts(
        "user-1",
        "My goal is to finish my DSA course. I prefer short reminders. I promised to send the project outline Friday.",
    )

    assert [item["memory_type"] for item in facts] == ["goal", "preference", "commitment"]
    assert all(item["source"] == "user_confirmation" for item in facts)
    assert all(len(item["entity"]) < 180 for item in facts)


def test_task_quality_flags_duplicates_and_vague_entries_without_mutating_them():
    tasks = [
        {"description": "Research three AI agent architectures", "status": "pending"},
        {"description": "Research 3 AI agent architectures", "status": "pending"},
        {"description": "happy", "status": "pending"},
    ]
    findings = intelligence.task_quality_findings(tasks)
    assert findings["possible_duplicates"]
    assert findings["vague_tasks"] == ["happy"]
    assert len(tasks) == 3


def test_task_match_requires_a_clear_candidate():
    tasks = [
        {"id": "1", "description": "Practice DSA problems", "status": "pending"},
        {"id": "2", "description": "Prepare interview notes", "status": "pending"},
    ]
    assert intelligence.match_task(tasks, "Mark my DSA practice complete")["id"] == "1"
    assert intelligence.match_task(tasks, "Mark it complete") is None
