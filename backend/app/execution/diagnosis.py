from dataclasses import dataclass, field
from typing import Any

from app.execution.models import ExecutionPlan, ExecutionResult


@dataclass
class FailureDiagnosis:
    execution_id: str
    step_index: int
    tool_name: str
    category: str
    reason: str
    retryable: bool = False
    outcome_uncertain: bool = False
    evidence: list[str] = field(default_factory=list)


class ExecutionDiagnoser:
    """Classifies execution failures without executing or modifying anything."""

    CATEGORIES = {
        "VALIDATION",
        "AUTHENTICATION",
        "PERMISSION",
        "RESOURCE_NOT_FOUND",
        "RATE_LIMIT",
        "TRANSIENT_SERVICE",
        "NETWORK",
        "PROVIDER_RESPONSE",
        "EXECUTION",
        "UNKNOWN",
    }

    EXCEPTION_CATEGORIES = {
        "ValueError": "VALIDATION",
        "PermissionError": "PERMISSION",
        "FileNotFoundError": "RESOURCE_NOT_FOUND",
        "TimeoutError": "TRANSIENT_SERVICE",
        "ConnectionError": "NETWORK",
        "ToolNotRegistered": "EXECUTION",
    }

    RETRYABLE_EXCEPTION_TYPES = {
        "TimeoutError",
        "ConnectionError",
    }

    def diagnose(
        self,
        plan: ExecutionPlan,
        result: ExecutionResult,
    ) -> FailureDiagnosis | None:

        if result.status != "failed":
            return None

        failed_steps = [
            step for step in result.step_results
            if not step.success
        ]

        if not failed_steps:
            return FailureDiagnosis(
                execution_id=result.execution_id,
                step_index=-1,
                tool_name="unknown",
                category="UNKNOWN",
                reason="Execution failed without a recorded failed step.",
                evidence=[
                    "Execution status is failed, but no failed step exists."
                ],
            )

        failed_step = failed_steps[0]

        evidence = [
            f"Failed step index: {failed_step.step_index}",
            f"Tool name: {failed_step.tool_name}",
        ]

        if failed_step.error_type:
            evidence.append(
                f"Exception type: {failed_step.error_type}"
            )

        if failed_step.error:
            evidence.append(
                f"Recorded error: {failed_step.error}"
            )

        # ExecutionStep has no index field.
        # Its position in plan.steps corresponds to StepResult.step_index.
        planned_step = (
            plan.steps[failed_step.step_index]
            if 0 <= failed_step.step_index < len(plan.steps)
            else None
        )

        if planned_step is None:
            evidence.append(
                "No matching step was found in the execution plan."
            )
        elif planned_step.tool_name != failed_step.tool_name:
            evidence.append(
                "Planned tool name does not match the executed tool name."
            )

        category = "UNKNOWN"
        retryable = False
        outcome_uncertain = False

        if failed_step.error_type:
            category = self.EXCEPTION_CATEGORIES.get(
                failed_step.error_type,
                "UNKNOWN",
            )

            retryable = (
                failed_step.error_type
                in self.RETRYABLE_EXCEPTION_TYPES
            )

            outcome_uncertain = (
                failed_step.error_type != "ToolNotRegistered"
            )

        elif isinstance(failed_step.result, dict):
            metadata: dict[str, Any] = failed_step.result

            declared_category = metadata.get("category")
            if (
                isinstance(declared_category, str)
                and declared_category in self.CATEGORIES
            ):
                category = declared_category

            declared_retryable = metadata.get("retryable")
            if isinstance(declared_retryable, bool):
                retryable = declared_retryable

            declared_uncertain = metadata.get("outcome_uncertain")
            if isinstance(declared_uncertain, bool):
                outcome_uncertain = declared_uncertain
            else:
                outcome_uncertain = True

            error_code = metadata.get("error_code")
            if isinstance(error_code, str):
                evidence.append(
                    f"Tool error code: {error_code}"
                )

            structured_error = metadata.get("error")
            if isinstance(structured_error, str):
                evidence.append(
                    f"Tool-reported error: {structured_error}"
                )

        reason = (
            failed_step.error
            or (
                failed_step.result.get("error")
                if isinstance(failed_step.result, dict)
                and isinstance(
                    failed_step.result.get("error"), str
                )
                else None
            )
            or "The execution step failed."
        )

        if planned_step is None:
            reason += (
                " The corresponding planned step could not be verified."
            )
        elif planned_step.tool_name != failed_step.tool_name:
            reason += (
                " The planned and executed tool identities differ."
            )

        return FailureDiagnosis(
            execution_id=result.execution_id,
            step_index=failed_step.step_index,
            tool_name=failed_step.tool_name,
            category=category,
            reason=reason,
            retryable=retryable,
            outcome_uncertain=outcome_uncertain,
            evidence=evidence,
        )
