import re


PLATFORM_LIMITS = {
    "threads": 500,
}

EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

PHONE_PATTERN = re.compile(
    r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)"
)


def evaluate_social_draft(
    *,
    platform: str,
    content: str,
    source_context: str = "",
) -> dict:
    """Run deterministic safety and basic suitability checks."""

    platform = platform.strip().lower()
    content = content.strip()

    checks = []
    warnings = []

    # Content check
    content_valid = bool(content)

    checks.append({
        "name": "content_present",
        "passed": content_valid,
        "message": (
            "Draft contains content."
            if content_valid
            else "Draft is empty."
        ),
    })

    if not content_valid:
        return {
            "passed": False,
            "status": "rejected",
            "checks": checks,
            "warnings": ["No content available to evaluate."],
            "limitations": [
                "This evaluator cannot establish factual accuracy or originality."
            ],
        }

    # Platform length check
    limit = PLATFORM_LIMITS.get(platform)

    if limit:
        length_valid = len(content) <= limit

        checks.append({
            "name": "platform_length",
            "passed": length_valid,
            "message": (
                f"{len(content)} characters; limit is {limit}."
            ),
        })

        if not length_valid:
            warnings.append(
                f"Draft exceeds the {platform} character limit."
            )
    else:
        checks.append({
            "name": "platform_length",
            "passed": True,
            "message": (
                "No strict character limit configured for this platform."
            ),
        })

    # Privacy checks
    contains_email = bool(EMAIL_PATTERN.search(content))
    contains_phone = bool(PHONE_PATTERN.search(content))

    privacy_passed = not contains_email and not contains_phone

    checks.append({
        "name": "privacy_patterns",
        "passed": privacy_passed,
        "message": (
            "No obvious email or phone-number patterns detected."
            if privacy_passed
            else "Potential personal contact information detected."
        ),
    })

    if contains_email:
        warnings.append("Review the email address before sharing publicly.")

    if contains_phone:
        warnings.append("Review the possible phone number before sharing publicly.")

    # Fact-check limitation
    checks.append({
        "name": "factual_accuracy",
        "passed": None,
        "message": (
            "Automated factual verification is not available. "
            "Manual fact-checking is required."
        ),
    })

    warnings.append(
        "Review factual claims, names, dates, statistics, and achievements."
    )

    # Source context limitation
    if source_context.strip():
        warnings.append(
            "Confirm that all information from the source context "
            "is approved for public sharing."
        )

    failed_checks = any(
        check["passed"] is False
        for check in checks
    )

    return {
        "passed": not failed_checks,
        "status": "needs_review" if warnings else "passed",
        "checks": checks,
        "warnings": warnings,
        "limitations": [
            "This evaluator cannot guarantee factual accuracy, originality, "
            "relevance, or compliance with platform policies."
        ],
    }
