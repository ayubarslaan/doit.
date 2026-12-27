from datetime import datetime

from app.database.store import (
    initialize_database,
    create_task,
    get_task,
    list_tasks,
)


ALLOWED_PRIORITIES = {"low", "medium", "high", "urgent"}


def create_task_tool(
    description: str,
    due_at: str | None = None,
    priority: str = "medium",
) -> dict:
    """Create and persist a task with optional deadline and priority."""

    if not description or not description.strip():
        return {"success": False, "error": "Task description cannot be empty."}

    if len(description) > 2000:
        return {"success": False, "error": "Task description is too long."}

    if priority not in ALLOWED_PRIORITIES:
        return {
            "success": False,
            "error": "Priority must be low, medium, high, or urgent.",
        }

    if due_at is not None:
        try:
            parsed_due_at = datetime.fromisoformat(
                due_at.replace("Z", "+00:00")
            )
            if parsed_due_at.tzinfo is None:
                return {
                    "success": False,
                    "error": "Deadline must include timezone information.",
                }
        except (ValueError, AttributeError):
            return {
                "success": False,
                "error": "Deadline must be a valid ISO 8601 datetime.",
            }

    initialize_database()

    try:
        task = create_task(
            description.strip(),
            due_at=due_at,
            priority=priority,
        )
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    return {
        "success": True,
        "task": task,
        "message": "Task received and saved.",
    }


def get_task_tool(task_id: str) -> dict:
    """Retrieve a task using its ID."""

    initialize_database()
    task = get_task(task_id)

    if task is None:
        return {"success": False, "error": "Task not found."}

    return {"success": True, "task": task}


def list_tasks_tool(limit: int = 50) -> dict:
    """List recently created tasks."""

    if not 1 <= limit <= 100:
        return {
            "success": False,
            "error": "Limit must be between 1 and 100.",
        }

    initialize_database()

    return {
        "success": True,
        "tasks": list_tasks(limit=limit),
    }
