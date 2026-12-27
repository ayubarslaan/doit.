from datetime import datetime, timedelta, timezone

import pytest

from app.tools import task_tools
from app.tools import reminder_tools
from app.tools import email_tools
from app.tools import registry


# -------------------------
# Task tool tests
# -------------------------

def test_create_task_rejects_empty_description():
    result = task_tools.create_task_tool("   ")

    assert result["success"] is False
    assert "empty" in result["error"].lower()


def test_create_task_rejects_long_description():
    result = task_tools.create_task_tool("a" * 2001)

    assert result["success"] is False
    assert "long" in result["error"].lower()


def test_list_tasks_rejects_invalid_limit():
    result = task_tools.list_tasks_tool(limit=101)

    assert result["success"] is False


def test_task_tool_preserves_hindi_and_code_mixed_descriptions(monkeypatch):
    saved = []
    monkeypatch.setattr(task_tools, "initialize_database", lambda: None)
    monkeypatch.setattr(
        task_tools,
        "create_task",
        lambda description, due_at=None, priority="medium": (
            saved.append((description, due_at, priority)) or {"description": description}
        ),
    )

    result = task_tools.create_task_tool("कल assignment पूरा करना है", priority="high")

    assert result["success"] is True
    assert saved == [("कल assignment पूरा करना है", None, "high")]


# -------------------------
# Reminder tool tests
# -------------------------

def test_create_reminder_rejects_empty_title():
    result = reminder_tools.create_reminder_tool(
        title=" ",
        scheduled_at="2027-01-01T10:00:00+05:30",
    )

    assert result["success"] is False
    assert "title" in result["error"].lower()


def test_create_reminder_rejects_invalid_datetime():
    result = reminder_tools.create_reminder_tool(
        title="Study",
        scheduled_at="invalid-date",
    )

    assert result["success"] is False


def test_create_reminder_requires_timezone():
    result = reminder_tools.create_reminder_tool(
        title="Study",
        scheduled_at="2027-01-01T10:00:00",
    )

    assert result["success"] is False
    assert "timezone" in result["error"].lower()


def test_reminder_tool_preserves_urdu_title_and_datetime(monkeypatch):
    reminder = {"id": "r1", "title": "کل دوا لینے کی یاد دہانی"}
    saved = []
    monkeypatch.setattr(
        reminder_tools,
        "create_reminder",
        lambda **kwargs: saved.append(kwargs) or reminder,
    )
    monkeypatch.setattr(
        type(reminder_tools.scheduler),
        "running",
        property(lambda _: False),
    )
    scheduled_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    result = reminder_tools.create_reminder_tool(
        title="کل دوا لینے کی یاد دہانی",
        scheduled_at=scheduled_at,
    )

    assert result["success"] is True
    assert saved[0]["title"] == "کل دوا لینے کی یاد دہانی"
    assert saved[0]["scheduled_at"] == scheduled_at


# -------------------------
# Email tool tests
# -------------------------

def test_list_emails_rejects_invalid_result_limit():
    result = email_tools.list_emails_tool(
        email="user@example.com",
        max_results=100,
    )

    assert result["success"] is False


def test_email_tool_rejects_unconnected_account(monkeypatch):
    monkeypatch.setattr(
        email_tools,
        "_verify_connected_account",
        lambda email: False,
    )

    result = email_tools.get_email_tool(
        email="user@example.com",
        message_id="message-123",
    )

    assert result["success"] is False
    assert "not connected" in result["error"].lower()


# -------------------------
# Registry tests
# -------------------------

def test_application_registry_exposes_expected_tools():
    tools = registry.get_application_tools()

    assert len(tools) == 14

    names = {tool.__name__ for tool in tools}

    assert "create_task_tool" in names
    assert "create_reminder_tool" in names
    assert "create_social_content" in names
    assert "list_emails_tool" in names
    
