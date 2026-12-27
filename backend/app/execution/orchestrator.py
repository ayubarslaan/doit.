from dataclasses import dataclass, field

from app.execution.diagnosis import (
    ExecutionDiagnoser,
    FailureDiagnosis,
)
from app.execution.engine import ExecutionEngine
from app.execution.evaluator import (
    EvaluationReport,
    ExecutionEvaluator,
)
from app.execution.models import (
    ExecutionPlan,
    ExecutionResult,
    StepResult,
)
from app.execution.recovery import (
    RecoveryDecision,
    RecoveryPolicy,
)


@dataclass
class RetryAttempt:
    execution_id: str
    step_index: int
    tool_name: str
    attempt_number: int
    success: bool
    error: str | None
    error_type: str | None
    outcome_uncertain: bool
    recovery_reason: str


@dataclass
class OrchestrationResult:
    execution_result: ExecutionResult
    evaluation_report: EvaluationReport
    status: str
    retry_history: list[RetryAttempt] = field(default_factory=list)
    diagnoses: list[FailureDiagnosis] = field(default_factory=list)
    recovery_decisions: list[RecoveryDecision] = field(default_factory=list)


class ExecutionOrchestrator:
    """Coordinate execution, evaluation, diagnosis and bounded recovery."""

    def __init__(
        self,
        engine: ExecutionEngine | None = None,
        evaluator: ExecutionEvaluator | None = None,
        diagnoser: ExecutionDiagnoser | None = None,
        recovery_policy: RecoveryPolicy | None = None,
    ):
        self.engine = engine or ExecutionEngine()
        self.evaluator = evaluator or ExecutionEvaluator()
        self.diagnoser = diagnoser or ExecutionDiagnoser()
        self.recovery_policy = recovery_policy or RecoveryPolicy()

    def execute(self, plan: ExecutionPlan, *, checkpoint_results: list[StepResult] | None = None,
                on_step_start=None, on_step_result=None) -> OrchestrationResult:
        step_results: list[StepResult] = list(checkpoint_results or [])
        if step_results:
            from app.execution.recovery import RecoveryPolicy
            if len(step_results) >= len(plan.steps):
                raise ValueError("No unfinished workflow steps remain to resume.")
            for index, result in enumerate(step_results):
                if (index >= len(plan.steps) or result.step_index != index
                        or result.tool_name != plan.steps[index].tool_name or not result.success
                        or result.tool_name not in RecoveryPolicy.READ_ONLY_TOOLS):
                    raise ValueError("Only a contiguous successful read-only checkpoint can be resumed.")
        retry_history: list[RetryAttempt] = []
        diagnoses: list[FailureDiagnosis] = []
        recovery_decisions: list[RecoveryDecision] = []

        for index, step in enumerate(plan.steps[len(step_results):], start=len(step_results)):
            if on_step_start:
                on_step_start(index, step)
            step_result = self.engine.execute_step(step, index)
            step_results.append(step_result)
            if on_step_result:
                on_step_result(step_result, 0)

            if step_result.success:
                continue

            result = self._build_execution_result(plan, step_results)
            report = self.evaluator.evaluate(plan, result)

            if not report.passed:
                return self._make_result(
                    result, report, "evaluation_failed",
                    retry_history, diagnoses, recovery_decisions,
                )

            retry_count = 0

            while not step_results[-1].success:
                diagnosis = self.diagnoser.diagnose(plan, result)

                if diagnosis is None:
                    break

                diagnoses.append(diagnosis)

                if (
                    diagnosis.execution_id != plan.execution_id
                    or diagnosis.step_index != index
                    or diagnosis.tool_name != step.tool_name
                ):
                    break

                decision = self.recovery_policy.decide(
                    diagnosis,
                    retry_attempt=retry_count,
                )
                recovery_decisions.append(decision)

                if not decision.allowed:
                    break

                retry_count += 1
                if on_step_start:
                    on_step_start(index, step)
                retry_result = self.engine.execute_step(step, index)

                retry_history.append(
                    RetryAttempt(
                        execution_id=plan.execution_id,
                        step_index=index,
                        tool_name=step.tool_name,
                        attempt_number=retry_count,
                        success=retry_result.success,
                        error=retry_result.error,
                        error_type=retry_result.error_type,
                        outcome_uncertain=diagnosis.outcome_uncertain,
                        recovery_reason=decision.reason,
                    )
                )

                # Replace the failed result; never duplicate its step index.
                step_results[-1] = retry_result
                if on_step_result:
                    on_step_result(retry_result, retry_count)
                result = self._build_execution_result(plan, step_results)

                # A successful retry allows the outer loop to continue.
                if retry_result.success:
                    break

                # Validate a failed retry before considering another retry.
                report = self.evaluator.evaluate(plan, result)

                if not report.passed:
                    return self._make_result(
                        result, report, "evaluation_failed",
                        retry_history, diagnoses, recovery_decisions,
                    )

            if not step_results[-1].success:
                return self._make_result(
                    result, report, "failed",
                    retry_history, diagnoses, recovery_decisions,
                )

        final_result = self._build_execution_result(plan, step_results)
        final_report = self.evaluator.evaluate(plan, final_result)

        return self._make_result(
            final_result,
            final_report,
            "completed" if final_report.passed else "evaluation_failed",
            retry_history,
            diagnoses,
            recovery_decisions,
        )

    @staticmethod
    def _build_execution_result(
        plan: ExecutionPlan,
        step_results: list[StepResult],
    ) -> ExecutionResult:
        completed_steps = sum(
            1 for step in step_results if step.success
        )
        failed_steps = sum(
            1 for step in step_results if not step.success
        )

        return ExecutionResult(
            execution_id=plan.execution_id,
            status="failed" if failed_steps else "completed",
            total_steps=len(plan.steps),
            completed_steps=completed_steps,
            failed_steps=failed_steps,
            step_results=list(step_results),
        )

    @staticmethod
    def _make_result(
        execution_result: ExecutionResult,
        evaluation_report: EvaluationReport,
        status: str,
        retry_history: list[RetryAttempt],
        diagnoses: list[FailureDiagnosis],
        recovery_decisions: list[RecoveryDecision],
    ) -> OrchestrationResult:
        return OrchestrationResult(
            execution_result=execution_result,
            evaluation_report=evaluation_report,
            status=status,
            retry_history=list(retry_history),
            diagnoses=list(diagnoses),
            recovery_decisions=list(recovery_decisions),
        )
