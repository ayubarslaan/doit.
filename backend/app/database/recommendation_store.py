from datetime import datetime, timezone
from uuid import uuid4

from app.database.store import get_connection, initialize_database


ACTIVE_STATUSES = {"pending", "approved", "deferred"}
VALID_STATUSES = ACTIVE_STATUSES | {"dismissed", "completed"}


def _utc_timestamp(value=None):
    timestamp = value or datetime.now(timezone.utc)

    if timestamp.tzinfo is None:
        raise ValueError("Timestamp must include timezone information.")

    return timestamp.astimezone(timezone.utc).isoformat()


def get_recommendation(recommendation_id: str):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM proactive_recommendations WHERE id = ?",
            (recommendation_id,),
        ).fetchone()

    return dict(row) if row else None


def create_or_get_recommendation(
    task_id: str,
    event_type: str,
    title: str,
    message: str,
    priority: str = "medium",
    detected_at=None,
    urgency: str = "medium",
    intervention_type: str | None = None,
    suggested_action: str | None = None,
):
    if event_type not in {"task_overdue", "task_upcoming"}:
        raise ValueError("Unsupported recommendation event type.")

    if priority not in {"low", "medium", "high", "urgent"}:
        raise ValueError("Invalid recommendation priority.")

    if urgency not in {"low", "medium", "high", "urgent"}:
        raise ValueError("Invalid recommendation urgency.")

    if not task_id or not title.strip() or not message.strip():
        raise ValueError("Task ID, title, and message are required.")

    initialize_database()

    now = _utc_timestamp()
    detected = _utc_timestamp(detected_at)
    recommendation_id = str(uuid4())

    with get_connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO proactive_recommendations (
                id, task_id, event_type, title, message,
                priority, urgency, intervention_type, suggested_action,
                status, detected_at, available_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                recommendation_id,
                task_id,
                event_type,
                title.strip(),
                message.strip(),
                priority,
                urgency,
                intervention_type,
                suggested_action,
                detected,
                now,
                now,
                now,
            ),
        )

        row = connection.execute(
            """
            SELECT * FROM proactive_recommendations
            WHERE task_id = ? AND event_type = ?
              AND status IN ('pending', 'approved', 'deferred')
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (task_id, event_type),
        ).fetchone()

    return dict(row) if row else None



def list_recommendations(status: str | None = None):
    if status is not None and status not in VALID_STATUSES:
        raise ValueError("Invalid recommendation status.")

    with get_connection() as connection:
        if status:
            rows = connection.execute(
                """
                SELECT * FROM proactive_recommendations
                WHERE status = ?
                ORDER BY created_at DESC
                """,
                (status,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM proactive_recommendations
                ORDER BY created_at DESC
                """
            ).fetchall()

    return [dict(row) for row in rows]


def approve_recommendation(recommendation_id: str):
    return _update_status(recommendation_id, "approved")


def dismiss_recommendation(recommendation_id: str):
    return _update_status(recommendation_id, "dismissed")


def complete_recommendation(recommendation_id: str):
    return _update_status(recommendation_id, "completed")


def defer_recommendation(recommendation_id: str, until):
    available_at = _utc_timestamp(until)
    now = _utc_timestamp()

    if datetime.fromisoformat(available_at) <= datetime.fromisoformat(now):
        raise ValueError("Deferral time must be in the future.")

    initialize_database()

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE proactive_recommendations
            SET status = 'deferred',
                available_at = ?,
                updated_at = ?,
                decided_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (available_at, now, now, recommendation_id),
        )

    if cursor.rowcount == 0:
        return None

    return get_recommendation(recommendation_id)


def _update_status(recommendation_id: str, new_status: str):
    if new_status not in {"approved", "dismissed", "completed"}:
        raise ValueError("Invalid status transition.")

    initialize_database()
    now = _utc_timestamp()

    allowed_previous = (
        ("pending", "deferred")
        if new_status in {"approved", "dismissed"}
        else ("approved",)
    )

    placeholders = ", ".join("?" for _ in allowed_previous)

    with get_connection() as connection:
        cursor = connection.execute(
            f"""
            UPDATE proactive_recommendations
            SET status = ?, updated_at = ?, decided_at = ?
            WHERE id = ? AND status IN ({placeholders})
            """,
            (new_status, now, now, recommendation_id, *allowed_previous),
        )

    if cursor.rowcount == 0:
        return None

    return get_recommendation(recommendation_id)
