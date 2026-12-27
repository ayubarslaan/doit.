"""Source-neutral lifecycle and routing for already-interpreted suggestions.

This module does not reinterpret source information. It maps an explicit proposed
outcome to existing domain capabilities and persists a reviewable proposal.
"""
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

from app.database.store import get_connection
from app.services.contextual_intelligence import (
    get_contextual_suggestion,
    record_context_event,
    resolve_suggestion,
)
from app.tools.registry import TOOL_PERMISSIONS


CAPABILITY_REGISTRY = {
    "task.create": {"domain": "tasks", "implemented": True, "tool": "create_task_tool", "authorization": "explicit_action_confirmation"},
    "reminder.create": {"domain": "reminders", "implemented": True, "tool": "create_reminder_tool", "authorization": "explicit_action_confirmation"},
    "goal.propose": {"domain": "goals_and_planning", "implemented": True, "tool": "conversation.make_quest_proposal", "authorization": "quest_review_and_approval"},
    "email.draft": {"domain": "email", "implemented": True, "tool": "draft_email_reply_tool", "authorization": "draft_review"},
    "social.draft": {"domain": "social_content", "implemented": True, "tool": "create_social_content", "authorization": "draft_review"},
    "research.propose": {"domain": "research_and_learning", "implemented": False, "tool": None, "authorization": None},
    "conversation.continue": {"domain": "conversation", "implemented": True, "tool": "generate_conversation_response", "authorization": "none"},
    "email.send": {"domain": "email", "implemented": False, "tool": None, "authorization": None},
    "social.publish": {"domain": "social_content", "implemented": False, "tool": None, "authorization": None},
    "opportunity.submit": {"domain": "opportunities", "implemented": False, "tool": None, "authorization": None},
}

EXTERNAL_ACTION = re.compile(r"\b(send|submit|publish|register|enrol|enroll|apply|book|buy|purchase|pay)\b", re.I)
REMINDER_ACTION = re.compile(r"\b(remind(?:er)?|alert me|notify me)\b", re.I)
EMAIL_ACTION = re.compile(r"\b(email|reply|respond|draft a response)\b", re.I)
SOCIAL_ACTION = re.compile(r"\b(social|linkedin|instagram|caption|post|publish)\b", re.I)
GOAL_ACTION = re.compile(r"\b(goal|quest|plan|planning|milestone)\b", re.I)
TASK_ACTION = re.compile(r"\b(task|to[- ]?do|checklist|action item)\b", re.I)
RESEARCH_ACTION = re.compile(r"\b(research|learn|learning|study|course|tutorial)\b", re.I)


def list_capabilities() -> list[dict]:
    return [{"id": key, **value} for key, value in CAPABILITY_REGISTRY.items()]


def _route(action: str) -> tuple[str, str, str, dict, list[str], str | None]:
    action = (action or "").strip()
    if not action:
        return "conversation", "conversation.continue", "needs_clarification", {}, ["What outcome would you like help with?"], "The proposed outcome is missing."
    if EXTERNAL_ACTION.search(action):
        if re.search(r"\b(email|reply|respond)\b", action, re.I):
            key = "email.send"
        elif SOCIAL_ACTION.search(action):
            key = "social.publish"
        else:
            key = "opportunity.submit"
        spec = CAPABILITY_REGISTRY[key]
        return spec["domain"], key, "unsupported", {}, [], "DoIt Buddy has no implemented or authorized capability for this external action."
    if REMINDER_ACTION.search(action):
        return "reminders", "reminder.create", "needs_clarification", {"title": action}, ["What date and time should I use for the reminder?"], None
    if EMAIL_ACTION.search(action):
        # The triggering email identifier is already the source link; account and
        # reply instruction are still required by the existing drafting tool.
        return "email", "email.draft", "needs_clarification", {"message_id": None}, ["Which connected email account should I use, and what should the draft say?"], None
    if SOCIAL_ACTION.search(action):
        return "social_content", "social.draft", "needs_clarification", {"message": action}, ["Which platform should the draft be for?"], None
    if GOAL_ACTION.search(action):
        return "goals_and_planning", "goal.propose", "needs_clarification", {"objective": action}, ["How much time can you dedicate to this goal?"], None
    if TASK_ACTION.search(action):
        return "tasks", "task.create", "proposed", {"description": action, "priority": "medium"}, [], None
    if RESEARCH_ACTION.search(action):
        return "research_and_learning", "research.propose", "unsupported", {}, [], "DoIt Buddy does not have a research or learning proposal capability yet."
    return "conversation", "conversation.continue", "discussion", {"topic": action}, [], None


def get_action_proposal(proposal_id: str, user_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM contextual_action_proposals WHERE id=? AND user_id=?",
            (proposal_id, user_id),
        ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["proposal"] = json.loads(result.pop("proposal_json"))
    result["capability"] = CAPABILITY_REGISTRY.get(result["capability_id"], {"implemented": False})
    return result


def get_proposal_for_suggestion(suggestion_id: str, user_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT id FROM contextual_action_proposals WHERE suggestion_id=? AND user_id=?",
            (suggestion_id, user_id),
        ).fetchone()
    return get_action_proposal(row["id"], user_id) if row else None


def route_suggestion(suggestion_id: str, user_id: str) -> dict | None:
    suggestion = get_contextual_suggestion(suggestion_id, user_id)
    if not suggestion:
        return None
    with get_connection() as connection:
        existing = connection.execute(
            "SELECT id FROM contextual_action_proposals WHERE suggestion_id=? AND user_id=?",
            (suggestion_id, user_id),
        ).fetchone()
    if existing:
        return get_action_proposal(existing["id"], user_id)

    payload = suggestion["payload"]
    action = str(payload.get("proposed_action") or payload.get("suggestion") or "").strip()
    domain, capability_id, status, arguments, questions, unsupported_reason = _route(action)
    if capability_id == "email.draft" and suggestion["source_type"] == "email":
        arguments["message_id"] = suggestion["source_id"]
    capability = CAPABILITY_REGISTRY[capability_id]
    proposal_id = str(uuid4())
    proposal = {
        "id": proposal_id,
        "suggestion_id": suggestion_id,
        "source": {"type": suggestion["source_type"], "id": suggestion["source_id"]},
        "domain": domain,
        "capability_id": capability_id,
        "supported": capability["implemented"],
        "summary": action or "Clarify the suggested outcome",
        "arguments": arguments,
        "required_clarification": questions,
        "unsupported_reason": unsupported_reason,
        "status": status,
        "action_authorized": False,
        "execution_status": "not_started",
        "authorization_boundary": capability["authorization"],
        "related_context": payload.get("related_context_records", []),
    }
    now = datetime.now(timezone.utc).isoformat()
    try:
        with get_connection() as connection:
            connection.execute(
                """INSERT INTO contextual_action_proposals
                   (id,user_id,suggestion_id,source_type,source_id,domain,capability_id,status,proposal_json,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (proposal_id, user_id, suggestion_id, suggestion["source_type"], suggestion["source_id"], domain, capability_id, status, json.dumps(proposal), now, now),
            )
    except Exception:
        with get_connection() as connection:
            row = connection.execute("SELECT id FROM contextual_action_proposals WHERE suggestion_id=? AND user_id=?", (suggestion_id, user_id)).fetchone()
        if not row:
            raise
        return get_action_proposal(row["id"], user_id)
    record_context_event(user_id, "action_proposal_created", {"action_proposal_id": proposal_id, "domain": domain, "capability_id": capability_id, "status": status}, suggestion_id)
    if status == "needs_clarification":
        record_context_event(user_id, "clarification_requested", {"action_proposal_id": proposal_id, "questions": questions}, suggestion_id)
    return get_action_proposal(proposal_id, user_id)


def decide_suggestion(suggestion_id: str, user_id: str, decision: str) -> dict | None:
    suggestion = resolve_suggestion(suggestion_id, user_id, decision)
    if not suggestion:
        return None
    if suggestion["status"] != decision:
        raise ValueError(f"Suggestion is already {suggestion['status']}.")
    result = {"suggestion": suggestion, "action_proposal": None}
    if decision == "approved":
        result["action_proposal"] = route_suggestion(suggestion_id, user_id)
    return result


def submit_clarification(proposal_id: str, user_id: str, answers: dict) -> dict | None:
    current = get_action_proposal(proposal_id, user_id)
    if not current:
        return None
    if current["status"] != "needs_clarification":
        raise ValueError("This proposal is not waiting for clarification.")
    allowed_by_capability = {
        "reminder.create": {"scheduled_at", "timezone_name"},
        "email.draft": {"email", "instruction"},
        "social.draft": {"platform"},
        "goal.propose": {"available_time"},
    }
    allowed = allowed_by_capability.get(current["capability_id"], set())
    if not isinstance(answers, dict) or not answers or set(answers) - allowed:
        raise ValueError("Provide only the requested clarification fields.")
    if any(not isinstance(value, str) or len(value) > 2000 for value in answers.values()):
        raise ValueError("Clarification values must be text of at most 2000 characters.")
    proposal = current["proposal"]
    proposal["arguments"].update({key: str(value).strip() for key, value in answers.items() if value is not None})
    # Resolving a reminder time, goal availability, platform, or draft details is
    # sufficient to show the concrete action proposal, never to perform it.
    required = {
        "reminder.create": ("scheduled_at",),
        "email.draft": ("message_id", "email", "instruction"),
        "social.draft": ("platform",),
        "goal.propose": ("available_time",),
    }.get(current["capability_id"], ())
    missing = [field for field in required if not proposal["arguments"].get(field)]
    questions = {
        "scheduled_at": "What date and time should I use for the reminder?",
        "email": "Which connected email account should I use?",
        "instruction": "What should the email draft say?",
        "message_id": "Which email should I draft a response to?",
        "platform": "Which social platform should the draft be for?",
        "available_time": "How much time can you dedicate to this goal?",
    }
    proposal["required_clarification"] = [questions[field] for field in missing]
    proposal["status"] = "needs_clarification" if missing else "proposed"
    status = proposal["status"]
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        connection.execute("UPDATE contextual_action_proposals SET status=?,proposal_json=?,updated_at=? WHERE id=? AND user_id=? AND status='needs_clarification'", (status, json.dumps(proposal), now, proposal_id, user_id))
    record_context_event(user_id, "action_proposal_updated", {"action_proposal_id": proposal_id, "status": status}, current["suggestion_id"])
    return get_action_proposal(proposal_id, user_id)


def authorize_action_proposal(proposal_id: str, user_id: str) -> dict | None:
    current = get_action_proposal(proposal_id, user_id)
    if not current:
        return None
    if current["status"] != "proposed":
        raise ValueError("Only a complete, supported proposal can receive action authorization.")
    if not current["capability"].get("implemented"):
        raise ValueError("This domain capability is not implemented.")
    tool_name = current["capability"].get("tool")
    if tool_name and not tool_name.startswith("conversation."):
        if TOOL_PERMISSIONS.get(tool_name) != "internal_mutation":
            raise ValueError("Backend policy does not authorize this capability as an action proposal.")
    elif current["capability"].get("authorization") == "quest_review_and_approval":
        raise ValueError("Goal proposals must use the existing quest review and approval flow.")
    proposal = current["proposal"]
    proposal["action_authorized"] = True
    proposal["status"] = "authorized"
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        cursor = connection.execute("UPDATE contextual_action_proposals SET status='authorized',proposal_json=?,updated_at=? WHERE id=? AND user_id=? AND status='proposed'", (json.dumps(proposal), now, proposal_id, user_id))
    if cursor.rowcount:
        record_context_event(user_id, "action_authorization_recorded", {"action_proposal_id": proposal_id, "capability_id": current["capability_id"], "execution_started": False}, current["suggestion_id"])
    return get_action_proposal(proposal_id, user_id)
