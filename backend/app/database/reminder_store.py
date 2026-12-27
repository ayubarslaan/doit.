from datetime import datetime, timezone
from uuid import uuid4

from app.database.store import get_connection, initialize_database


def create_reminder(
    title: str,
    scheduled_at: str,
    timezone_name: str = "Asia/Kolkata",
    repeat_rule: str | None = None,
):
    initialize_database()

    reminder_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO reminders (
                id, title, scheduled_at, timezone,
                repeat_rule, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reminder_id,
                title,
                scheduled_at,
                timezone_name,
                repeat_rule,
                "scheduled",
                created_at,
            ),
        )

    return get_reminder(reminder_id)


def get_reminder(reminder_id: str):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM reminders WHERE id = ?",
            (reminder_id,),
        ).fetchone()

    return dict(row) if row else None


def list_reminders(status: str | None = None):
    with get_connection() as connection:
        if status:
            rows = connection.execute(
                """
                SELECT * FROM reminders
                WHERE status = ?
                ORDER BY scheduled_at ASC
                """,
                (status,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM reminders
                ORDER BY scheduled_at ASC
                """
            ).fetchall()

    return [dict(row) for row in rows]


def cancel_reminder(reminder_id: str):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE reminders
            SET status = 'cancelled'
            WHERE id = ? AND status = 'scheduled'
            """,
            (reminder_id,),
        )

    return cursor.rowcount > 0


def mark_reminder_triggered(reminder_id: str):
    triggered_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE reminders
            SET status = 'triggered',
                triggered_at = ?
            WHERE id = ? AND status = 'scheduled'
            """,
            (triggered_at, reminder_id),
        )

    return cursor.rowcount > 0

def mark_reminder_acknowledged(reminder_id: str):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE reminders
            SET status = CASE
                WHEN repeat_rule IS NOT NULL THEN 'scheduled'
                ELSE 'acknowledged'
            END
            WHERE id = ? AND status = 'triggered'
            """,
            (reminder_id,),
        )

    return cursor.rowcount > 0
