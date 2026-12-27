from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.database.store import initialize_database
from app.execution.models import ExecutionPlan, ExecutionStep
from app.execution.orchestrator import ExecutionOrchestrator
from app.execution.plan_store import create_plan, get_plan, approve_plan, reject_plan, claim_plan, finish_plan, claim_read_only_resume
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.tools.registry import TOOL_PERMISSIONS
from app.agent.workflow_state import (create_workflow, get_workflow, list_workflow_events,
    transition_workflow, begin_checkpoint, finish_checkpoint, list_checkpoints, payload_hash)
from app.execution.recovery import RecoveryPolicy
from app.execution.models import StepResult
import hashlib
import json

router = APIRouter(prefix="/api/executions/plans", tags=["Execution plans"])


class PlanRequest(BaseModel):
    steps: list[ExecutionStep] = Field(min_length=1, max_length=10)
    task_id: str | None = None
    plan_version: int = Field(default=1, ge=1)
    conversation_id: str | None = Field(default=None, max_length=100)
    user_request: str = Field(default="", max_length=4000)
    detected_intent: str | None = Field(default=None, max_length=100)
    context: dict[str, Any] = Field(default_factory=dict)


def _http_error(exc: Exception):
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("")
async def create_execution_plan(request: PlanRequest):
    initialize_database()
    for step in request.steps:
        if TOOL_PERMISSIONS.get(step.tool_name) in {None, "external_approval_required"}:
            raise HTTPException(status_code=403, detail=f"Tool is unavailable for plan execution: {step.tool_name}")
    steps = [s.model_dump(mode="json") for s in request.steps]
    plan = create_plan(steps, LOCAL_DEMO_USER_ID, request.task_id, request.plan_version)
    workflow = create_workflow(execution_id=plan["execution_id"], user_id=LOCAL_DEMO_USER_ID,
                               steps=steps, conversation_id=request.conversation_id,
                               user_request=request.user_request, detected_intent=request.detected_intent,
                               context=request.context, plan_version=request.plan_version)
    return {"success": True, "plan": plan, "workflow": workflow}


@router.get("/{execution_id}")
async def read_execution_plan(execution_id: str):
    initialize_database()
    plan = get_plan(execution_id, LOCAL_DEMO_USER_ID)
    if plan is None:
        raise HTTPException(status_code=404, detail="Execution plan not found")
    return {"success": True, "plan": plan,
            "workflow": get_workflow(execution_id, LOCAL_DEMO_USER_ID),
            "workflow_events": list_workflow_events(execution_id, LOCAL_DEMO_USER_ID),
            "checkpoints": list_checkpoints(execution_id, LOCAL_DEMO_USER_ID)}


@router.post("/{execution_id}/approve")
async def approve_execution_plan(execution_id: str):
    initialize_database()
    try:
        plan = approve_plan(execution_id, LOCAL_DEMO_USER_ID)
        transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="approval_checkpoint", status="approved", approval_status="approved", execution_status="ready")
        return {"success": True, "plan": plan, "workflow": get_workflow(execution_id, LOCAL_DEMO_USER_ID)}
    except (LookupError, ValueError) as exc:
        _http_error(exc)


@router.post("/{execution_id}/reject")
async def reject_execution_plan(execution_id: str):
    initialize_database()
    try:
        plan = reject_plan(execution_id, LOCAL_DEMO_USER_ID)
        transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="approval_checkpoint", status="rejected", approval_status="rejected", execution_status="stopped")
        return {"success": True, "plan": plan, "workflow": get_workflow(execution_id, LOCAL_DEMO_USER_ID)}
    except (LookupError, ValueError) as exc:
        _http_error(exc)


@router.post("/{execution_id}/execute")
async def execute_execution_plan(execution_id: str):
    initialize_database()
    try:
        stored, plan = claim_plan(execution_id, LOCAL_DEMO_USER_ID)
    except (LookupError, ValueError) as exc:
        _http_error(exc)
    transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="execute", status="started", execution_status="running")
    try:
        return _run_claimed_plan(execution_id, stored, plan)
    except BaseException as exc:
        # A claimed plan is never made executable again after an interrupted run.
        try:
            finish_plan(execution_id, "OUTCOME_UNCERTAIN", {"error_type": type(exc).__name__})
            transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="recovery", status="outcome_uncertain",
                                execution_status="outcome_uncertain", verification_status="uncertain",
                                detail={"error_type": type(exc).__name__})
        finally:
            raise


def _run_claimed_plan(execution_id: str, stored: dict, plan: ExecutionPlan,
                     checkpoint_results: list[StepResult] | None = None):
    workflow = get_workflow(execution_id, LOCAL_DEMO_USER_ID)
    if not workflow:
        raise LookupError("Workflow not found")
    if workflow["plan_version"] != stored["plan_version"]:
        raise ValueError("Workflow plan version mismatch")
    step_checkpoint_ids: dict[int, str] = {}

    def step_start(index, step):
        checkpoint = begin_checkpoint(execution_id=execution_id, user_id=LOCAL_DEMO_USER_ID,
                                      plan_version=stored["plan_version"], step_index=index,
                                      tool_name=step.tool_name, arguments=step.arguments)
        step_checkpoint_ids[index] = checkpoint["checkpoint_id"]

    def step_result(result: StepResult, retry_count: int):
        checkpoint_id = step_checkpoint_ids[result.step_index]
        finish_checkpoint(checkpoint_id=checkpoint_id, user_id=LOCAL_DEMO_USER_ID,
                          result=result.model_dump(mode="json"),
                          status="completed" if result.success else "failed",
                          verification_status=result.verification_status,
                          evidence=result.verification_evidence,
                          retry={"attempt": retry_count})

    transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="resume" if checkpoint_results else "execute",
                        status="started", execution_status="running")
    outcome = ExecutionOrchestrator().execute(plan, checkpoint_results=checkpoint_results,
                                              on_step_start=step_start, on_step_result=step_result)
    payload: dict[str, Any] = {
        "execution": outcome.execution_result.model_dump(mode="json"),
        "evaluation": outcome.evaluation_report.__dict__, "status": outcome.status,
        "diagnoses": [d.__dict__ for d in outcome.diagnoses],
        "retry_history": [r.__dict__ for r in outcome.retry_history],
        "recovery_decisions": [d.__dict__ for d in outcome.recovery_decisions],
    }
    uncertain = any(d.outcome_uncertain for d in outcome.diagnoses)
    terminal = "OUTCOME_UNCERTAIN" if uncertain else ("COMPLETED" if outcome.status == "completed" else "FAILED")
    finish_plan(execution_id, terminal, payload)
    transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="verify", status=terminal.lower(),
                        execution_status=terminal.lower(), results=[item.model_dump(mode="json") for item in outcome.execution_result.step_results],
                        evaluation=outcome.evaluation_report.__dict__,
                        recovery_attempts=[item.__dict__ for item in outcome.retry_history],
                        verification_status="uncertain" if uncertain else ("passed" if outcome.evaluation_report.passed else "failed"),
                        detail={"plan_status": terminal})
    return {"success": terminal == "COMPLETED", "plan_status": terminal, **payload}


@router.post("/{execution_id}/resume")
async def resume_execution_plan(execution_id: str):
    initialize_database()
    try:
        stored, plan = claim_read_only_resume(execution_id, LOCAL_DEMO_USER_ID)
    except (LookupError, ValueError) as exc:
        _http_error(exc)
    try:
        workflow = get_workflow(execution_id, LOCAL_DEMO_USER_ID)
        if not workflow:
            raise LookupError("Workflow not found")
        if workflow["plan_version"] != stored["plan_version"]:
            raise ValueError("Workflow plan version mismatch")
        checkpoints = list_checkpoints(execution_id, LOCAL_DEMO_USER_ID)
        prefix: list[StepResult] = []
        for index, checkpoint in enumerate(checkpoints):
            if index >= len(plan.steps):
                raise ValueError("Checkpoint contains an unexpected step")
            step = plan.steps[index]
            if (checkpoint["step_index"] != index or checkpoint["plan_version"] != stored["plan_version"]
                    or checkpoint["tool_name"] != step.tool_name
                    or checkpoint["input_hash"] != payload_hash(step.arguments)):
                raise ValueError("Checkpoint integrity does not match the approved plan")
            if checkpoint["status"] != "completed":
                break
            result_json = json.dumps(checkpoint["result"], sort_keys=True, ensure_ascii=False)
            if hashlib.sha256(result_json.encode("utf-8")).hexdigest() != checkpoint["result_hash"]:
                raise ValueError("Checkpoint result integrity failed")
            restored = StepResult.model_validate(checkpoint["result"])
            if not restored.success:
                raise ValueError("Only successful read-only checkpoints can be reused")
            prefix.append(restored)
        return _run_claimed_plan(execution_id, stored, plan, prefix)
    except (LookupError, ValueError) as exc:
        finish_plan(execution_id, "OUTCOME_UNCERTAIN", {"recovery_error": str(exc)})
        transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="recovery", status="rejected_checkpoint",
                            execution_status="outcome_uncertain", verification_status="uncertain",
                            detail={"reason": str(exc)[:200]})
        _http_error(exc)
    except BaseException as exc:
        try:
            finish_plan(execution_id, "OUTCOME_UNCERTAIN", {"error_type": type(exc).__name__})
            transition_workflow(execution_id, LOCAL_DEMO_USER_ID, node="recovery", status="outcome_uncertain",
                                execution_status="outcome_uncertain", verification_status="uncertain",
                                detail={"error_type": type(exc).__name__})
        finally:
            raise
