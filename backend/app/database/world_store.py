import json
from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from app.database.store import get_connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_world_for_quest(user_id: str, quest_id: str) -> dict[str, Any]:
    """Create exactly one pending world for an approved user-owned quest."""
    now = _now()
    with get_connection() as connection:
        quest = connection.execute(
            "SELECT id, title, user_id FROM quests WHERE id = ? AND user_id = ?",
            (quest_id, user_id),
        ).fetchone()
        if quest is None:
            raise ValueError("Approved quest not found for this user.")
        existing = connection.execute(
            "SELECT * FROM worlds WHERE quest_id = ? AND user_id = ?",
            (quest_id, user_id),
        ).fetchone()
        if existing is None:
            world_id = str(uuid4())
            connection.execute(
                """INSERT INTO worlds
                   (id, user_id, quest_id, world_name, current_stage,
                    generation_status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'nirdhar', 'pending', ?, ?)""",
                (world_id, user_id, quest_id, quest["title"], now, now),
            )
            existing = connection.execute(
                "SELECT * FROM worlds WHERE id = ?", (world_id,)
            ).fetchone()
    return _world_dict(existing)


def get_world(world_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM worlds WHERE id = ? AND user_id = ?",
            (world_id, user_id),
        ).fetchone()
        if row is None:
            return None
        result = _world_dict(row)
        result["quest"] = _quest_for_world(connection, result["quest_id"], user_id)
        result["nodes"] = [
            _node_dict(item)
            for item in connection.execute(
                "SELECT * FROM world_nodes WHERE world_id = ? ORDER BY step_index",
                (world_id,),
            ).fetchall()
        ]
        result["structures"] = [
            _structure_dict(item)
            for item in connection.execute(
                "SELECT * FROM world_structures WHERE world_id = ? ORDER BY created_at, id",
                (world_id,),
            ).fetchall()
        ]
        result["generation_history"] = [
            _attempt_dict(item)
            for item in connection.execute(
                "SELECT * FROM world_generation_attempts WHERE world_id = ? ORDER BY attempt_number",
                (world_id,),
            ).fetchall()
        ]
        achievement = connection.execute(
            "SELECT * FROM achievements WHERE world_id = ? AND user_id = ?",
            (world_id, user_id),
        ).fetchone()
        result["achievement"] = dict(achievement) if achievement else None
        return result


def get_world_for_quest(quest_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT id FROM worlds WHERE quest_id = ? AND user_id = ?",
            (quest_id, user_id),
        ).fetchone()
    return get_world(row["id"], user_id) if row else None


def get_world_for_task(task_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """SELECT w.id FROM worlds w JOIN quests q ON q.id = w.quest_id
               WHERE q.task_id = ? AND q.user_id = ? AND w.user_id = ?""",
            (task_id, user_id, user_id),
        ).fetchone()
    return get_world(row["id"], user_id) if row else None


def list_worlds(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM worlds WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
    return [world for row in rows if (world := get_world(row["id"], user_id)) is not None]


def list_achievements(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT a.*, q.objective, w.world_name
               FROM achievements a
               JOIN quests q ON q.id = a.quest_id AND q.user_id = a.user_id
               JOIN worlds w ON w.id = a.world_id AND w.user_id = a.user_id
               WHERE a.user_id = ? ORDER BY a.completed_at DESC""",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def set_journey_status(world_id: str, user_id: str, status: str) -> dict[str, Any] | None:
    if status not in {"active", "paused", "abandoned"}:
        raise ValueError("Journey status must be active, paused, or abandoned.")
    now = _now()
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE worlds SET journey_status = ?, updated_at = ?
               WHERE id = ? AND user_id = ? AND journey_status IN ('active','paused')""",
            (status, now, world_id, user_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_world(world_id, user_id)


def begin_generation(world_id: str, *, retry: bool = False) -> bool:
    now = _now()
    allowed = "failed" if retry else "pending"
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE worlds SET generation_status = 'generating',
                 generation_attempts = generation_attempts + 1,
                 generation_started_at = ?, generation_error = NULL, updated_at = ?
               WHERE id = ? AND generation_status = ?""",
            (now, now, world_id, allowed),
        )
        if cursor.rowcount == 1:
            row = connection.execute(
                "SELECT generation_attempts FROM worlds WHERE id = ?", (world_id,)
            ).fetchone()
            connection.execute(
                """INSERT INTO world_generation_attempts
                   (id, world_id, attempt_number, status, started_at)
                   VALUES (?, ?, ?, 'generating', ?)""",
                (str(uuid4()), world_id, row["generation_attempts"], now),
            )
    return cursor.rowcount == 1


def queue_failed_generation(world_id: str, user_id: str) -> bool:
    now = _now()
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE worlds SET generation_status = 'pending', generation_error = NULL,
                 updated_at = ? WHERE id = ? AND user_id = ? AND generation_status = 'failed'""",
            (now, world_id, user_id),
        )
    return cursor.rowcount == 1


def recover_interrupted_generations() -> int:
    now = _now()
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE worlds SET generation_status = 'failed',
                 generation_error = 'Generation interrupted by application restart.',
                 updated_at = ? WHERE generation_status = 'generating'""",
            (now,),
        )
        connection.execute(
            """UPDATE world_generation_attempts SET status = 'failed',
                 finished_at = ?, error = 'Generation interrupted by application restart.'
               WHERE status = 'generating' AND world_id IN
                 (SELECT id FROM worlds WHERE generation_status = 'failed')""",
            (now,),
        )
    return cursor.rowcount


def pending_world_ids() -> list[str]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM worlds WHERE generation_status = 'pending' ORDER BY created_at"
        ).fetchall()
    return [row["id"] for row in rows]


def save_generated_blueprint(
    world_id: str,
    blueprint: dict[str, Any],
    blueprint_version: int,
    token_usage: dict[str, int],
) -> bool:
    now = _now()
    with get_connection() as connection:
        world = connection.execute(
            """SELECT w.*, q.objective, q.steps_json, q.id AS approved_quest_id
               FROM worlds w JOIN quests q ON q.id = w.quest_id
               WHERE w.id = ? AND w.generation_status = 'generating'""",
            (world_id,),
        ).fetchone()
        if world is None:
            return False
        steps = json.loads(world["steps_json"])
        connection.execute(
            """UPDATE worlds SET world_name = ?, blueprint_json = ?,
                 blueprint_version = ?, token_usage_json = ?,
                 generation_status = 'completed', generation_error = NULL, updated_at = ?
               WHERE id = ? AND generation_status = 'generating'""",
            (blueprint["world_name"], json.dumps(blueprint), blueprint_version,
             json.dumps(token_usage) if token_usage else None, now, world_id),
        )
        connection.execute(
            """UPDATE world_generation_attempts SET status = 'completed',
                 finished_at = ?, token_usage_json = ?
               WHERE world_id = ? AND status = 'generating'""",
            (now, json.dumps(token_usage) if token_usage else None, world_id),
        )
        for index, step in enumerate(steps):
            location = next(item for item in blueprint["locations"] if item["step_index"] == index)
            island = next(item for item in blueprint["islands"] if item["step_index"] == index)
            node_id = str(uuid4())
            initial = "active" if index == 0 else "locked"
            connection.execute(
                """INSERT INTO world_nodes
                   (id, world_id, quest_id, step_index, title, description,
                    node_type, stage, state, position_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'milestone', 'karma', ?, ?, ?)""",
                (node_id, world_id, world["approved_quest_id"], index,
                 location["name"], step, initial,
                 json.dumps({"x": location["x"], "y": location["y"],
                             "island": island["name"]}), now),
            )
            if index == 0:
                connection.execute(
                    "UPDATE worlds SET current_node_id = ? WHERE id = ?",
                    (node_id, world_id),
                )
            connection.execute(
                """INSERT INTO world_structures
                   (id, world_id, node_id, structure_type, structure_state,
                    progress, visual_metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                (str(uuid4()), world_id, node_id, location["geometry"], "locked",
                 json.dumps(location), now, now),
            )
        final_index = len(steps)
        landmark = blueprint["final_landmark"]
        final_node_id = str(uuid4())
        connection.execute(
            """INSERT INTO world_nodes
               (id, world_id, quest_id, step_index, title, description,
                node_type, stage, state, position_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'destination', 'siddhi', 'locked', ?, ?)""",
            (final_node_id, world_id, world["approved_quest_id"], final_index,
             landmark["name"], landmark["description"],
             json.dumps({"x": landmark["x"], "y": landmark["y"]}), now),
        )
        connection.execute(
            """INSERT INTO world_structures
               (id, world_id, node_id, structure_type, structure_state,
                progress, visual_metadata_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'locked', 0, ?, ?, ?)""",
            (str(uuid4()), world_id, final_node_id, landmark["geometry"],
             json.dumps(landmark), now, now),
        )
    return True


def fail_generation(world_id: str, error: str, token_usage: dict[str, int] | None = None) -> None:
    now = _now()
    with get_connection() as connection:
        connection.execute(
            """UPDATE worlds SET generation_status = 'failed', generation_error = ?,
                 token_usage_json = ?, updated_at = ?
               WHERE id = ? AND generation_status = 'generating'""",
            (error[:300], json.dumps(token_usage) if token_usage else None, now, world_id),
        )
        connection.execute(
            """UPDATE world_generation_attempts SET status = 'failed', finished_at = ?,
                 error = ?, token_usage_json = ?
               WHERE world_id = ? AND status = 'generating'""",
            (now, error[:300], json.dumps(token_usage) if token_usage else None, world_id),
        )


def record_verified_completion(
    world_id: str,
    task_id: str,
    execution_id: str,
    *,
    evaluation_passed: bool,
) -> bool:
    """Internal progression boundary; caller must provide a passed evaluator result."""
    if not evaluation_passed or not execution_id:
        return False
    now = _now()
    with get_connection() as connection:
        world = connection.execute(
            """SELECT w.*, q.task_id, q.user_id FROM worlds w
               JOIN quests q ON q.id = w.quest_id
               WHERE w.id = ? AND w.generation_status = 'completed'""",
            (world_id,),
        ).fetchone()
        if world is None or world["task_id"] != task_id:
            return False
        event_key = f"verified-execution:{execution_id}"
        try:
            connection.execute(
                """INSERT INTO world_events
                   (id, event_key, world_id, quest_id, event_type, source_id,
                    metadata_json, occurred_at)
                   VALUES (?, ?, ?, ?, 'verified_quest_completion', ?, ?, ?)""",
                (str(uuid4()), event_key, world_id, world["quest_id"], execution_id,
                 json.dumps({"task_id": task_id}), now),
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                return False
            raise
        connection.execute(
            "UPDATE world_nodes SET state = 'completed' WHERE world_id = ?",
            (world_id,),
        )
        connection.execute(
            "UPDATE world_structures SET structure_state = 'complete', progress = 1, updated_at = ? WHERE world_id = ?",
            (now, world_id),
        )
        connection.execute(
            """UPDATE worlds SET current_stage = 'siddhi', journey_status = 'completed',
                 current_node_id = (SELECT id FROM world_nodes
                    WHERE world_id = ? AND node_type = 'destination'),
                 updated_at = ? WHERE id = ?""",
            (world_id, now, world_id),
        )
        landmark = json.loads(world["blueprint_json"])["final_landmark"]["name"]
        connection.execute(
            """INSERT INTO achievements
               (id, user_id, world_id, quest_id, landmark_name, completed_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (str(uuid4()), world["user_id"], world_id, world["quest_id"], landmark, now),
        )
    return True


def _world_dict(row: Any) -> dict[str, Any]:
    result = dict(row)
    for key in ("blueprint_json", "token_usage_json"):
        raw = result.pop(key, None)
        result["blueprint" if key == "blueprint_json" else "token_usage"] = json.loads(raw) if raw else None
    return result


def _quest_for_world(connection: Any, quest_id: str, user_id: str) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT id, title, objective, steps_json, task_id, priority, due_at, suggested_xp FROM quests WHERE id = ? AND user_id = ?",
        (quest_id, user_id),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["steps"] = json.loads(result.pop("steps_json"))
    return result


def _node_dict(row: Any) -> dict[str, Any]:
    result = dict(row)
    result["position"] = json.loads(result.pop("position_json"))
    return result


def _structure_dict(row: Any) -> dict[str, Any]:
    result = dict(row)
    result["visual_metadata"] = json.loads(result.pop("visual_metadata_json"))
    return result


def _attempt_dict(row: Any) -> dict[str, Any]:
    result = dict(row)
    usage = result.pop("token_usage_json", None)
    result["token_usage"] = json.loads(usage) if usage else None
    return result
