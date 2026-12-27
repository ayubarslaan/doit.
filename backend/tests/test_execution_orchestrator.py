from app.execution.models import ExecutionPlan
from app.execution.orchestrator import ExecutionOrchestrator
from app.execution.engine import ExecutionEngine
from app.execution.recovery import RecoveryPolicy


def test_successful_execution_without_retries():
    def first_tool():
        return {"success": True}

    def second_tool():
        return {"success": True}

    engine = ExecutionEngine(tools=[first_tool, second_tool])
    orchestrator = ExecutionOrchestrator(engine=engine)

    plan = ExecutionPlan(
        steps=[
            {"tool_name": "first_tool"},
            {"tool_name": "second_tool"},
        ]
    )

    result = orchestrator.execute(plan)

    assert result.status == "completed"
    assert result.execution_result.completed_steps == 2
    assert result.retry_history == []
    assert result.evaluation_report.passed


def test_successful_retry_continues_remaining_steps():
    execution_log = []
    attempts = {"count": 0}

    def first_tool():
        execution_log.append("first")
        return {"success": True}

    def list_tasks_tool():
        attempts["count"] += 1
        execution_log.append("list_tasks")

        if attempts["count"] == 1:
            raise TimeoutError("Temporary timeout")

        return {"success": True, "tasks": []}

    def third_tool():
        execution_log.append("third")
        return {"success": True}

    engine = ExecutionEngine(
        tools=[first_tool, list_tasks_tool, third_tool]
    )

    orchestrator = ExecutionOrchestrator(
        engine=engine,
        recovery_policy=RecoveryPolicy(max_retries=2),
    )

    plan = ExecutionPlan(
        steps=[
            {"tool_name": "first_tool"},
            {"tool_name": "list_tasks_tool"},
            {"tool_name": "third_tool"},
        ]
    )

    result = orchestrator.execute(plan)

    assert result.status == "completed"
    assert result.execution_result.completed_steps == 3
    assert len(result.retry_history) == 1

    assert execution_log == [
        "first",
        "list_tasks",
        "list_tasks",
        "third",
    ]

    assert [
        item.step_index
        for item in result.execution_result.step_results
    ] == [0, 1, 2]

    assert result.evaluation_report.passed


def test_retry_limit_is_respected():
    attempts = {"count": 0}

    def list_tasks_tool():
        attempts["count"] += 1
        raise TimeoutError("Temporary timeout")

    engine = ExecutionEngine(tools=[list_tasks_tool])

    orchestrator = ExecutionOrchestrator(
        engine=engine,
        recovery_policy=RecoveryPolicy(max_retries=2),
    )

    plan = ExecutionPlan(
        steps=[{"tool_name": "list_tasks_tool"}]
    )

    result = orchestrator.execute(plan)

    assert result.status == "failed"
    assert attempts["count"] == 3
    assert len(result.retry_history) == 2
    assert result.execution_result.failed_steps == 1


def test_state_changing_tool_is_not_retried():
    attempts = {"count": 0}

    def create_task_tool():
        attempts["count"] += 1
        raise TimeoutError("Temporary timeout")

    engine = ExecutionEngine(tools=[create_task_tool])
    orchestrator = ExecutionOrchestrator(engine=engine)

    plan = ExecutionPlan(
        steps=[{"tool_name": "create_task_tool"}]
    )

    result = orchestrator.execute(plan)

    assert result.status == "failed"
    assert attempts["count"] == 1
    assert result.retry_history == []


def test_successful_steps_are_not_reexecuted_after_retry():
    counts = {"first": 0, "second": 0}

    def first_tool():
        counts["first"] += 1
        return {"success": True}

    def list_tasks_tool():
        counts["second"] += 1

        if counts["second"] == 1:
            raise ConnectionError("Connection lost")

        return {"success": True}

    engine = ExecutionEngine(
        tools=[first_tool, list_tasks_tool]
    )
    orchestrator = ExecutionOrchestrator(engine=engine)

    plan = ExecutionPlan(
        steps=[
            {"tool_name": "first_tool"},
            {"tool_name": "list_tasks_tool"},
        ]
    )

    result = orchestrator.execute(plan)

    assert result.status == "completed"
    assert counts["first"] == 1
    assert counts["second"] == 2


def test_non_retryable_validation_failure_stops_execution():
    attempts = {"count": 0}

    def list_tasks_tool():
        attempts["count"] += 1
        raise ValueError("Invalid request")

    engine = ExecutionEngine(tools=[list_tasks_tool])
    orchestrator = ExecutionOrchestrator(engine=engine)

    plan = ExecutionPlan(
        steps=[{"tool_name": "list_tasks_tool"}]
    )

    result = orchestrator.execute(plan)

    assert result.status == "failed"
    assert attempts["count"] == 1
    assert result.retry_history == []
