"""Small, deterministic intent and outcome-memory primitives for DoIt Buddy."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, time as datetime_time, timedelta, timezone
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.database.store import get_connection, initialize_database, update_task_status


@dataclass(frozen=True)
class IntentResult:
    intent: str
    entities: dict[str, str]
    context_required: bool
    tools_required: tuple[str, ...]
    requires_approval: bool
    confidence: float


_EMAIL = re.compile(r"\b(?:email|emails|gmail|inbox|mail|mails|drafts?)\b|(?:ईमेल|मेल|ای میل|میل)", re.I)
_EMAIL_DRAFTS = re.compile(r"\b(?:show|list|find|get|open|retrieve)\b.{0,35}\b(?:email\s+)?drafts?\b|\b(?:my|the)\s+draft\s+emails?\b|(?:میرے|میری)\s+draft\s+emails?\s+دکھاؤ|(?:ڈرافٹ دکھاؤ|مسودے دکھاؤ)", re.I)
_EMAIL_REPLY = re.compile(r"\b(?:draft|write|compose)\b.{0,45}\b(?:reply|response|email)\b|\b(?:reply|respond)\s+to\b|(?:جواب لکھ|جواب دو)", re.I)
_EMAIL_REVISE = re.compile(r"\b(?:revise|rewrite|edit|shorten|expand|make\s+(?:it|this\s+(?:email|draft))|change the tone)\b|(?:دوبارہ لکھ|مختصر کرو)", re.I)
_TASK_PRIORITY = re.compile(r"\b(?:what should i focus on|what should i do first|prioriti[sz]e|top priorities|focus on today|where should i start)\b|(?:آج پہلے کیا|کس کام پر توجہ|آج کیا کرنا چاہیے)", re.I)
_TASK_LIST = re.compile(r"\b(?:what(?:'s| is) on my list|show my tasks|list my tasks|pending tasks|what do i need to do)\b|(?:میرے کام دکھاؤ|کیا کام باقی ہیں)", re.I)
_TASK_CREATE = re.compile(r"\b(?:add|create|make|remember to|put .* on my list|i need to|i have to)\b|(?:شامل کرو|یاد رکھنا|مجھے .* کرنا ہے|जोड़ो|शामिल करो)", re.I)
_TASK_COMPLETE = re.compile(r"\b(?:mark|set)\b.{0,60}\b(?:done|complete|completed|finished)\b|\b(?:i (?:already )?(?:finished|completed|did|handled))\b|(?:مکمل ہوگیا|کر لیا|ہو گیا)", re.I)
_CURRENT = re.compile(r"\b(?:latest|current|today's|recent)\s+(?:news|research|updates?)\b|\b(?:latest|current)\s+(?:ai|technology)\s+(?:news|research)\b|\bwhat(?:'s| is) happening (?:today|now)\b|\bwhat(?:'s| is) happening in .{1,40} today\b|(?:تازہ خبریں|آج کی خبر|تازہ تحقیق)", re.I)
_WEB_RESEARCH = re.compile(r"\b(?:research|find|search for|look up)\b.{0,70}\b(?:ai|internships?|jobs?|research|opportunities|technology|papers?)\b|\b(?:internships?|jobs?|opportunities)\b.{0,30}\b(?:find|search|research)\b", re.I)
_CALENDAR = re.compile(r"\b(?:calendar|meetings?|appointments?)\b|(?:کیلنڈر|میٹنگز)", re.I)
_VIDEO = re.compile(r"\b(?:youtube|video)\b|(?:ویڈیو|वीडियो)", re.I)
_SOCIAL = re.compile(r"\b(?:instagram|facebook|threads|captions?|social posts?|posts?)\b|(?:پوسٹ|कैप्शन)", re.I)
_FOLLOW_UP = re.compile(r"\b(?:that one|the second|second one|tell me more|more about it|what about the second)\b|(?:دوسرا|اس کے بارے میں)", re.I)
_AFFIRMATIVE = re.compile(r"^(?:yes|yeah|yep|sure|please do|go ahead|haan|han|جی|ہاں|हाँ|हां)[.! ]*$", re.I)
_CONFIRMED = re.compile(
    r"\b(?:i(?:'ve| have)\s+)?(?:already\s+)?(?P<verb>verified|finished|completed|handled|submitted|sent|replied to|paid|booked|applied to)\s+(?:my\s+|the\s+)?(?P<entity>[^.!?\n]{3,180})",
    re.I,
)
_NOT_CONFIRMED = re.compile(r"\b(?:i have not|i haven't|not yet|still need to|haven't)\s+(?P<verb>verified|finished|completed|handled|submitted|sent|replied to|paid|booked|applied to)\s+(?:my\s+|the\s+)?(?P<entity>[^.!?\n]{3,180})", re.I)
_GOAL = re.compile(r"\b(?:my goal is to|i want to|i plan to|i'd like to|i would like to)\s+([^.!?\n]{4,180})", re.I)
_PREFERENCE = re.compile(r"\b(?:i prefer|i like|please always|i'd rather)\s+([^.!?\n]{4,180})", re.I)
_COMMITMENT = re.compile(r"\b(?:i need to|i have to|i promised to|i committed to)\s+([^.!?\n]{4,180})", re.I)
_STOP = {"already", "about", "after", "before", "complete", "completed", "email", "finished", "from", "have", "need", "that", "the", "this", "to", "with", "yet"}
_SENSITIVE_MEMORY = re.compile(r"\b(?:password|passcode|one[- ]time code|\botp\b|api key|access token|private key|credit card number|bank account number|social security number)\b", re.I)


def recognize_intent(
    text: str,
    *,
    previous_capability: dict[str, Any] | None = None,
) -> IntentResult:
    """Return a validated internal intent without authorizing external effects."""
    message = (text or "").strip()
    previous = previous_capability or {}
    if previous.get("type") == "email_summary" and previous.get("email_reply_confirmation") and _AFFIRMATIVE.search(message):
        return IntentResult("email.reply.draft", {}, True, ("gmail", "sarvam"), False, 0.9)
    if previous.get("type") == "email_draft" and _EMAIL_REVISE.search(message):
        return IntentResult("email.draft.revise", {}, True, ("sarvam",), False, 0.96)
    if previous.get("type") == "email_summary" and _FOLLOW_UP.search(message):
        return IntentResult("email.message.follow_up", {}, True, ("gmail",), False, 0.88)
    if _CURRENT.search(message) or _WEB_RESEARCH.search(message):
        return IntentResult("research.current", {}, False, ("web_search",), False, 0.97)
    if _CALENDAR.search(message):
        return IntentResult("calendar.retrieve", {}, False, ("calendar",), False, 0.9)
    if _EMAIL_DRAFTS.search(message):
        return IntentResult("email.drafts.retrieve", {"folder": "drafts"}, False, ("gmail",), False, 0.96)
    if _EMAIL_REPLY.search(message):
        return IntentResult("email.reply.draft", {}, True, ("gmail", "sarvam"), False, 0.95)
    if _EMAIL.search(message):
        return IntentResult("email.search" if re.search(r"\b(?:find|search|look for)\b", message, re.I) else "email.summary", {}, True, ("gmail", "sarvam"), False, 0.86)
    if _VIDEO.search(message):
        return IntentResult("video.analyze", {}, True, ("video_metadata", "sarvam"), False, 0.9)
    if _SOCIAL.search(message):
        return IntentResult("social.draft", {}, True, ("sarvam",), False, 0.86)
    if _TASK_PRIORITY.search(message):
        return IntentResult("task.prioritize", {}, True, ("tasks",), False, 0.94)
    if _TASK_LIST.search(message):
        return IntentResult("task.retrieve", {}, False, ("tasks",), False, 0.9)
    if _TASK_COMPLETE.search(message):
        return IntentResult("task.complete.confirm", {}, True, ("tasks", "memory"), False, 0.9)
    if _TASK_CREATE.search(message):
        return IntentResult("task.create.propose", {}, True, ("tasks",), True, 0.78)
    if previous.get("context_type") or previous.get("capability"):
        return IntentResult("conversation.follow_up", {}, True, (), False, 0.62)
    return IntentResult("conversation.general", {}, False, (), False, 0.7)


def intent_dict(intent: IntentResult) -> dict[str, Any]:
    result = asdict(intent)
    result["tools_required"] = list(intent.tools_required)
    return result


def _entity_key(entity: str) -> str:
    normalized = unicodedata.normalize("NFKC", entity).casefold()
    words = re.findall(r"[\w]+", normalized, flags=re.UNICODE)
    return " ".join(words)


def remember_outcome(
    *,
    user_id: str,
    entity: str,
    status: str,
    source: str,
    memory_type: str = "outcome",
    source_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Upsert concise, non-sensitive facts; never save raw message/email bodies."""
    clean_entity = " ".join((entity or "").split()).strip(" .,:;!?")[:180]
    clean_entity = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email address]", clean_entity)
    if _SENSITIVE_MEMORY.search(clean_entity):
        return None
    key = _entity_key(clean_entity)
    if not clean_entity or not key or source not in {"user_confirmation", "system_verified", "conversation_decision"}:
        return None
    initialize_database()
    now = datetime.now(timezone.utc).isoformat()
    safe_details = {
        str(key)[:40]: str(value)[:180]
        for key, value in (details or {}).items()
        if isinstance(value, (str, int, float, bool))
    }
    with get_connection() as connection:
        connection.execute(
            """INSERT INTO outcome_memories
               (id,user_id,entity_key,entity,memory_type,status,source,source_id,details_json,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(user_id,entity_key,memory_type) DO UPDATE SET
                 entity=excluded.entity,status=excluded.status,source=excluded.source,
                 source_id=excluded.source_id,details_json=excluded.details_json,updated_at=excluded.updated_at""",
            (str(uuid4()), user_id, key, clean_entity, memory_type, status, source, source_id,
             json.dumps(safe_details, ensure_ascii=False), now, now),
        )
        row = connection.execute(
            "SELECT * FROM outcome_memories WHERE user_id=? AND entity_key=? AND memory_type=?",
            (user_id, key, memory_type),
        ).fetchone()
    result = dict(row)
    result["details"] = json.loads(result.pop("details_json"))
    return result


def observe_user_outcome(user_id: str, text: str, source_id: str | None = None) -> dict[str, Any] | None:
    """Capture only explicit completion or explicit not-yet-completed statements."""
    message = (text or "").strip()
    pending = _NOT_CONFIRMED.search(message)
    match = pending or _CONFIRMED.search(message)
    if not match:
        return None
    verb = match.group("verb").casefold()
    entity = f"{verb} {match.group('entity').strip()}"
    status = "pending" if pending else "completed"
    return remember_outcome(
        user_id=user_id,
        entity=entity,
        status=status,
        source="user_confirmation",
        source_id=source_id,
        details={"confirmation": "explicit user statement"},
    )


def observe_user_facts(user_id: str, text: str, source_id: str | None = None) -> list[dict[str, Any]]:
    """Capture concise goals, preferences, and commitments without retaining transcripts."""
    message = (text or "").strip()
    observations: list[tuple[re.Pattern[str], str, str]] = [
        (_GOAL, "goal", "active"),
        (_PREFERENCE, "preference", "active"),
        (_COMMITMENT, "commitment", "pending"),
    ]
    saved = []
    for pattern, memory_type, status in observations:
        match = pattern.search(message)
        if not match:
            continue
        memory = remember_outcome(
            user_id=user_id,
            entity=match.group(1),
            memory_type=memory_type,
            status=status,
            source="user_confirmation",
            source_id=source_id,
            details={"evidence": "explicit user statement"},
        )
        if memory:
            saved.append(memory)
    return saved


def retrieve_relevant_memories(user_id: str, query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Return compact records with lexical relevance; never retrieve credentials or bodies."""
    initialize_database()
    query_terms = {word for word in _entity_key(query).split() if len(word) > 2 and word not in _STOP}
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id,entity,memory_type,status,source,updated_at FROM outcome_memories WHERE user_id=? ORDER BY updated_at DESC LIMIT 100",
            (user_id,),
        ).fetchall()
    memories = [dict(row) for row in rows]
    status_question = bool(re.search(r"\b(?:pending|what(?:'s| is) left|what remains|still need|already done)\b|(?:باقی|زیر التوا)", query, re.I))
    if not query_terms or status_question:
        return memories[:limit]
    ranked = []
    for memory in memories:
        terms = set(_entity_key(memory["entity"]).split())
        overlap = len(query_terms & terms)
        if overlap:
            ranked.append((overlap, memory["updated_at"], memory))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in ranked[:limit]]


def memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    lines = [
        f"- {item['entity']}: type={item.get('memory_type', 'outcome')}; status={item['status']}; evidence={item['source']}"
        for item in memories[:8]
    ]
    return "Relevant persisted user outcomes (use as facts; respect evidence level):\n" + "\n".join(lines)


def task_quality_findings(tasks: list[dict[str, Any]]) -> dict[str, list[Any]]:
    active = [task for task in tasks if task.get("status") in {"pending", "in_progress"}]
    normalized = [(task, _entity_key(str(task.get("description", "")))) for task in active]
    vague = [
        str(task.get("description", "")) for task, key in normalized
        if len(key.split()) < 2 or key in {"happy", "search it", "explore latest posts", "do it", "work"}
    ]
    duplicates: list[tuple[str, str]] = []
    for index, (left, left_key) in enumerate(normalized):
        left_terms = set(left_key.split()) - _STOP - {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
        for right, right_key in normalized[index + 1:]:
            right_terms = set(right_key.split()) - _STOP - {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
            if not left_terms or not right_terms:
                continue
            similarity = len(left_terms & right_terms) / len(left_terms | right_terms)
            if similarity >= 0.72:
                duplicates.append((str(left.get("description", "")), str(right.get("description", ""))))
    return {"possible_duplicates": duplicates, "vague_tasks": vague}


def extract_task_objective(text: str) -> str:
    """Remove task-creation framing and a small set of explicit due-date phrases."""
    value = (text or "").strip()
    value = re.sub(r"^(?:please\s+)?(?:add|create|make|put)\s+", "", value, flags=re.I)
    value = re.sub(r"\s+(?:to my (?:task )?list|on my (?:task )?list)$", "", value, flags=re.I)
    value = re.sub(r"\s+(?:for|by)\s+(?:tomorrow|today|tonight|next week|this week|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", "", value, flags=re.I)
    return value.strip(" .!?\"")[:2000]


def extract_task_due_at(text: str) -> str | None:
    """Parse only unambiguous natural date phrases for task proposals."""
    message = (text or "").casefold()
    local_now = datetime.now(ZoneInfo("Asia/Kolkata"))
    if re.search(r"\b(today|tonight)\b|आज", message):
        due_date = local_now.date()
    elif re.search(r"\btomorrow\b|कल", message):
        due_date = (local_now + timedelta(days=1)).date()
    else:
        return None
    return datetime.combine(due_date, datetime_time(23, 59), tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc).isoformat()


def match_task(tasks: list[dict[str, Any]], text: str) -> dict[str, Any] | None:
    """Return one clearly matching task; tied/weak matches remain ambiguous."""
    query_terms = {word for word in _entity_key(text).split() if len(word) > 2 and word not in _STOP}
    if not query_terms:
        return None
    ranked: list[tuple[float, dict[str, Any]]] = []
    for task in tasks:
        terms = {word for word in _entity_key(str(task.get("description", ""))).split() if len(word) > 2 and word not in _STOP}
        if not terms:
            continue
        score = len(query_terms & terms) / len(query_terms | terms)
        if score >= 0.45:
            ranked.append((score, task))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
        return None
    return ranked[0][1]


def confirm_task_completion(user_id: str, tasks: list[dict[str, Any]], text: str) -> dict[str, Any] | None:
    """Record an explicit user completion as user-confirmed, never system-verified."""
    task = match_task(tasks, text)
    if not task:
        return None
    if task.get("status") != "completed":
        changed = update_task_status(str(task["id"]), "completed")
        if changed is None:
            return None
    remember_outcome(
        user_id=user_id,
        entity=str(task.get("description", "")),
        status="completed",
        source="user_confirmation",
        source_id=str(task.get("id", "")) or None,
        details={"completion_evidence": "explicit user confirmation"},
    )
    return task
