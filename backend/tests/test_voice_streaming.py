import base64
import json
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import conversations
from app.integrations import sarvam
from app.main import app
from app.services import conversation as conversation_service

client = TestClient(app)


def _parse_sse(body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_pop_tts_segments_buffers_short_sentences_and_flushes():
    segments, rem = conversations._pop_tts_segments("Hi. ")
    assert segments == []
    assert "Hi." in rem

    segments, rem = conversations._pop_tts_segments(
        "Hello there, how can I help you today? Here is the next"
    )
    assert segments == ["Hello there, how can I help you today?"]
    assert rem == "Here is the next"

    flushed, rem = conversations._pop_tts_segments(rem, flush=True)
    assert flushed == ["Here is the next"]
    assert rem == ""


def test_cancelled_tts_segment_skips_sarvam_synthesis(monkeypatch):
    cancel_event = threading.Event()
    cancel_event.set()
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **_: (_ for _ in ()).throw(AssertionError("unexpected TTS call")),
    )

    result = conversations._synthesize_segment_safe("A spoken sentence.", "en-IN", cancel_event)

    assert result == (None, 0, None, 0.0)


def test_streaming_tts_failure_preserves_text_response(monkeypatch):
    _setup_mock_conversation(monkeypatch)
    monkeypatch.setattr(
        conversations,
        "stream_conversation_response",
        lambda *args, **kwargs: iter([("This text remains available even without audio.", "sarvam-105b")]),
    )
    monkeypatch.setattr(
        conversations,
        "synthesize_speech",
        lambda **_: (_ for _ in ()).throw(RuntimeError("provider detail must stay private")),
    )

    response = client.post(
        "/api/conversations/conv-parity/messages/stream",
        json={"content": "Please answer in text too."},
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    done = events[-1][1]
    assert events[-1][0] == "done"
    assert done["assistant_message"]["content"] == "This text remains available even without audio."
    assert done["speech"]["error"] == "Spoken audio is temporarily unavailable."
    assert all("provider detail" not in json.dumps(payload) for _, payload in events)


def test_transcribe_audio_passes_input_audio_codec_hint(tmp_path, monkeypatch):
    audio_file = tmp_path / "clip.webm"
    audio_file.write_bytes(b"fake webm")
    captured = {}

    def fake_transcribe(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            transcript="Hello",
            language_code="en-IN",
            language_probability=0.99,
        )

    monkeypatch.setattr(
        sarvam,
        "get_stt_client",
        lambda: SimpleNamespace(speech_to_text=SimpleNamespace(transcribe=fake_transcribe)),
    )

    result = sarvam.transcribe_audio(audio_file)
    assert result["transcript"] == "Hello"
    assert captured["input_audio_codec"] == "webm"


def test_stream_conversation_response_yields_deltas(monkeypatch):
    chunks = [
        SimpleNamespace(model="sarvam-105b", choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello "))]),
        SimpleNamespace(model="sarvam-105b", choices=[SimpleNamespace(delta=SimpleNamespace(content="world."))]),
    ]
    captured = {}

    def fake_completions(**kwargs):
        captured.update(kwargs)
        return iter(chunks)

    monkeypatch.setattr(
        conversation_service,
        "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=fake_completions)),
    )

    result = list(
        conversation_service.stream_conversation_response(
            [{"role": "user", "content": "Say hi"}],
            response_language="English",
        )
    )
    assert captured["stream"] is True
    assert result == [("Hello ", "sarvam-105b"), ("world.", "sarvam-105b")]


def test_send_message_reads_history_only_once(monkeypatch):
    messages = []
    list_calls = 0
    conversation = {"id": "conv-once", "user_id": "local-demo-user"}

    monkeypatch.setattr(conversations, "initialize_database", lambda: None)
    monkeypatch.setattr(conversations, "observe_user_outcome", lambda *args, **kwargs: None)
    monkeypatch.setattr(conversations, "observe_user_facts", lambda *args, **kwargs: [])
    monkeypatch.setattr(conversations, "retrieve_relevant_memories", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        lambda cid, _: conversation if cid == conversation["id"] else None,
    )

    def fake_list(cid, _, limit=50):
        nonlocal list_calls
        list_calls += 1
        return list(messages)

    def fake_add(conversation_id, user_id, role, content, metadata=None):
        item = {
            "id": f"msg-{len(messages) + 1}",
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
        }
        messages.append(item)
        return item

    monkeypatch.setattr(conversations, "list_conversation_messages", fake_list)
    monkeypatch.setattr(conversations, "add_conversation_message", fake_add)
    monkeypatch.setattr(
        conversations,
        "generate_conversation_response",
        lambda history, task_context=None, response_language=None: {
            "response": "I am right here.",
            "model": "mock-105b",
        },
    )
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav-bytes")

    response = client.post(
        "/api/conversations/conv-once/messages",
        json={"content": "Hey there"},
    )
    assert response.status_code == 200
    assert list_calls == 1


def test_stream_message_emits_deltas_audio_and_timings(monkeypatch):
    messages = []
    synthesized_segments = []
    conversation = {"id": "conv-stream", "user_id": "local-demo-user"}

    monkeypatch.setattr(conversations, "initialize_database", lambda: None)
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        lambda cid, _: conversation if cid == conversation["id"] else None,
    )
    monkeypatch.setattr(
        conversations,
        "list_conversation_messages",
        lambda cid, _, limit=50: list(messages),
    )

    def fake_add(conversation_id, user_id, role, content, metadata=None):
        item = {
            "id": f"msg-{len(messages) + 1}",
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
        }
        messages.append(item)
        return item

    monkeypatch.setattr(conversations, "add_conversation_message", fake_add)
    monkeypatch.setattr(
        conversations,
        "stream_conversation_response",
        lambda history, task_context=None, response_language=None, cancel_event=None: iter([
            ("Here is your first complete sentence. ", "sarvam-105b"),
            ("And here is the follow-up sentence.", "sarvam-105b"),
        ]),
    )

    def fake_tts(text, language_code="en-IN", cancel_event=None):
        synthesized_segments.append(text)
        return f"audio:{len(synthesized_segments)}".encode("utf-8")

    monkeypatch.setattr(conversations, "synthesize_speech", fake_tts)

    response = client.post(
        "/api/conversations/conv-stream/messages/stream",
        json={"content": "Tell me something useful."},
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]

    events = _parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "meta"
    assert "delta" in names
    assert "audio" in names
    assert names[-1] == "done"

    audio_events = [data for name, data in events if name == "audio"]
    assert [e["index"] for e in audio_events] == [0, 1]
    assert base64.b64decode(audio_events[0]["audio_base64"]) == b"audio:1"
    assert base64.b64decode(audio_events[1]["audio_base64"]) == b"audio:2"
    assert len(synthesized_segments) == 2

    done_payload = events[-1][1]
    assert done_payload["success"] is True
    assert done_payload["assistant_message"]["content"] == (
        "Here is your first complete sentence. And here is the follow-up sentence."
    )
    for key in ("db_ms", "llm_first_token_ms", "llm_ms", "first_audio_ms", "total_ms"):
        assert key in done_payload["timings"]


def test_stream_message_idempotency_reuses_saved_messages(monkeypatch):
    messages = _setup_mock_conversation(monkeypatch)
    calls = []

    def fake_stream(*_args, **_kwargs):
        calls.append(1)
        return iter([("One response only.", "sarvam-105b")])

    monkeypatch.setattr(conversations, "stream_conversation_response", fake_stream)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")
    request = {"content": "Say hello", "request_id": "turn-unique-1"}

    first = client.post("/api/conversations/conv-parity/messages/stream", json=request)
    second = client.post("/api/conversations/conv-parity/messages/stream", json=request)

    assert first.status_code == second.status_code == 200
    assert len(calls) == 1
    assert [item["role"] for item in messages].count("user") == 1
    assert [item["role"] for item in messages].count("assistant") == 1
    assert _parse_sse(second.text)[-1][0] == "done"


def test_stream_message_reports_first_token_timeout_as_sse_error(monkeypatch):
    _setup_mock_conversation(monkeypatch)
    monkeypatch.setattr(conversations, "SSE_LLM_FIRST_TOKEN_TIMEOUT_SECONDS", 0.02)

    def delayed_stream(*_args, **_kwargs):
        time.sleep(0.08)
        yield "Too late.", "sarvam-105b"

    monkeypatch.setattr(conversations, "stream_conversation_response", delayed_stream)
    response = client.post(
        "/api/conversations/conv-parity/messages/stream",
        json={"content": "Respond slowly"},
    )

    events = _parse_sse(response.text)
    assert response.status_code == 200
    assert [name for name, _ in events][-1] == "error"
    assert not any(name == "done" for name, _ in events)


def test_stream_message_retry_after_failed_generation_reuses_user_message(monkeypatch):
    messages = _setup_mock_conversation(monkeypatch)
    calls = []

    def flaky_stream(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("temporary provider failure")
        return iter([("Recovered response.", "sarvam-105b")])

    monkeypatch.setattr(conversations, "stream_conversation_response", flaky_stream)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav")
    request = {"content": "Please retry safely", "request_id": "turn-retry-1"}

    first = client.post("/api/conversations/conv-parity/messages/stream", json=request)
    second = client.post("/api/conversations/conv-parity/messages/stream", json=request)

    assert _parse_sse(first.text)[-1][0] == "error"
    assert _parse_sse(second.text)[-1][0] == "done"
    assert len(calls) == 2
    assert [item["role"] for item in messages].count("user") == 1
    assert [item["role"] for item in messages].count("assistant") == 1


def _setup_mock_conversation(monkeypatch, initial_messages=None, tasks=None):
    messages = list(initial_messages or [])
    conversation = {"id": "conv-parity", "user_id": "local-demo-user"}

    monkeypatch.setattr(conversations, "initialize_database", lambda: None)
    monkeypatch.setattr(conversations, "observe_user_outcome", lambda *args, **kwargs: None)
    monkeypatch.setattr(conversations, "observe_user_facts", lambda *args, **kwargs: [])
    monkeypatch.setattr(conversations, "retrieve_relevant_memories", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        conversations,
        "get_conversation",
        lambda cid, _: conversation if cid == conversation["id"] else None,
    )
    monkeypatch.setattr(
        conversations,
        "list_conversation_messages",
        lambda cid, _, limit=50: list(messages) if cid == conversation["id"] else None,
    )
    monkeypatch.setattr(conversations, "list_tasks", lambda limit=100: list(tasks or []))

    def fake_add(conversation_id, user_id, role, content, metadata=None):
        item = {
            "id": f"msg-{len(messages) + 1}",
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
        }
        messages.append(item)
        return item

    monkeypatch.setattr(conversations, "add_conversation_message", fake_add)
    monkeypatch.setattr(conversations, "synthesize_speech", lambda **_: b"wav-bytes")
    return messages


def test_normal_and_streaming_endpoints_preserve_short_detailed_and_context_flows(monkeypatch):
    initial = [
        {"role": "user", "content": "My presentation is tomorrow morning."},
        {"role": "assistant", "content": "What slide needs attention first?"},
    ]
    _setup_mock_conversation(monkeypatch, initial_messages=initial)

    seen_normal = {}
    seen_stream = {}

    def fake_generate(history, task_context=None, response_language=None):
        seen_normal["history"] = history
        return {"response": "Start with the opening slide.", "model": "sarvam-105b"}

    long_detail = (
        "First, tighten your opening problem statement so the audience is hooked right away. "
        "Second, walk through one live user flow instead of listing every feature. "
        "Third, end with a clear next step and invite questions."
    )

    def fake_stream(history, task_context=None, response_language=None, cancel_event=None):
        seen_stream["history"] = history
        return iter([
            (long_detail[:90], "sarvam-105b"),
            (long_detail[90:], "sarvam-105b"),
        ])

    monkeypatch.setattr(conversations, "generate_conversation_response", fake_generate)
    monkeypatch.setattr(conversations, "stream_conversation_response", fake_stream)

    normal_res = client.post(
        "/api/conversations/conv-parity/messages",
        json={"content": "Just give me a quick nudge."},
    )
    assert normal_res.status_code == 200
    assert normal_res.json()["assistant_message"]["content"] == "Start with the opening slide."
    assert any("presentation is tomorrow morning" in m["content"] for m in seen_normal["history"])

    stream_res = client.post(
        "/api/conversations/conv-parity/messages/stream",
        json={"content": "Actually, explain the full three-part structure in detail."},
    )
    assert stream_res.status_code == 200
    events = _parse_sse(stream_res.text)
    assert events[-1][0] == "done"
    assert events[-1][1]["assistant_message"]["content"] == long_detail
    assert any("presentation is tomorrow morning" in m["content"] for m in seen_stream["history"])


def test_normal_and_streaming_endpoints_preserve_one_question_and_approval_workflows(monkeypatch):
    _setup_mock_conversation(monkeypatch)
    saved_quests = []
    monkeypatch.setattr(
        conversations,
        "save_approved_quest",
        lambda **kwargs: saved_quests.append(kwargs) or {"id": "quest-9", "task_id": "task-9"},
    )

    # Streamed explicit goal asks one question without creating a task before approval.
    stream_res = client.post(
        "/api/conversations/conv-parity/messages/stream",
        json={"content": "I want to learn guitar"},
    )
    assert stream_res.status_code == 200
    events = _parse_sse(stream_res.text)
    done_meta = events[-1][1]["assistant_message"]
    assert done_meta["content"].count("?") == 1
    assert done_meta["metadata"]["quest_intake"]["objective"] == "learn guitar"
    assert saved_quests == []

    # Normal endpoint follow-up creates a proposed quest, still without saving to tasks.
    normal_res = client.post(
        "/api/conversations/conv-parity/messages",
        json={"content": "20 minutes daily"},
    )
    assert normal_res.status_code == 200
    proposal = normal_res.json()["assistant_message"]["metadata"]["quest_proposal"]
    assert proposal["status"] == "proposed"
    assert proposal["objective"] == "learn guitar"
    assert saved_quests == []

    # Contextual suggestion approval on stream prepares a proposal without executing external actions.
    _setup_mock_conversation(
        monkeypatch,
        initial_messages=[{
            "role": "assistant",
            "content": "Should I prepare a reminder?",
            "metadata": {"contextual_suggestion": {"id": "sugg-1", "status": "proposed"}},
        }],
    )
    monkeypatch.setattr(conversations, "get_suggestion_status", lambda sid, uid: "proposed")
    monkeypatch.setattr(
        conversations,
        "decide_suggestion",
        lambda sid, uid, decision: {
            "suggestion": {"id": sid, "status": decision},
            "action_proposal": {
                "id": "ap-1",
                "domain": "reminders",
                "capability_id": "reminder.create",
                "status": "needs_clarification",
                "proposal": {"required_clarification": ["What date and time should I use?"]},
            },
        },
    )

    approval_stream = client.post(
        "/api/conversations/conv-parity/messages/stream",
        json={"content": "Yes, go ahead"},
    )
    assert approval_stream.status_code == 200
    approval_events = _parse_sse(approval_stream.text)
    approval_done = approval_events[-1][1]["assistant_message"]
    assert approval_done["metadata"]["contextual_action_proposal"]["status"] == "needs_clarification"
    assert approval_done["content"].count("?") == 1
