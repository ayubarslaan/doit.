import pytest

from app.execution.models import (
    ExecutionPlan,
    ExecutionResult,
    ExecutionStep,
    StepResult,
)
from app.execution.diagnosis import ExecutionDiagnoser


@pytest.fixture
def diagnoser():
    return ExecutionDiagnoser()


@pytest.fixture
def plan():
    return ExecutionPlan(
        execution_id="execution-001",
        steps=[
            ExecutionStep(
                tool_name="create_task_tool",
                arguments={"description": "Test task"},
            ),
            ExecutionStep(
                tool_name="list_tasks_tool",
                arguments={},
            ),
        ],
    )


def make_result(
    *,
    status="failed",
    step_results=None,
    completed_steps=0,
    failed_steps=1,
):
    return ExecutionResult(
        execution_id="execution-001",
        status=status,
        total_steps=2,
        completed_steps=completed_steps,
        failed_steps=failed_steps,
        step_results=step_results or [],
    )


def test_successful_execution_has_no_diagnosis(diagnoser, plan):
    result = make_result(
        status="completed",
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=True,
                result={"success": True},
            ),
            StepResult(
                step_index=1,
                tool_name="list_tasks_tool",
                success=True,
                result={"success": True},
            ),
        ],
        completed_steps=2,
        failed_steps=0,
    )

    assert diagnoser.diagnose(plan, result) is None


def test_value_error_is_validation_failure(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                error="Invalid task description",
                error_type="ValueError",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "VALIDATION"
    assert diagnosis.retryable is False
    assert diagnosis.outcome_uncertain is True
    assert diagnosis.tool_name == "create_task_tool"


def test_permission_error_is_not_retryable(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                error="Permission denied",
                error_type="PermissionError",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "PERMISSION"
    assert diagnosis.retryable is False


def test_timeout_is_potentially_retryable(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=1,
                tool_name="list_tasks_tool",
                success=False,
                error="Operation timed out",
                error_type="TimeoutError",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "TRANSIENT_SERVICE"
    assert diagnosis.retryable is True
    assert diagnosis.outcome_uncertain is True
    assert diagnosis.step_index == 1


def test_unknown_exception_is_classified_conservatively(
    diagnoser,
    plan,
):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                error="Unexpected failure",
                error_type="SomeUnknownException",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "UNKNOWN"
    assert diagnosis.retryable is False


def test_structured_failure_metadata_is_used(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                result={
                    "success": False,
                    "error": "Temporary service failure",
                    "category": "TRANSIENT_SERVICE",
                    "retryable": True,
                    "outcome_uncertain": True,
                    "error_code": "SERVICE_BUSY",
                },
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "TRANSIENT_SERVICE"
    assert diagnosis.retryable is True
    assert diagnosis.outcome_uncertain is True
    assert "Tool error code: SERVICE_BUSY" in diagnosis.evidence


def test_unrecognized_structured_failure_is_unknown(
    diagnoser,
    plan,
):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                result={
                    "success": False,
                    "error": "Something failed",
                },
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "UNKNOWN"
    assert diagnosis.outcome_uncertain is True
    assert diagnosis.retryable is False


def test_failed_execution_without_failed_step_is_handled(
    diagnoser,
    plan,
):
    result = make_result(step_results=[])

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "UNKNOWN"
    assert diagnosis.step_index == -1
    assert diagnosis.tool_name == "unknown"


def test_invalid_step_index_is_handled(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=5,
                tool_name="missing_tool",
                success=False,
                error="Failure",
                error_type="ValueError",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.category == "VALIDATION"
    assert diagnosis.step_index == 5
    assert any(
        "No matching step" in item
        for item in diagnosis.evidence
    )


def test_diagnosis_records_execution_evidence(diagnoser, plan):
    result = make_result(
        step_results=[
            StepResult(
                step_index=0,
                tool_name="create_task_tool",
                success=False,
                error="Invalid input",
                error_type="ValueError",
            )
        ],
    )

    diagnosis = diagnoser.diagnose(plan, result)

    assert diagnosis.execution_id == "execution-001"
    assert diagnosis.step_index == 0
    assert diagnosis.tool_name == "create_task_tool"
    assert len(diagnosis.evidence) >= 3
