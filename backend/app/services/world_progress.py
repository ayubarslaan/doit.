from app.database import world_store
from app.execution.evaluator import EvaluationReport


def record_verified_quest_execution(
    task_id: str,
    report: EvaluationReport,
    user_id: str,
) -> bool:
    """Apply world progress only from the existing independent evaluator result."""
    if not report.passed or not report.execution_id:
        return False
    world = world_store.get_world_for_task(task_id, user_id)
    if world is None:
        return False
    return world_store.record_verified_completion(
        world["id"], task_id, report.execution_id, evaluation_passed=True
    )
