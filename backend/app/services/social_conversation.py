import re

from app.database.store import (
    create_social_conversation,
    get_social_conversation,
    update_social_conversation,
    create_social_draft,
)

from app.services.social_evaluation import evaluate_social_draft


SUPPORTED_PLATFORMS = {
    "instagram",
    "facebook",
    "threads",
}

PLATFORM_ALIASES = {

    "instagram": "instagram",
    "facebook": "facebook",
    "threads": "threads",
}

GENERIC_REQUESTS = {
    "i want to create a social media post",
    "i want a social media post",
    "i want to create a post",
    "i want a draft post",
    "create a post",
    "write a post",
    "draft a post",
    "social media post",
}


def detect_platforms(message: str) -> list[str]:
    """Detect all supported platforms mentioned in a message."""

    detected = []

    for alias, platform in PLATFORM_ALIASES.items():
        pattern = rf"\b{re.escape(alias)}\b"

        if re.search(pattern, message, re.IGNORECASE):
            if platform not in detected:
                detected.append(platform)

    return detected


def extract_topic(message: str) -> str | None:
    """Remove platform names and common drafting instructions."""

    topic = message.lower().strip()

    topic = re.sub(
        r"\b(instagram|facebook|threads)\b",
        "",
        topic,
        flags=re.IGNORECASE,
    )

    topic = re.sub(
        r"\b(i want to create|i want|create|write|draft|make)\b",
        "",
        topic,
    )

    topic = re.sub(
        r"\b(a social media post|a post|social media post|post)\b",
        "",
        topic,
    )

    topic = re.sub(r"\b(for|on|about|regarding|and)\b", "", topic)

    topic = re.sub(r"[^\w\s'-]", " ", topic)
    topic = re.sub(r"\s+", " ", topic).strip()

    if not topic:
        return None

    return topic


def process_social_message(
    *,
    user_id: str,
    message: str,
    conversation_id: str | None = None,
    generator=None,
) -> dict:
    """Process a conversational social content request."""

    if not message or not message.strip():
        raise ValueError("Message cannot be empty.")

    message = message.strip()

    if len(message) > 4000:
        raise ValueError("Message exceeds the allowed length.")

    # Load or create conversation
    if conversation_id:
        conversation = get_social_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            raise ValueError("Conversation not found.")

        state = conversation["state"]

    else:
        state = {}

        conversation = create_social_conversation(
            user_id,
            state,
        )

        conversation_id = conversation["id"]

    # Migrate previous single-platform state if present
    if "platform" in state and "platforms" not in state:
        state["platforms"] = [state.pop("platform")]

    platforms = state.get("platforms", [])

    # Detect requested platforms
    detected_platforms = detect_platforms(message)

    for platform in detected_platforms:
        if platform not in platforms:
            platforms.append(platform)

    state["platforms"] = platforms

    # Collect topic
    if not state.get("topic"):
        normalized_message = message.lower().strip()

        if normalized_message not in GENERIC_REQUESTS:
            topic = extract_topic(message)

            if topic:
                state["topic"] = topic

    # Ask for missing information
    if not state.get("platforms"):
        update_social_conversation(
            conversation_id,
            user_id,
            state,
        )

        return {
            "conversation_id": conversation_id,
            "status": "collecting_information",
            "message": (
                "Which platform should I write for: "
                "Instagram, Facebook, or Threads? "
                "You can choose multiple platforms."
            ),
        }

    if not state.get("topic"):
        update_social_conversation(
            conversation_id,
            user_id,
            state,
        )

        return {
            "conversation_id": conversation_id,
            "status": "collecting_information",
            "message": "What topic would you like the posts to cover?",
        }

    # Load generator only when real generation is required
    if generator is None:
        from app.services.social_content import generate_social_post

        post_generator = generate_social_post
    else:
        post_generator = generator

    # Generate only platforms that do not already have a draft
    generated_platforms = state.get("generated_platforms", [])
    drafts = []

    for platform in platforms:

        if platform in generated_platforms:
            continue

        generated = post_generator(
            platform=platform,
            topic=state["topic"],
            tone=state.get("tone", "natural"),
            instruction=state.get("instruction", ""),
            source_context="",
            context_approved=False,
        )

        content = generated["draft"]

        evaluation = evaluate_social_draft(
            platform=platform,
            content=content,
        )

        draft = create_social_draft(
            conversation_id=conversation_id,
            platform=platform,
            topic=state["topic"],
            content=content,
            evaluation=evaluation,
        )

        drafts.append(draft)

        generated_platforms.append(platform)

    state["generated_platforms"] = generated_platforms
    state["generation_count"] = (
        state.get("generation_count", 0) + len(drafts)
    )

    if drafts:
        state["last_draft_id"] = drafts[-1]["id"]

    update_social_conversation(
        conversation_id,
        user_id,
        state,
    )

    return {
        "conversation_id": conversation_id,
        "status": "draft_generated",
        "message": f"Generated {len(drafts)} platform-specific draft(s).",
        "drafts": drafts,
    }
