from dataclasses import dataclass

from app.execution.diagnosis import FailureDiagnosis


@dataclass
class RecoveryDecision:
    execution_id: str
    step_index: int
    tool_name: str
    allowed: bool
    reason: str
    retry_attempt: int
    max_retries: int
    requires_outcome_verification: bool = False


class RecoveryPolicy:
    """Determines whether a failed operation may safely be retried."""

    DEFAULT_MAX_RETRIES = 2

    READ_ONLY_TOOLS = {
        "get_task_tool",
        "list_tasks_tool",
        "list_reminders_tool",
        "list_emails_tool",
        "get_email_tool",
        "list_social_drafts",
        "evaluate_social_draft",
    }

    NON_RETRYABLE_CATEGORIES = {
        "VALIDATION",
        "AUTHENTICATION",
        "PERMISSION",
        "RESOURCE_NOT_FOUND",
        "EXECUTION",
        "PROVIDER_RESPONSE",
        "UNKNOWN",
    }

    RETRYABLE_CATEGORIES = {
        "TRANSIENT_SERVICE",
        "NETWORK",
        "RATE_LIMIT",
    }

    def __init__(self, max_retries: int = DEFAULT_MAX_RETRIES):
        if not isinstance(max_retries, int) or isinstance(max_retries, bool):
            raise ValueError("max_retries must be an integer.")

        if not 0 <= max_retries <= 5:
            raise ValueError("max_retries must be between 0 and 5.")

        self.max_retries = max_retries

    def decide(
        self,
        diagnosis: FailureDiagnosis,
        retry_attempt: int = 0,
        outcome_verified_absent: bool = False,
    ) -> RecoveryDecision:

        def reject(reason: str) -> RecoveryDecision:
            return RecoveryDecision(
                execution_id=diagnosis.execution_id,
                step_index=diagnosis.step_index,
                tool_name=diagnosis.tool_name,
                allowed=False,
                reason=reason,
                retry_attempt=retry_attempt,
                max_retries=self.max_retries,
            )

        if not isinstance(retry_attempt, int) or isinstance(retry_attempt, bool):
            return reject("Retry attempt must be an integer.")

        if retry_attempt < 0:
            return reject("Retry attempt cannot be negative.")

        if retry_attempt >= self.max_retries:
            return reject("Maximum retry limit reached.")

        if diagnosis.step_index < 0:
            return reject("Invalid failed step index.")

        if diagnosis.category in self.NON_RETRYABLE_CATEGORIES:
            return reject(
                f"Failure category {diagnosis.category} is not retryable."
            )

        if diagnosis.category not in self.RETRYABLE_CATEGORIES:
            return reject("Failure category is not explicitly retryable.")

        if not diagnosis.retryable:
            return reject(
                "Diagnosis does not identify this failure as retryable."
            )

        if diagnosis.tool_name not in self.READ_ONLY_TOOLS:
            return reject(
                "Tool is not allowlisted for automatic retries."
            )

        return RecoveryDecision(
            execution_id=diagnosis.execution_id,
            step_index=diagnosis.step_index,
            tool_name=diagnosis.tool_name,
            allowed=True,
            reason=(
                "Read-only operation failed with an explicitly "
                "retryable error. Retrying cannot duplicate application "
                "state changes."
            ),
            retry_attempt=retry_attempt,
            max_retries=self.max_retries,
            requires_outcome_verification=False,
        )
