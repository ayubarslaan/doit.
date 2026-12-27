import pytest
from pydantic import ValidationError

from app.execution.engine import ExecutionEngine
from app.execution.models import ExecutionPlan


def successful_tool(value: str) -> dict:
    return {"success": True, "value": value}


def failing_tool() -> dict:
    return {"success": False, "error": "Simulated failure."}


def test_successful_execution():
    engine = ExecutionEngine(tools=[successful_tool])

    plan = ExecutionPlan(
        steps=[
            {
                "tool_name": "successful_tool",
                "arguments": {"value": "hello"},
            }
        ]
    )

    result = engine.execute(plan)

    assert result.status == "completed"
    assert result.completed_steps == 1
    assert result.failed_steps == 0
    assert result.step_results[0].result["value"] == "hello"


def test_unknown_tool_is_rejected():
    engine = ExecutionEngine(tools=[successful_tool])

    plan = ExecutionPlan(
        steps=[{"tool_name": "unknown_tool"}]
    )

    result = engine.execute(plan)

    assert result.status == "failed"
    assert result.failed_steps == 1
    assert "not registered" in result.step_results[0].error


def test_invalid_arguments_are_rejected_before_execution():
    engine = ExecutionEngine(tools=[successful_tool])

    plan = ExecutionPlan(
        steps=[
            {
                "tool_name": "successful_tool",
                "arguments": {"unexpected": "value"},
            }
        ]
    )

    result = engine.execute(plan)

    assert result.status == "failed"
    assert result.completed_steps == 0
    assert result.failed_steps == 1


def test_tool_failure_stops_execution():
    execution_log = []

    def first_tool():
        execution_log.append("first")
        return {"success": True}

    def second_tool():
        execution_log.append("second")
        return {"success": False, "error": "Failure"}

    def third_tool():
        execution_log.append("third")
        return {"success": True}

    engine = ExecutionEngine(
        tools=[first_tool, second_tool, third_tool]
    )

    plan = ExecutionPlan(
        steps=[
            {"tool_name": "first_tool"},
            {"tool_name": "second_tool"},
            {"tool_name": "third_tool"},
        ]
    )

    result = engine.execute(plan)

    assert result.status == "failed"
    assert result.completed_steps == 1
    assert result.failed_steps == 1
    assert execution_log == ["first", "second"]


def test_tool_exception_is_captured():
    def broken_tool():
        raise RuntimeError("Unexpected failure")

    engine = ExecutionEngine(tools=[broken_tool])

    plan = ExecutionPlan(
        steps=[{"tool_name": "broken_tool"}]
    )

    result = engine.execute(plan)

    assert result.status == "failed"
    assert "RuntimeError" in result.step_results[0].error


def test_duplicate_tool_registration_is_rejected():
    with pytest.raises(ValueError, match="Duplicate tool registration"):
        ExecutionEngine(tools=[successful_tool, successful_tool])


def test_execution_plan_rejects_more_than_ten_steps():
    with pytest.raises(ValidationError):
        ExecutionPlan(
            steps=[
                {"tool_name": "successful_tool"}
                for _ in range(11)
            ]
        )


def test_execution_plan_rejects_empty_steps():
    with pytest.raises(ValidationError):
        ExecutionPlan(steps=[])

def test_default_engine_registers_application_tools():
    engine = ExecutionEngine()

    assert len(engine.tools) == 14
    assert "create_task_tool" in engine.tools
    assert "create_reminder_tool" in engine.tools
    assert "create_social_content" in engine.tools
    assert "list_emails_tool" in engine.tools


def test_non_dictionary_tool_result_is_rejected():
    def invalid_tool():
        return "invalid response"

    engine = ExecutionEngine(tools=[invalid_tool])
    plan = ExecutionPlan(steps=[{"tool_name": "invalid_tool"}])

    result = engine.execute(plan)

    assert result.status == "failed"
    assert result.failed_steps == 1
    assert "must return dictionary" in result.step_results[0].error

    
def test_execute_step_success():
    engine = ExecutionEngine(tools=[successful_tool])

    step = {
        "tool_name": "successful_tool",
        "arguments": {"value": "hello"},
    }

    from app.execution.models import ExecutionStep
    result = engine.execute_step(ExecutionStep(**step), 3)

    assert result.success is True
    assert result.step_index == 3
    assert result.tool_name == "successful_tool"
    assert result.result["value"] == "hello"


def test_execute_step_unknown_tool():
    engine = ExecutionEngine(tools=[successful_tool])

    from app.execution.models import ExecutionStep
    result = engine.execute_step(
        ExecutionStep(tool_name="unknown_tool"),
        2,
    )

    assert result.success is False
    assert result.step_index == 2
    assert result.error_type == "ToolNotRegistered"


def test_execute_step_invalid_arguments():
    engine = ExecutionEngine(tools=[successful_tool])

    from app.execution.models import ExecutionStep
    result = engine.execute_step(
        ExecutionStep(
            tool_name="successful_tool",
            arguments={"unexpected": "value"},
        ),
        0,
    )

    assert result.success is False
    assert result.error_type == "TypeError"


def test_execute_step_structured_failure():
    engine = ExecutionEngine(tools=[failing_tool])

    from app.execution.models import ExecutionStep
    result = engine.execute_step(
        ExecutionStep(tool_name="failing_tool"),
        1,
    )

    assert result.success is False
    assert result.error == "Simulated failure."
    assert result.result["success"] is False


def test_execute_step_exception():
    def broken_tool():
        raise RuntimeError("Unexpected failure")

    engine = ExecutionEngine(tools=[broken_tool])

    from app.execution.models import ExecutionStep
    result = engine.execute_step(
        ExecutionStep(tool_name="broken_tool"),
        0,
    )

    assert result.success is False
    assert result.error_type == "RuntimeError"
    assert "Unexpected failure" in result.error


def test_execute_step_rejects_non_dictionary_result():
    def invalid_tool():
        return "invalid response"

    engine = ExecutionEngine(tools=[invalid_tool])

    from app.execution.models import ExecutionStep
    result = engine.execute_step(
        ExecutionStep(tool_name="invalid_tool"),
        0,
    )

    assert result.success is False
    assert result.error_type == "TypeError"
    assert "must return dictionary" in result.error
