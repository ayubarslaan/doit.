from types import SimpleNamespace

import httpx
import pytest

from app.services import conversation


def test_quest_proposal_requires_an_explicit_user_objective():
    assert conversation.explicit_objective("I want to learn Spanish") == "learn Spanish"
    assert conversation.explicit_objective("I feel stuck") is None
    assert conversation.has_time_availability("I have 30 minutes each day")


def test_quest_proposal_uses_stated_objective_and_is_editable():
    proposal = conversation.make_quest_proposal("learn Spanish", "30 minutes each day")
    assert proposal["objective"] == "learn Spanish"
    assert proposal["available_time"] == "30 minutes each day"
    assert proposal["priority"] == "medium"
    assert proposal["due_at"] is None
    assert len(proposal["steps"]) == 3
    assert proposal["status"] == "proposed"


def test_quest_context_reuses_objective_and_time_from_conversation_history():
    history = [
        {"role": "user", "content": "I want to run a 5k"},
        {"role": "assistant", "content": "How much time can you dedicate?"},
        {"role": "user", "content": "30 minutes each day"},
    ]
    assert conversation.recent_explicit_objective(history) == "run a 5k"
    assert conversation.recent_time_availability(history) == "30 minutes"


def test_task_list_response_uses_only_active_tasks():
    response, follow_up = conversation.task_list_response(
        "What's on my list?",
        [
            {"description": "Submit report", "status": "pending", "priority": "high"},
            {"description": "Old task", "status": "completed", "priority": "urgent"},
        ],
    )

    assert "Submit report" in response
    assert "Old task" not in response
    assert "1 active task" in response
    assert follow_up is False


def test_empty_task_list_is_reported_only_after_retrieval():
    response, follow_up = conversation.task_list_response("What's on my list?", [])

    assert response == (
        "I checked your task list. You have no pending or in-progress "
        "tasks right now."
    )
    assert follow_up is False


def test_ambiguous_prioritization_asks_one_follow_up():
    response, follow_up = conversation.task_list_response(
        "What's on my list and what should I do?",
        [
            {"description": "Prepare slides", "status": "pending", "priority": "medium"},
            {"description": "Call the supplier", "status": "in_progress", "priority": "medium"},
        ],
    )

    assert "Prepare slides" in response
    assert "Call the supplier" in response
    assert response.count("?") == 1
    assert follow_up is True


def test_task_priority_and_deadline_avoid_unnecessary_follow_up():
    response, follow_up = conversation.task_list_response(
        "What's on my list? What should I do first?",
        [
            {
                "description": "Send the proposal",
                "status": "pending",
                "priority": "urgent",
                "due_at": "2026-12-26T10:00:00+00:00",
            },
            {"description": "Read notes", "status": "pending", "priority": "low"},
        ],
    )

    assert response.index("Send the proposal") < response.index("Read notes")
    assert "I’d start with Send the proposal" in response
    assert follow_up is False


def test_prior_task_goal_informs_which_task_to_start():
    response, follow_up = conversation.task_list_response(
        "What should I do first?",
        [
            {"description": "Review the budget", "status": "pending", "priority": "medium"},
            {"description": "Prepare presentation slides", "status": "pending", "priority": "medium"},
        ],
        conversation_history=[
            {"role": "user", "content": "I need to prepare for my presentation tomorrow."}
        ],
    )

    assert response.index("Prepare presentation slides") < response.index("Review the budget")
    assert "fits what you mentioned earlier" in response
    assert follow_up is False


def test_tts_language_uses_detection_then_hindi_text_and_hinglish():
    assert conversation.infer_tts_language("hello", "ta-IN") == "ta-IN"
    assert conversation.infer_tts_language("मुझे काम बताओ") == "hi-IN"
    assert conversation.infer_tts_language("Mujhe kya karna hai") == "hi-IN"
    assert conversation.infer_tts_language("What should I do today?") == "en-IN"


def test_response_language_follows_latest_message_and_explicit_request():
    history = [
        {"role": "assistant", "content": "नमस्ते, मैं मदद कर सकता हूँ।"},
        {"role": "user", "content": "What's today's news?"},
    ]
    assert conversation.select_response_language(history[-1]["content"]) == "English"
    assert conversation.select_response_language("आज मेरा काम क्या है?", "en-IN") == "Hindi"
    assert conversation.select_response_language(
        "Can you batao mujhe what to do?", "en-IN"
    ) == "Hinglish"
    assert conversation.select_response_language(
        "आज मेरा काम क्या है? Please reply in English.", "hi-IN"
    ) == "English"


def test_voice_language_is_only_a_tiebreaker_and_tts_follows_response():
    assert conversation.select_response_language("What's new?", "hi-IN") == "English"
    assert conversation.select_response_language("", "hi-IN") == "Hindi"
    assert conversation.response_tts_language("नमस्ते, मैं मदद करूँगा।") == "hi-IN"
    assert conversation.response_tts_language("I can help with that.") == "en-IN"


def test_supported_indic_languages_and_urdu_are_detected_without_english_fallback():
    samples = [
        ("I need help today", "en-IN", "English"),
        ("मुझे आज मदद चाहिए", "hi-IN", "Hindi"),
        ("Yaar, mujhe help chahiye", "hi-IN", "Hinglish"),
        ("مجھے آج مدد چاہیے", "ur-IN", "Urdu"),
        ("আমার আজ সাহায্য দরকার", "bn-IN", "Bengali"),
        ("இன்று எனக்கு உதவி வேண்டும்", "ta-IN", "Tamil"),
        ("ਮੈਨੂੰ ਅੱਜ ਮਦਦ ਚਾਹੀਦੀ ਹੈ", "pa-IN", "Punjabi"),
    ]
    for text, detected, expected in samples:
        assert conversation.select_response_language(text, detected) == expected


def test_bulbul_language_selection_and_unsupported_urdu():
    expected = {
        "English": "en-IN", "Hindi": "hi-IN", "Hinglish": "hi-IN",
        "Bengali": "bn-IN", "Tamil": "ta-IN", "Punjabi": "pa-IN",
    }
    for language, code in expected.items():
        assert conversation.response_tts_language("", response_language=language) == code
    assert conversation.response_tts_language("مجھے مدد چاہیے", "ur-IN", "Urdu") is None


def test_orb_expression_uses_explicit_context_and_does_not_guess_mood():
    assert conversation.infer_orb_expression("I am overwhelmed today") == "empathetic"
    assert conversation.infer_orb_expression("I did it, I passed the exam") == "happy"
    assert conversation.infer_orb_expression("What's next?") is None
    assert conversation.infer_orb_expression(
        "Which task first?",
        awaiting_follow_up=True,
    ) == "confused"


def test_conversation_prompt_contains_verified_task_context(monkeypatch):
    captured = {}
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=lambda **kwargs: captured.update(kwargs) or SimpleNamespace(
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content="Start with the report."),
                )],
                model="sarvam-105b",
            )
        )
    )
    monkeypatch.setattr(conversation, "get_sarvam_client", lambda: fake_client)

    result = conversation.generate_conversation_response(
        [{"role": "user", "content": "Which one first?"}],
        task_context=[
            {
                "description": "Submit report",
                "status": "pending",
                "priority": "high",
                "due_at": "2026-12-26T10:00:00+00:00",
            }
        ],
        response_language="English",
    )

    assert result["response"] == "Start with the report."
    assert "Submit report" in captured["messages"][1]["content"]
    assert "Verified current task context" in captured["messages"][1]["content"]
    assert "The response language is English" in captured["messages"][0]["content"]


def test_system_prompt_enforces_concise_voice_rules_and_adaptive_depth():
    prompt = conversation.SYSTEM_PROMPT.format(response_language="English")
    assert "1-3 short" in prompt
    assert "15-45 words" in prompt
    assert "one clear, useful question at a time" in prompt.lower()
    assert "markdown" in prompt.lower()
    assert "coaching session" in prompt.lower()
    assert "requested detail" in prompt.lower() or "explicit detail requests" in prompt.lower()
    assert "never send email, publish social content" in prompt.lower()


def test_detailed_responses_are_not_truncated_in_generate_or_stream(monkeypatch):
    long_reply = " ".join(f"Detail sentence {i} explains step {i} clearly." for i in range(1, 35))
    captured_non_stream = {}
    captured_stream = {}

    def fake_completions(**kwargs):
        if kwargs.get("stream"):
            captured_stream.update(kwargs)
            return iter([
                SimpleNamespace(
                    model="sarvam-105b",
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=long_reply[:120]))],
                ),
                SimpleNamespace(
                    model="sarvam-105b",
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=long_reply[120:]))],
                ),
            ])
        captured_non_stream.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=long_reply))],
            model="sarvam-105b",
        )

    monkeypatch.setattr(
        conversation,
        "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=fake_completions)),
    )

    non_stream = conversation.generate_conversation_response(
        [{"role": "user", "content": "Give me a detailed breakdown of how to prepare."}],
        response_language="English",
    )
    streamed = "".join(
        delta
        for delta, _ in conversation.stream_conversation_response(
            [{"role": "user", "content": "Give me a detailed breakdown of how to prepare."}],
            response_language="English",
        )
    )

    assert non_stream["response"] == long_reply
    assert streamed == long_reply
    assert captured_non_stream["max_tokens"] == 1200
    assert captured_stream["max_tokens"] == 1200


def test_context_retention_preserved_across_generate_and_stream(monkeypatch):
    history = [
        {"role": "user", "content": "I am preparing for a product demo on Friday."},
        {"role": "assistant", "content": "Got it. What part needs work first?"},
        {"role": "user", "content": "The live voice walkthrough."},
    ]
    captured_messages = []

    def fake_completions(**kwargs):
        captured_messages.append(kwargs["messages"])
        if kwargs.get("stream"):
            return iter([
                SimpleNamespace(
                    model="sarvam-105b",
                    choices=[SimpleNamespace(delta=SimpleNamespace(content="Let's rehearse the Friday demo walkthrough."))],
                )
            ])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Let's rehearse the Friday demo walkthrough."))],
            model="sarvam-105b",
        )

    monkeypatch.setattr(
        conversation,
        "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=fake_completions)),
    )

    conversation.generate_conversation_response(history, response_language="English")
    list(conversation.stream_conversation_response(history, response_language="English"))

    assert len(captured_messages) == 2
    for msgs in captured_messages:
        contents = [m["content"] for m in msgs]
        assert any("product demo on Friday" in c for c in contents)
        assert any("live voice walkthrough" in c for c in contents)
        assert "1-3 short" in msgs[0]["content"]


def test_llm_stream_retries_connection_failure_before_first_token(monkeypatch):
    attempts = []
    chunk = SimpleNamespace(model="sarvam-105b", choices=[SimpleNamespace(delta=SimpleNamespace(content="Recovered."))])

    def completions(**_kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectTimeout("connection timed out")
        return iter([chunk])

    monkeypatch.setattr(
        conversation,
        "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )
    result = list(conversation.stream_conversation_response([{"role": "user", "content": "Hi"}]))
    assert result == [("Recovered.", "sarvam-105b")]
    assert len(attempts) == 2


def test_llm_stream_does_not_retry_after_a_token_was_emitted(monkeypatch):
    attempts = []
    chunk = SimpleNamespace(model="sarvam-105b", choices=[SimpleNamespace(delta=SimpleNamespace(content="Partial."))])

    def broken_stream():
        yield chunk
        raise httpx.ConnectError("connection reset")

    def completions(**_kwargs):
        attempts.append(1)
        return broken_stream()

    monkeypatch.setattr(
        conversation,
        "get_sarvam_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )
    with pytest.raises(httpx.ConnectError):
        list(conversation.stream_conversation_response([{"role": "user", "content": "Hi"}]))
    assert len(attempts) == 1
