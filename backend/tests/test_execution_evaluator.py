from app.execution.models import (
    ExecutionPlan,
    ExecutionResult,
    StepResult,
)


def create_plan():
    return ExecutionPlan(
        execution_id="execution-123",
        steps=[
            {"tool_name": "first_tool"},
            {"tool_name": "second_tool"},
        ],
    )


def create_successful_result():
    return ExecutionResult(
        execution_id="execution-123",
        status="completed",
        total_steps=2,
        completed_steps=2,
        failed_steps=0,
        step_results=[
            StepResult(
                step_index=0,
                tool_name="first_tool",
                success=True,
                result={"success": True},
            ),
            StepResult(
                step_index=1,
                tool_name="second_tool",
                success=True,
                result={"success": True},
            ),
        ],
    )


def test_valid_execution_passes_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    report = ExecutionEvaluator().evaluate(
        create_plan(), create_successful_result()
    )

    assert report.passed is True
    assert report.issues == []


def test_valid_partial_execution_with_failure_passes_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = ExecutionResult(
        execution_id="execution-123",
        status="failed",
        total_steps=2,
        completed_steps=1,
        failed_steps=1,
        step_results=[
            StepResult(
                step_index=0,
                tool_name="first_tool",
                success=True,
                result={"success": True},
            ),
            StepResult(
                step_index=1,
                tool_name="second_tool",
                success=False,
                error="Simulated failure",
            ),
        ],
    )

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is True
    assert report.issues == []


def test_execution_id_mismatch_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.execution_id = "different-id"

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False
    assert any("execution_id" in issue for issue in report.issues)


def test_incorrect_total_steps_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.total_steps = 3

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_incorrect_counters_fail_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.completed_steps = 1

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_missing_step_result_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.step_results = result.step_results[:1]
    result.completed_steps = 1

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_duplicate_step_indices_fail_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.step_results[1].step_index = 0

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_wrong_tool_name_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.step_results[0].tool_name = "unexpected_tool"

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_incorrect_status_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.status = "failed"

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_steps_after_failure_fail_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = ExecutionResult(
        execution_id="execution-123",
        status="failed",
        total_steps=2,
        completed_steps=1,
        failed_steps=1,
        step_results=[
            StepResult(
                step_index=0,
                tool_name="first_tool",
                success=False,
                error="Simulated failure",
            ),
            StepResult(
                step_index=1,
                tool_name="second_tool",
                success=True,
                result={"success": True},
            ),
        ],
    )

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False


def test_empty_execution_trace_fails_evaluation():
    from app.execution.evaluator import ExecutionEvaluator

    result = create_successful_result()
    result.step_results = []
    result.completed_steps = 0
    result.failed_steps = 0

    report = ExecutionEvaluator().evaluate(create_plan(), result)

    assert report.passed is False