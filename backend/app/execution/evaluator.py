from dataclasses import dataclass, field

from app.execution.models import ExecutionPlan, ExecutionResult


@dataclass
class EvaluationReport:
    execution_id: str
    passed: bool
    issues: list[str] = field(default_factory=list)


class ExecutionEvaluator:
    """
    Independently validate execution traces against their original plans.

    This evaluator is read-only. It does not execute tools,
    modify application data, or initiate retries.
    """

    def evaluate(
        self,
        plan: ExecutionPlan,
        result: ExecutionResult,
    ) -> EvaluationReport:

        issues: list[str] = []

        def add_issue(message: str) -> None:
            issues.append(message)

        # 1. Execution identity
        if result.execution_id != plan.execution_id:
            add_issue("execution_id does not match the original plan.")

        # 2. Planned step count
        expected_total = len(plan.steps)

        if result.total_steps != expected_total:
            add_issue("total_steps does not match the execution plan.")

        # 3. Execution trace must not be empty
        if not result.step_results:
            add_issue("Execution trace contains no step results.")

        # 4. Validate step ordering, identity and outcomes
        completed = 0
        failed = 0
        failure_seen = False

        for position, step_result in enumerate(result.step_results):

            if position >= expected_total:
                add_issue("Execution trace contains unexpected extra steps.")
                break

            expected_step = plan.steps[position]

            # Step index must match its position in the plan.
            if step_result.step_index != position:
                add_issue(
                    f"Invalid step index at position {position}."
                )

            # Tool identity must match.
            if step_result.tool_name != expected_step.tool_name:
                add_issue(
                    f"Tool name mismatch at step {position}."
                )

            # No steps should execute after a failure.
            if failure_seen:
                add_issue(
                    f"Step {position} appears after an earlier failure."
                )

            # Validate outcome consistency.
            if step_result.success:
                completed += 1

                if step_result.error is not None:
                    add_issue(
                        f"Successful step {position} contains an error."
                    )

                if (
                    step_result.result is not None
                    and step_result.result.get("success") is False
                ):
                    add_issue(
                        f"Successful step {position} contains a failed tool result."
                    )
                if expected_step.expected_result is not None:
                    if step_result.result is None or not _contains_expected(step_result.result, expected_step.expected_result):
                        add_issue(f"Step {position} result does not satisfy its planned outcome contract.")
                    else:
                        step_result.verification_status = "passed"
                        step_result.verification_evidence = {"matched_fields": expected_step.expected_result}

            else:
                failed += 1
                failure_seen = True

                if not step_result.error:
                    add_issue(
                        f"Failed step {position} has no error information."
                    )

                if (
                    step_result.result is not None
                    and step_result.result.get("success") is True
                ):
                    add_issue(
                        f"Failed step {position} contains a successful tool result."
                    )

        # 5. Validate counters
        if result.completed_steps != completed:
            add_issue("completed_steps counter is inconsistent.")

        if result.failed_steps != failed:
            add_issue("failed_steps counter is inconsistent.")

        # 6. Validate execution status
        if failed > 0:
            expected_status = "failed"
        elif completed == expected_total:
            expected_status = "completed"
        else:
            expected_status = None

        if expected_status is None:
            add_issue(
                "Execution ended without completing the plan or recording a failure."
            )
        elif result.status != expected_status:
            add_issue("Execution status is inconsistent with step results.")

        # 7. Only one failure is permitted because the engine
        # stops execution immediately after its first failure.
        if failed > 1:
            add_issue("Multiple failed steps violate stop-on-first-failure behavior.")

        return EvaluationReport(
            execution_id=plan.execution_id,
            passed=len(issues) == 0,
            issues=issues,
        )


def _contains_expected(actual: dict, expected: dict) -> bool:
    for key, wanted in expected.items():
        if key not in actual:
            return False
        observed = actual[key]
        if isinstance(wanted, dict):
            if not isinstance(observed, dict) or not _contains_expected(observed, wanted):
                return False
        elif observed != wanted:
            return False
    return True
