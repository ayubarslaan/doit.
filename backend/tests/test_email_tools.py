from app.tools import email_tools


def test_list_emails_rejects_invalid_result_limit():
    result = email_tools.list_emails_tool(
        email="user@example.com",
        max_results=100,
    )

    assert result["success"] is False
    assert "between 1 and 20" in result["error"]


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


def test_list_emails_returns_connected_account_messages(monkeypatch):
    expected_messages = [
        {"id": "message-1", "subject": "Project update"},
        {"id": "message-2", "subject": "Meeting"},
    ]

    monkeypatch.setattr(
        email_tools,
        "_verify_connected_account",
        lambda email: True,
    )

    monkeypatch.setattr(
        email_tools,
        "list_gmail_messages",
        lambda **kwargs: expected_messages,
    )

    result = email_tools.list_emails_tool(
        email="user@example.com",
        max_results=5,
        query="is:unread",
    )

    assert result["success"] is True
    assert result["messages"] == expected_messages
    assert result["count"] == 2


def test_get_email_returns_requested_message(monkeypatch):
    expected_message = {
        "id": "message-123",
        "sender": "sender@example.com",
        "subject": "Project update",
        "body": "Here is the latest update.",
    }

    monkeypatch.setattr(
        email_tools,
        "_verify_connected_account",
        lambda email: True,
    )

    monkeypatch.setattr(
        email_tools,
        "get_gmail_message",
        lambda **kwargs: expected_message,
    )

    result = email_tools.get_email_tool(
        email="user@example.com",
        message_id="message-123",
    )

    assert result["success"] is True
    assert result["message"] == expected_message


def test_draft_reply_does_not_send_or_save_to_gmail(monkeypatch):
    original_message = {
        "id": "message-123",
        "sender": "sender@example.com",
        "subject": "Project update",
        "body": "Can you share the latest progress?",
    }

    generated_reply = {
        "draft": "The project is progressing well.",
        "model": "sarvam-105b",
    }

    monkeypatch.setattr(
        email_tools,
        "_verify_connected_account",
        lambda email: True,
    )

    monkeypatch.setattr(
        email_tools,
        "get_gmail_message",
        lambda **kwargs: original_message,
    )

    monkeypatch.setattr(
        email_tools,
        "generate_email_reply",
        lambda **kwargs: generated_reply,
    )

    result = email_tools.draft_email_reply_tool(
        email="user@example.com",
        message_id="message-123",
        instruction="Keep it concise.",
        tone="professional",
    )

    assert result["success"] is True
    assert result["draft"] == generated_reply["draft"]
    assert result["model"] == "sarvam-105b"
    assert result["saved_to_gmail"] is False
    assert result["sent"] is False
    