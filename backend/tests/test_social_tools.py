import pytest

from app.database import store
from app.tools import social_tools


@pytest.fixture
def social_data(tmp_path, monkeypatch):
    """Create isolated SQLite data for each test."""

    db_path = tmp_path / "social_test.db"

    monkeypatch.setattr(store, "DATABASE_PATH", db_path)
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)

    # Ensure social_tools uses the patched database functions.
    monkeypatch.setattr(
        social_tools,
        "initialize_database",
        store.initialize_database,
    )
    monkeypatch.setattr(
        social_tools,
        "get_social_conversation",
        store.get_social_conversation,
    )
    monkeypatch.setattr(
        social_tools,
        "get_social_draft",
        store.get_social_draft,
    )
    monkeypatch.setattr(
        social_tools,
        "list_social_drafts",
        store.list_social_drafts,
    )
    monkeypatch.setattr(
        social_tools,
        "update_social_draft",
        store.update_social_draft,
    )

    store.initialize_database()

    conversation = store.create_social_conversation(
        user_id="user-1"
    )

    draft = store.create_social_draft(
        conversation_id=conversation["id"],
        platform="instagram",
        topic="AI",
        content="Original social draft.",
    )

    return {
        "conversation": conversation,
        "draft": draft,
    }


def test_list_social_drafts_requires_conversation_ownership(social_data):
    result = social_tools.list_social_drafts_tool(
        user_id="user-2",
        conversation_id=social_data["conversation"]["id"],
    )

    assert result["success"] is False
    assert result["error"] == "Conversation not found."


def test_list_social_drafts_returns_owned_drafts(social_data):
    result = social_tools.list_social_drafts_tool(
        user_id="user-1",
        conversation_id=social_data["conversation"]["id"],
    )

    assert result["success"] is True
    assert result["count"] == 1
    assert result["drafts"][0]["content"] == "Original social draft."


def test_evaluate_social_draft_rejects_other_users(social_data):
    result = social_tools.evaluate_social_draft_tool(
        user_id="user-2",
        draft_id=social_data["draft"]["id"],
    )

    assert result["success"] is False
    assert result["error"] == "Draft not found."


def test_edit_social_draft_rejects_other_users(social_data):
    result = social_tools.edit_social_draft_tool(
        user_id="user-2",
        draft_id=social_data["draft"]["id"],
        content="Unauthorized modification.",
    )

    assert result["success"] is False
    assert result["error"] == "Draft not found."

    unchanged = store.get_social_draft(
        social_data["draft"]["id"]
    )

    assert unchanged["content"] == "Original social draft."


@pytest.mark.parametrize("content", ["", "   "])
def test_edit_social_draft_rejects_empty_content(social_data, content):
    result = social_tools.edit_social_draft_tool(
        user_id="user-1",
        draft_id=social_data["draft"]["id"],
        content=content,
    )

    assert result["success"] is False
    assert "empty" in result["error"].lower()


def test_edit_social_draft_rejects_excessive_content(social_data):
    result = social_tools.edit_social_draft_tool(
        user_id="user-1",
        draft_id=social_data["draft"]["id"],
        content="a" * 12001,
    )

    assert result["success"] is False
    assert "long" in result["error"].lower()


def test_edit_social_draft_updates_owned_draft(social_data):
    result = social_tools.edit_social_draft_tool(
        user_id="user-1",
        draft_id=social_data["draft"]["id"],
        content="Updated social draft.",
    )

    assert result["success"] is True
    assert result["draft"]["content"] == "Updated social draft."
    assert result["evaluation"]["passed"] is True

    persisted = store.get_social_draft(
        social_data["draft"]["id"]
    )

    assert persisted["content"] == "Updated social draft."


def test_evaluate_social_draft_does_not_modify_content(social_data):
    result = social_tools.evaluate_social_draft_tool(
        user_id="user-1",
        draft_id=social_data["draft"]["id"],
    )

    assert result["success"] is True
    assert result["evaluation"]["status"] == "needs_review"

    persisted = store.get_social_draft(
        social_data["draft"]["id"]
    )

    assert persisted["content"] == "Original social draft."


def test_evaluate_social_draft_detects_personal_information(social_data):
    # Use the real deterministic evaluator.
    store.update_social_draft(
        draft_id=social_data["draft"]["id"],
        content="Contact me at person@example.com",
    )

    result = social_tools.evaluate_social_draft_tool(
        user_id="user-1",
        draft_id=social_data["draft"]["id"],
    )

    assert result["success"] is True
    assert result["evaluation"]["passed"] is False
    assert any(
        "email address" in warning.lower()
        for warning in result["evaluation"]["warnings"]
    )
