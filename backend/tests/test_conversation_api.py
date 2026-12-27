import base64

import httpx
from fastapi.testclient import TestClient

from app.api import conversations
from app.main import app


client = TestClient(app)


def install_conversation_fakes(monkeypatch, tasks=None, initial_messages=None):
    messages = list(initial_messages or [])
    conversation = {"id": "conversation-test", "user_id": "local-demo-user"}

    monkeypatch.setattr(conversations, "initialize_database", lambda: None)
    monkeypatch.setattr(conversations, "create_conversation", lambda _: conversation)
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        lambda conversation_id, _: conversation
        if conversation_id == conversation["id"] else None,
    )
    monkeypatch.setattr(
        conversations,
        "list_conversation_messages",
        lambda conversation_id, _, limit=50: list(messages)
        if conversation_id == conversation["id"] else None,
    )
    monkeypatch.setattr(conversations, "list_tasks", lambda limit=100: list(tasks or []))
    monkeypatch.setattr(conversations, "observe_user_outcome", lambda *args, **kwargs: None)
    monkeypatch.setattr(conversations, "observe_user_facts", lambda *args, **kwargs: [])
    monkeypatch.setattr(conversations, "retrieve_relevant_memories", lambda *args, **kwargs: [])

    def add_message(conversation_id, user_id, role, content, metadata=None):
        item = {
            "id": f"message-{len(messages) + 1}",
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
        }
        messages.append(item)
        return item

    monkeypatch.setattr(conversations, "add_conversation_message", add_message)
    return messages


def test_task_list_message_retrieves_and_speaks_actual_tasks(monkeypatch):
    install_conversation_fakes(
        monkeypatch,
        tasks=[
            {
                "description": "Finish the launch checklist",
                "status": "pending",
                "priority": "high",
                "due_at": "2026-12-26T10:00:00+00:00",
            }
        ],
    )
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"fake-wav")

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "What's on my list?", "language_code": "hi-IN"},
    )

    assert response.status_code == 200
    data = response.json()
    assert "Finish the launch checklist" in data["assistant_message"]["content"]
    assert data["speech"]["language_code"] == "en-IN"
    assert base64.b64decode(data["speech"]["audio_base64"]) == b"fake-wav"
    assert data["speech"]["error"] is None


def test_empty_task_list_response_does_not_claim_without_read(monkeypatch):
    install_conversation_fakes(monkeypatch, tasks=[])
    task_reads = []
    monkeypatch.setattr(
        conversations,
        "list_tasks",
        lambda limit=100: task_reads.append(limit) or [],
    )
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "What's on my list?"},
    )

    assert response.status_code == 200
    assert task_reads == [100]
    assert "no pending or in-progress tasks" in response.json()["assistant_message"]["content"]


def test_answer_to_task_follow_up_reuses_context(monkeypatch):
    messages = install_conversation_fakes(
        monkeypatch,
        tasks=[
            {"description": "Prepare slides", "status": "pending", "priority": "medium"}
        ],
        initial_messages=[
            {
                "role": "assistant",
                "content": "Which deadline or goal should I prioritize today?",
                "metadata": {"context_type": "task_list", "awaiting_follow_up": True},
            }
        ],
    )
    captured = {}

    def generate(history, task_context=None, response_language=None):
        captured["history"] = history
        captured["task_context"] = task_context
        captured["response_language"] = response_language
        return {"response": "I’ll put the slides first for your presentation goal.", "model": "mock"}

    monkeypatch.setattr(conversations, "generate_conversation_response", generate)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "The presentation is tomorrow."},
    )

    assert response.status_code == 200
    assert len(messages) == 3
    assert captured["task_context"][0]["description"] == "Prepare slides"
    assert captured["history"][-1]["content"] == "The presentation is tomorrow."
    assert captured["response_language"] == "English"


def test_tts_failure_preserves_text_response(monkeypatch):
    install_conversation_fakes(monkeypatch)
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda history, task_context=None, response_language=None: {
            "response": "I can help you plan that.",
            "model": "mock",
        },
    )

    def fail_speech(**_):
        raise httpx.ReadTimeout("read operation timed out")

    monkeypatch.setattr(conversations, "synthesize_speech", fail_speech)
    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "Help me plan my week."},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["assistant_message"]["content"] == "I can help you plan that."
    assert data["speech"]["audio_base64"] is None
    assert data["speech"]["error"] == "Spoken audio is temporarily unavailable."


def test_general_conversation_preserves_history_and_uses_response_language_for_speech(monkeypatch):
    messages = install_conversation_fakes(monkeypatch)
    generation_calls = []
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda history, task_context=None, response_language=None: (
            generation_calls.append((history, response_language)) or {
                "response": "Bilkul, main madad karunga.",
                "model": "mock",
            }
        ),
    )
    speech_calls = []
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **kwargs: speech_calls.append(kwargs) or b"wav",
    )

    first = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "Mujhe kal ke liye plan banana hai", "language_code": "hi-IN"},
    )

    assert first.status_code == 200
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert generation_calls[0][1] == "Hinglish"
    assert speech_calls[0]["language_code"] == "hi-IN"


def test_latest_english_message_beats_hindi_history_and_voice_metadata(monkeypatch):
    history = [
        {"role": "user", "content": "मुझे मदद चाहिए"},
        {"role": "assistant", "content": "मैं मदद करूँगा।"},
    ]
    messages = install_conversation_fakes(monkeypatch, initial_messages=history)
    captured = {}
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda full_history, task_context=None, response_language=None: (
            captured.update(history=full_history, language=response_language) or {
                "response": "Here is the update.", "model": "mock"
            }
        ),
    )
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "What's today's news?", "language_code": "hi-IN"},
    )

    assert response.status_code == 200
    assert captured["language"] == "English"
    assert captured["history"][:2] == history
    assert captured["history"][-1]["content"] == "What's today's news?"
    assert [message["role"] for message in messages] == [
        "user", "assistant", "user", "assistant"
    ]


def test_explicit_response_language_overrides_latest_message_language(monkeypatch):
    install_conversation_fakes(monkeypatch)
    captured = {}
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda history, task_context=None, response_language=None: (
            captured.update(language=response_language) or {
                "response": "I will answer in English.", "model": "mock"
            }
        ),
    )
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "आज की खबर बताओ, please reply in English."},
    )

    assert response.status_code == 200
    assert captured["language"] == "English"


def test_hindi_voice_transcript_selects_hindi_despite_english_metadata(monkeypatch):
    install_conversation_fakes(monkeypatch)
    captured = {}
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda history, task_context=None, response_language=None: (
            captured.update(language=response_language) or {
                "response": "आपकी मदद करता हूँ।", "model": "mock"
            }
        ),
    )
    speech_calls = []
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **kwargs: speech_calls.append(kwargs) or b"wav",
    )

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "आज की खबर बताओ", "language_code": "en-IN"},
    )

    assert response.status_code == 200
    assert captured["language"] == "Hindi"
    assert speech_calls[0]["language_code"] == "hi-IN"


def test_conversation_language_context_updates_when_user_switches_languages(monkeypatch):
    messages = install_conversation_fakes(monkeypatch)
    generated_languages = []
    spoken_languages = []

    def generate(history, task_context=None, response_language=None):
        generated_languages.append(response_language)
        return {"response": "localized response", "model": "mock"}

    monkeypatch.setattr(conversations, "generate_conversation_response", generate)
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **kwargs: spoken_languages.append(kwargs["language_code"]) or b"wav",
    )

    bengali = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "আমার আজ সাহায্য দরকার", "language_code": "bn-IN"},
    )
    hindi = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "मुझे कल की तैयारी में मदद चाहिए", "language_code": "hi-IN"},
    )

    assert bengali.status_code == hindi.status_code == 200
    assert generated_languages == ["Bengali", "Hindi"]
    assert spoken_languages == ["bn-IN", "hi-IN"]
    assert [message["metadata"]["response_language"] for message in messages if message["role"] == "user"] == [
        "Bengali", "Hindi"
    ]


def test_unsupported_stt_language_keeps_text_and_skips_tts(monkeypatch):
    install_conversation_fakes(monkeypatch)
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda *args, **kwargs: {"response": "یہ جواب متن میں موجود ہے", "model": "mock"},
    )
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("unsupported locale must skip TTS")),
    )

    response = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "مجھے مدد چاہیے", "language_code": "ur-IN"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["assistant_message"]["content"] == "یہ جواب متن میں موجود ہے"
    assert data["speech"]["audio_base64"] is None
    assert "unavailable" in data["speech"]["error"]


def test_explicit_goal_asks_one_time_question_before_proposing(monkeypatch):
    messages = install_conversation_fakes(monkeypatch)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")
    first = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "I want to learn Spanish"},
    )
    assert first.status_code == 200
    assert first.json()["assistant_message"]["content"].count("?") == 1
    assert "quest_intake" in first.json()["assistant_message"]["metadata"]

    second = client.post(
        "/api/conversations/conversation-test/messages",
        json={"content": "30 minutes each day"},
    )
    assert second.status_code == 200
    proposal = second.json()["assistant_message"]["metadata"]["quest_proposal"]
    assert proposal["objective"] == "learn Spanish"
    assert proposal["available_time"] == "30 minutes each day"
    assert proposal["status"] == "proposed"
    assert len(messages) == 4


def test_quest_is_saved_only_after_explicit_approval(monkeypatch):
    proposal = {
        "id": "proposal-1", "title": "Learn Spanish", "objective": "learn Spanish",
        "steps": ["Practice"], "priority": "medium", "due_at": None,
        "suggested_xp": 20, "status": "proposed",
    }
    install_conversation_fakes(
        monkeypatch,
        initial_messages=[{
            "role": "assistant", "content": "Review this quest",
            "metadata": {"quest_proposal": proposal},
        }],
    )
    saved = []
    monkeypatch.setattr(
        conversations, "save_approved_quest",
        lambda **kwargs: saved.append(kwargs) or {"id": "quest-1", "task_id": "task-1"},
    )
    monkeypatch.setattr(
        conversations, "ensure_world_for_quest",
        lambda user_id, quest_id: {
            "id": "world-1", "quest_id": quest_id,
            "generation_status": "pending", "user_id": user_id,
        },
    )
    generated = []
    monkeypatch.setattr(conversations, "generate_world", lambda world_id: generated.append(world_id))
    response = client.post(
        "/api/conversations/conversation-test/quests/proposal-1/approve",
        json={
            "title": "Learn Spanish", "objective": "learn Spanish",
            "steps": ["Practice"], "priority": "medium",
            "due_at": None, "suggested_xp": 20,
        },
    )
    assert response.status_code == 200
    assert response.json()["quest"]["task_id"] == "task-1"
    assert response.json()["world"]["generation_status"] == "pending"
    assert saved[0]["proposal_id"] == "proposal-1"
    assert generated == ["world-1"]


def test_quest_approval_rejects_unknown_proposal(monkeypatch):
    install_conversation_fakes(monkeypatch)
    response = client.post(
        "/api/conversations/conversation-test/quests/missing/approve",
        json={
            "title": "Learn Spanish", "objective": "learn Spanish",
            "steps": ["Practice"], "priority": "medium",
            "due_at": None, "suggested_xp": 20,
        },
    )
    assert response.status_code == 404

