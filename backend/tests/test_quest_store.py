import pytest

from app.database import store


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()


def create_proposal(conversation_id="conversation-quest"):
    store.create_conversation("local-demo-user")
    conversation = store.get_connection()
    with conversation:
        conversation.execute(
            "UPDATE conversations SET id = ? WHERE user_id = ?",
            (conversation_id, "local-demo-user"),
        )
    return store.add_conversation_message(
        conversation_id=conversation_id,
        user_id="local-demo-user",
        role="assistant",
        content="Please review this quest.",
        metadata={"quest_proposal": {
            "id": "proposal-quest", "title": "Learn Spanish",
            "objective": "learn Spanish", "steps": ["Practice"],
            "priority": "medium", "due_at": None,
            "suggested_xp": 20, "status": "proposed",
        }},
    )


def test_approved_quest_creates_task_and_persists_reviewed_values(isolated_db):
    create_proposal()
    quest = store.approve_quest(
        conversation_id="conversation-quest",
        proposal_id="proposal-quest",
        title="Practice Spanish",
        objective="learn Spanish",
        steps=["Practice for 30 minutes"],
        priority="high",
        due_at=None,
        suggested_xp=25,
    )
    task = store.get_task(quest["task_id"])
    message = store.list_conversation_messages("conversation-quest", "local-demo-user")[0]
    assert task["description"] == "learn Spanish"
    assert task["priority"] == "high"
    assert message["metadata"]["quest_proposal"]["status"] == "approved"
    assert message["metadata"]["quest_proposal"]["steps"] == ["Practice for 30 minutes"]

    repeated = store.approve_quest(
        conversation_id="conversation-quest", proposal_id="proposal-quest",
        title="Practice Spanish", objective="learn Spanish", steps=["Practice"],
        priority="medium", due_at=None, suggested_xp=20,
    )
    assert repeated["id"] == quest["id"]
    assert repeated["already_approved"] is True
    assert len(store.list_tasks()) == 1


def test_dismissed_proposal_is_persisted_without_creating_a_task(isolated_db):
    create_proposal()
    assert store.dismiss_quest_proposal("conversation-quest", "proposal-quest")
    assert not store.dismiss_quest_proposal("conversation-quest", "proposal-quest")
    message = store.list_conversation_messages("conversation-quest", "local-demo-user")[0]
    assert message["metadata"]["quest_proposal"]["status"] == "dismissed"
    assert store.list_tasks() == []


def test_approved_journey_task_counts_include_only_verified_completion(isolated_db):
    create_proposal()
    quest = store.approve_quest(
        conversation_id="conversation-quest", proposal_id="proposal-quest",
        title="Practice Spanish", objective="learn Spanish", steps=["Practice"],
        priority="medium", due_at=None, suggested_xp=0,
    )
    assert store.task_progress_counts("local-demo-user") == {
        "completed": 0, "remaining": 1, "in_progress": 0,
    }
    store.update_task_status(quest["task_id"], "in_progress")
    assert store.task_progress_counts("local-demo-user")["in_progress"] == 1
    assert store.save_verified_task_execution(
        quest["task_id"], {"steps": []}, {"status": "completed"}
    )
    assert not store.save_verified_task_execution(
        quest["task_id"], {"steps": []}, {"status": "completed"}
    )
    counts = store.task_progress_counts("local-demo-user")
    assert counts == {"completed": 1, "remaining": 0, "in_progress": 0}
    visible = store.list_approved_journey_tasks("local-demo-user")
    assert visible[0]["status"] == "completed"
