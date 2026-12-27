from app.evaluation.judges import verify_external_action
from app.evaluation.metrics import reliability_metrics
from app.execution.diagnosis import FailureDiagnosis
from app.execution.engine import ExecutionEngine
from app.execution.evaluator import ExecutionEvaluator
from app.execution.models import ExecutionPlan, ExecutionStep, ExecutionResult, StepResult
from app.execution.orchestrator import ExecutionOrchestrator
from app.execution.self_healing import decide_healing


def test_engine_rejects_bad_tool_arguments_before_call():
    called = []
    def typed_tool(*, count: int):
        called.append(count)
        return {"success": True}
    result = ExecutionEngine([typed_tool]).execute_step(ExecutionStep(tool_name="typed_tool", arguments={"count": "two"}), 0)
    assert not result.success
    assert result.error_type == "ValidationError"
    assert called == []


def test_planned_outcome_contract_requires_observed_evidence():
    plan = ExecutionPlan(execution_id="contract", steps=[ExecutionStep(tool_name="read", arguments={}, expected_result={"status": "done"})])
    result = ExecutionResult(execution_id="contract", status="completed", total_steps=1, completed_steps=1,
                             failed_steps=0, step_results=[StepResult(step_index=0, tool_name="read", success=True, result={"status": "pending"})])
    report = ExecutionEvaluator().evaluate(plan, result)
    assert not report.passed
    assert "outcome contract" in report.issues[0]


def test_read_only_checkpoint_can_resume_but_mutation_checkpoint_cannot():
    def list_tasks_tool(): return {"success": True, "tasks": []}
    def list_reminders_tool(): return {"success": True, "reminders": []}
    plan = ExecutionPlan(execution_id="resume", steps=[ExecutionStep(tool_name="list_tasks_tool"), ExecutionStep(tool_name="list_reminders_tool")])
    checkpoint = [StepResult(step_index=0, tool_name="list_tasks_tool", success=True, result={"success": True, "tasks": []})]
    resumed = ExecutionOrchestrator(engine=ExecutionEngine([list_tasks_tool, list_reminders_tool])).execute(plan, checkpoint_results=checkpoint)
    assert resumed.status == "completed"
    mutation_checkpoint = [StepResult(step_index=0, tool_name="create_task_tool", success=True, result={"success": True})]
    try:
        ExecutionOrchestrator(engine=ExecutionEngine([list_tasks_tool, list_reminders_tool])).execute(plan, checkpoint_results=mutation_checkpoint)
    except ValueError as exc:
        assert "read-only" in str(exc)
    else:
        raise AssertionError("Mutation checkpoint must not resume.")


def test_external_action_requires_authoritative_reference_and_readback():
    assert not verify_external_action(None, lambda _: {"id": "x", "status": "sent"})["verified"]
    assert not verify_external_action("x", lambda _: {"id": "other", "status": "sent"})["verified"]
    assert verify_external_action("x", lambda _: {"id": "x", "status": "sent"})["verified"]


def test_healing_stops_uncertain_mutation_and_requires_new_approval_for_replan():
    uncertain = FailureDiagnosis("x", 0, "create_task_tool", "NETWORK", "timeout", True, True)
    assert decide_healing(uncertain).action == "stop_uncertain"
    invalid = FailureDiagnosis("x", 0, "create_task_tool", "VALIDATION", "bad args")
    decision = decide_healing(invalid)
    assert decision.action == "request_replan" and decision.requires_replan_and_approval


def test_pass_at_k_and_pass_power_k_distinguish_flaky_success():
    metrics = reliability_metrics([True, False, True])
    assert metrics["pass_at_k"] == 1.0
    assert metrics["pass_power_k"] == 0.0
