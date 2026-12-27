from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.database.store import (
    initialize_database,
    create_task as save_task,
    get_task as fetch_task,
    list_tasks as fetch_tasks,
    update_task_status,
    list_approved_journey_tasks,
    task_progress_counts,
    save_verified_task_execution,
)
from app.execution.models import ExecutionPlan
from app.execution.orchestrator import ExecutionOrchestrator
from app.execution.plan_store import claim_plan, finish_plan
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.services.world_progress import record_verified_quest_execution
from app.services.intelligence import remember_outcome


router = APIRouter(prefix="/api/tasks", tags=["Tasks"])


TaskPriority = Literal["low", "medium", "high", "urgent"]
TaskStatus = Literal["pending", "in_progress", "cancelled"]


class TaskRequest(BaseModel):
    description: str = Field(
        min_length=3,
        max_length=2000,
        description="Natural language task description",
    )
    due_at: datetime | None = None
    priority: TaskPriority = "medium"


class TaskStatusRequest(BaseModel):
    status: TaskStatus


class TaskExecutionRequest(BaseModel):
    execution_id: str


@router.post("/")
async def create_task(request: TaskRequest):
    initialize_database()

    if request.due_at is not None and request.due_at.tzinfo is None:
        raise HTTPException(
            status_code=422,
            detail="due_at must include timezone information.",
        )

    try:
        task = save_task(
            request.description,
            due_at=request.due_at.isoformat() if request.due_at else None,
            priority=request.priority,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "success": True,
        "message": "Task saved successfully",
        "task": task,
    }


@router.get("/")
async def get_tasks():
    initialize_database()

    return {
        "success": True,
        "tasks": fetch_tasks(),
    }


@router.get("/choose")
async def choose_task():
    """Choose from actual tasks attached to approved journeys."""
    initialize_database()
    tasks = list_approved_journey_tasks(LOCAL_DEMO_USER_ID)
    counts = task_progress_counts(LOCAL_DEMO_USER_ID)
    recommended = next((task["id"] for task in tasks if task["status"] in {"pending", "in_progress"}), None)
    return {"success": True, "tasks": tasks, "recommended_task_id": recommended, "counts": counts}


@router.post("/{task_id}/start")
async def start_or_resume_task(task_id: str):
    initialize_database()
    task = next((item for item in list_approved_journey_tasks(LOCAL_DEMO_USER_ID) if item["id"] == task_id), None)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found in your approved journeys")
    if task["status"] == "completed":
        raise HTTPException(status_code=409, detail="This task is already complete")
    if task["status"] == "pending":
        task = update_task_status(task_id, "in_progress")
    return {"success": True, "task": task, "resumed": task["status"] == "in_progress"}


@router.post("/{task_id}/execute")
async def execute_task(task_id: str, request: TaskExecutionRequest):
    """Execute a persisted, approved plan bound to this task."""
    initialize_database()
    task = next((item for item in list_approved_journey_tasks(LOCAL_DEMO_USER_ID) if item["id"] == task_id), None)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found in your approved journeys")
    if task["status"] != "in_progress":
        raise HTTPException(status_code=409, detail="Start or resume the task before execution")
    try:
        saved_plan, plan = claim_plan(request.execution_id, LOCAL_DEMO_USER_ID)
        if saved_plan["task_id"] != task_id:
            finish_plan(request.execution_id, "OUTCOME_UNCERTAIN", {"error": "Task identity mismatch"})
            raise HTTPException(status_code=409, detail="Execution plan belongs to a different task")
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        outcome = ExecutionOrchestrator().execute(plan)
    except BaseException as exc:
        finish_plan(request.execution_id, "OUTCOME_UNCERTAIN", {"error_type": type(exc).__name__})
        raise
    payload = outcome.execution_result.model_dump(mode="json")
    terminal = "OUTCOME_UNCERTAIN" if any(d.outcome_uncertain for d in outcome.diagnoses) else ("COMPLETED" if outcome.status == "completed" else "FAILED")
    finish_plan(request.execution_id, terminal, {"execution": payload, "status": outcome.status,
                "diagnoses": [d.__dict__ for d in outcome.diagnoses],
                "retry_history": [r.__dict__ for r in outcome.retry_history]})
    if not outcome.evaluation_report.passed or outcome.status != "completed":
        return {"success": False, "status": outcome.status, "execution": payload, "verified": False}
    if not _supported_task_outcome(task, plan, payload):
        return {"success": False, "status": "completed_unverified", "execution": payload, "verified": False,
                "message": "The tools ran, but their result does not verify completion of this task."}
    if not save_verified_task_execution(task_id, plan.model_dump(mode="json"), payload):
        raise HTTPException(status_code=409, detail="Task was already completed or changed during execution")
    record_verified_quest_execution(task_id, outcome.evaluation_report, LOCAL_DEMO_USER_ID)
    remember_outcome(
        user_id=LOCAL_DEMO_USER_ID,
        entity=str(task.get("objective") or task.get("description") or "Completed task"),
        status="completed",
        source="system_verified",
        source_id=request.execution_id,
        details={"verification": "execution evaluator passed"},
    )
    return {"success": True, "status": "completed", "execution": payload, "verified": True, "counts": task_progress_counts(LOCAL_DEMO_USER_ID)}


def _supported_task_outcome(task: dict, plan: ExecutionPlan, execution: dict) -> bool:
    """Only complete tasks whose objective matches a supported successful action."""
    objective = (task.get("objective") or task.get("description") or "").lower()
    supported = {
        "create_reminder_tool": ("reminder" in objective or "remind me" in objective, "reminder"),
        "draft_email_reply_tool": (any(word in objective for word in ("email", "reply", "response")), "draft"),
        "create_social_content": (any(word in objective for word in ("social", "caption", "post draft")), "drafts"),
    }
    for step, result in zip(plan.steps, execution.get("step_results", [])):
        rule = supported.get(step.tool_name)
        payload = result.get("result") or {}
        if rule and rule[0] and result.get("success") and payload.get("success") is True and payload.get(rule[1]):
            return True
    return False


@router.get("/{task_id}")
async def get_task(task_id: str):
    initialize_database()

    task = fetch_task(task_id)

    if task is None:
        raise HTTPException(
            status_code=404,
            detail="Task not found",
        )

    return {
        "success": True,
        "task": task,
    }


@router.patch("/{task_id}/status")
async def change_task_status(task_id: str, request: TaskStatusRequest):
    initialize_database()

    task = update_task_status(task_id, request.status)

    if task is None:
        raise HTTPException(
            status_code=404,
            detail="Task not found",
        )

    return {
        "success": True,
        "message": "Task status updated successfully",
        "task": task,
    }
