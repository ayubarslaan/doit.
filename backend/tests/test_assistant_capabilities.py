from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from app.api import assistant
from app.database import store
from app.main import app
from app.services import assistant_capabilities as capabilities

client = TestClient(app)


def test_email_summary_uses_connected_gmail_and_returns_only_summary(monkeypatch):
    monkeypatch.setattr(capabilities, "list_google_accounts", lambda _: [{"email": "user@example.com"}])
    monkeypatch.setattr(capabilities, "retrieve_relevant_memories", lambda *args, **kwargs: [])
    captured = {}
    monkeypatch.setattr(capabilities, "list_gmail_messages", lambda **kwargs: captured.update(kwargs) or [
        {"id": "e1", "subject": "Interview", "sender": "recruiter@example.com", "date": "today", "body": "Please confirm Friday."}
    ])
    monkeypatch.setattr(capabilities, "_complete", lambda messages, **_: "Please confirm the Friday interview.")

    result = capabilities.handle_capability_request(
        message="Summarize important unread emails",
        response_language="English",
    )

    assert captured["query"] == "is:unread is:important"
    assert "Friday interview" in result["content"]
    assert result["capability"]["messages"][0]["id"] == "e1"
    assert "body" not in result["capability"]["messages"][0]


def test_email_category_uses_explicit_outcome_memory_to_avoid_repeat(monkeypatch):
    monkeypatch.setattr(capabilities, "retrieve_relevant_memories", lambda *args, **kwargs: [
        {"entity": "verified TreeHacks account", "status": "completed", "source": "user_confirmation"}
    ])

    category = capabilities._email_category(
        {"subject": "TreeHacks account verification", "snippet": "Verify your account"},
        "local-demo-user",
    )

    assert category == "Already handled"


def test_draft_retrieval_queries_only_saved_drafts(monkeypatch):
    monkeypatch.setattr(capabilities, "list_google_accounts", lambda _: [{"email": "user@example.com"}])
    captured = {}
    monkeypatch.setattr(capabilities, "list_gmail_messages", lambda **kwargs: captured.update(kwargs) or [
        {"id": "draft-1", "subject": "Follow-up", "sender": "user@example.com", "snippet": "Draft content"}
    ])

    result = capabilities.handle_capability_request(
        message="Show me my draft emails",
        response_language="English",
    )

    assert captured["query"] == "in:drafts"
    assert result["capability"]["folder"] == "drafts"
    assert result["capability"]["messages"][0]["category"] == "Draft"
    assert result["capability"]["messages"][0]["id"] == "draft-1"


def test_email_second_reference_resolves_the_second_message(monkeypatch):
    monkeypatch.setattr(capabilities, "list_google_accounts", lambda _: [{"email": "user@example.com"}])
    monkeypatch.setattr(capabilities, "get_gmail_message", lambda email, message_id: {
        "id": message_id, "subject": "Second opportunity", "sender": "team@example.com",
        "date": "today", "body": "The role is in Boston.", "snippet": "Role details",
    })
    monkeypatch.setattr(capabilities, "_summarize_emails", lambda messages, language: f"Summary of {messages[0]['subject']}")
    monkeypatch.setattr(capabilities, "retrieve_relevant_memories", lambda *args, **kwargs: [])

    result = capabilities.handle_capability_request(
        message="Tell me more about the second one",
        response_language="English",
        previous_capability={"type": "email_summary", "messages": [{"id": "first"}, {"id": "second"}]},
    )

    assert result["content"] == "Summary of Second opportunity"
    assert result["capability"]["messages"][0]["id"] == "second"


def test_email_draft_and_revision_never_send(monkeypatch):
    monkeypatch.setattr(capabilities, "list_google_accounts", lambda _: [{"email": "user@example.com"}])
    drafts = []
    monkeypatch.setattr(capabilities, "generate_email_draft", lambda **kwargs: drafts.append(kwargs) or {"draft": "Revised email body"})

    initial = capabilities.handle_capability_request(
        message="Write an email requesting an extension",
        response_language="Hindi",
    )
    revised = capabilities.handle_capability_request(
        message="Make this email more professional",
        response_language="Hindi",
        previous_capability=initial["capability"],
    )

    assert initial["capability"]["sent"] is False
    assert revised["capability"]["sent"] is False
    assert drafts[0]["response_language"] == "Hindi"
    assert "Current draft" in drafts[1]["instruction"]


def test_reply_uses_previous_email_context(monkeypatch):
    monkeypatch.setattr(capabilities, "list_google_accounts", lambda _: [{"email": "user@example.com"}])
    monkeypatch.setattr(capabilities, "list_gmail_messages", lambda **_: [])
    original = {"id": "email-1", "sender": "Riya", "subject": "Project date", "body": "Can we meet Friday?"}
    monkeypatch.setattr(capabilities, "get_gmail_message", lambda email, message_id: original)
    generated = []
    monkeypatch.setattr(capabilities, "generate_email_reply", lambda **kwargs: generated.append(kwargs) or {"draft": "Friday works."})

    result = capabilities.handle_capability_request(
        message="Draft a reply to this email",
        response_language="English",
        previous_capability={"type": "email_summary", "messages": [{"id": "email-1"}]},
    )

    assert generated[0]["email_body"] == "Can we meet Friday?"
    assert result["capability"]["message_id"] == "email-1"
    assert result["capability"]["sent"] is False


def test_social_drafts_are_platform_specific_and_never_published(monkeypatch):
    generated = []
    monkeypatch.setattr(capabilities, "generate_social_post", lambda **kwargs: generated.append(kwargs) or {"draft": f"{kwargs['platform']} draft"})
    monkeypatch.setattr(capabilities, "create_social_conversation", lambda *_: {"id": "social-c1"})
    monkeypatch.setattr(capabilities, "create_social_draft", lambda conversation_id, platform, topic, content, evaluation=None, **_: {"id": platform, "conversation_id": conversation_id, "platform": platform, "topic": topic, "content": content})
    monkeypatch.setattr(capabilities, "evaluate_social_draft", lambda **_: {"status": "needs_review"})

    result = capabilities.handle_capability_request(
        message="Create an Instagram post about my hackathon experience and a Threads post too",
        response_language="Hinglish",
    )

    assert [item["platform"] for item in generated] == ["instagram", "threads"]
    assert all("Hinglish" in item["instruction"] for item in generated)
    assert result["capability"]["published"] is False
    assert len(result["capability"]["drafts"]) == 2


def test_youtube_url_validation_and_metadata_only_boundary(monkeypatch):
    assert capabilities._youtube_video_id("https://youtu.be/abcdefghijk") == "abcdefghijk"
    assert capabilities._youtube_video_id("https://youtube.com.evil.invalid/watch?v=abcdefghijk") is None
    monkeypatch.setattr(capabilities.httpx, "get", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None,
        json=lambda: {"title": "A public title", "author_name": "Creator"},
    ))

    result = capabilities.handle_capability_request(
        message="Break down this YouTube video https://youtu.be/abcdefghijk",
        response_language="English",
    )

    assert result["capability"]["status"] == "transcript_unavailable"
    assert "A public title" in result["content"]
    assert "haven’t watched" in result["content"]
    assert "transcript" in result["content"].lower()


def test_youtube_breakdown_and_followup_use_only_supplied_transcript(monkeypatch):
    prompts = []
    monkeypatch.setattr(capabilities.httpx, "get", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None,
        json=lambda: {"title": "Video", "author_name": "Creator"},
    ))
    monkeypatch.setattr(capabilities, "_complete", lambda messages, **_: prompts.append(messages) or "Transcript-based breakdown")
    result = capabilities.handle_capability_request(
        message="Summarize this video https://youtube.com/watch?v=abcdefghijk",
        response_language="Hinglish",
        transcript="00:10 Main concept is spaced practice.",
    )
    followup = capabilities.handle_capability_request(
        message="Explain the main concept simply",
        response_language="Hindi",
        previous_capability=result["capability"],
    )

    assert result["capability"]["status"] == "complete"
    assert result["capability"]["transcript"].startswith("00:10")
    assert followup["content"] == "Transcript-based breakdown"
    assert "00:10 Main concept" in prompts[0][1]["content"]


def test_assistant_capability_request_id_prevents_duplicate_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "capability.sqlite3")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()
    conversation = store.create_conversation("local-demo-user")
    calls = []
    monkeypatch.setattr(assistant, "handle_capability_request", lambda **_: calls.append(1) or {
        "content": "Draft created.", "capability": {"type": "email_draft", "draft": "Hello", "sent": False}
    })
    monkeypatch.setattr(assistant, "synthesize_speech", lambda *args: b"wav")
    request = {
        "conversation_id": conversation["id"],
        "request_id": "9de21234-4669-4eab-8d32-7e8a2be3e188",
        "content": "Write an email requesting an extension",
    }

    first = client.post("/api/assistant/message", json=request)
    second = client.post("/api/assistant/message", json=request)

    assert first.status_code == second.status_code == 200
    assert len(calls) == 1
    assert len(store.list_conversation_messages(conversation["id"], "local-demo-user")) == 2


def test_tts_and_email_failures_return_sanitized_text(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "failure.sqlite3")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()
    conversation = store.create_conversation("local-demo-user")
    monkeypatch.setattr(assistant, "handle_capability_request", lambda **_: {
        "content": "Readable text remains available.", "capability": {"type": "email_summary"}
    })
    monkeypatch.setattr(assistant, "synthesize_speech", lambda *args: (_ for _ in ()).throw(RuntimeError("private provider body")))

    response = client.post("/api/assistant/message", json={
        "conversation_id": conversation["id"],
        "request_id": "9de21234-4669-4eab-8d32-7e8a2be3e189",
        "content": "Check my latest emails",
    })

    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == "Readable text remains available."
    assert response.json()["speech"]["error"] == "Spoken audio is temporarily unavailable."
    assert "private provider body" not in response.text
