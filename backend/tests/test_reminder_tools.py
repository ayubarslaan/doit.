from datetime import datetime, timedelta, timezone
from unittest.mock import PropertyMock, patch, MagicMock

import pytest

from app.tools import reminder_tools


def future_time():
    return (
        datetime.now(timezone.utc) + timedelta(hours=2)
    ).isoformat()


def make_reminder(status="scheduled"):
    return {
        "id": "reminder-123",
        "title": "Study Python",
        "scheduled_at": future_time(),
        "timezone": "Asia/Kolkata",
        "repeat_rule": None,
        "status": status,
    }


def test_create_reminder_success():
    reminder = make_reminder()

    with (
        patch.object(
            reminder_tools,
            "create_reminder",
            return_value=reminder,
        ) as create,
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
    ):
        result = reminder_tools.create_reminder_tool(
            title="Study Python",
            scheduled_at=future_time(),
        )

    assert result["success"] is True
    assert result["reminder"] == reminder
    create.assert_called_once()


def test_create_reminder_schedules_when_scheduler_running():
    reminder = make_reminder()

    with (
        patch.object(
            reminder_tools,
            "create_reminder",
            return_value=reminder,
        ),
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(
            reminder_tools,
            "schedule_reminder",
        ) as schedule,
    ):
        result = reminder_tools.create_reminder_tool(
            title="Study Python",
            scheduled_at=future_time(),
        )

    assert result["success"] is True
    schedule.assert_called_once_with(reminder)


def test_create_reminder_rolls_back_if_scheduling_fails():
    reminder = make_reminder()

    with (
        patch.object(
            reminder_tools,
            "create_reminder",
            return_value=reminder,
        ),
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(
            reminder_tools,
            "schedule_reminder",
            side_effect=RuntimeError("Scheduler failure"),
        ),
        patch.object(
            reminder_tools,
            "cancel_reminder",
        ) as cancel,
    ):
        with pytest.raises(RuntimeError, match="Scheduler failure"):
            reminder_tools.create_reminder_tool(
                title="Study Python",
                scheduled_at=future_time(),
            )

    cancel.assert_called_once_with(reminder["id"])


def test_create_reminder_does_not_schedule_when_scheduler_stopped():
    reminder = make_reminder()

    with (
        patch.object(
            reminder_tools,
            "create_reminder",
            return_value=reminder,
        ),
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
        patch.object(
            reminder_tools,
            "schedule_reminder",
        ) as schedule,
    ):
        result = reminder_tools.create_reminder_tool(
            title="Study Python",
            scheduled_at=future_time(),
        )

    assert result["success"] is True
    schedule.assert_not_called()


def test_list_reminders_returns_results():
    reminders = [
        make_reminder(),
        make_reminder(),
    ]

    with patch.object(
        reminder_tools,
        "list_reminders",
        return_value=reminders,
    ):
        result = reminder_tools.list_reminders_tool(
            status="scheduled"
        )

    assert result["success"] is True
    assert result["count"] == 2
    assert result["reminders"] == reminders


def test_cancel_reminder_not_found():
    with patch.object(
        reminder_tools,
        "get_reminder",
        return_value=None,
    ):
        result = reminder_tools.cancel_reminder_tool("missing")

    assert result["success"] is False
    assert "not found" in result["error"].lower()


def test_cancel_reminder_success():
    reminder = make_reminder()

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "cancel_reminder",
            return_value=True,
        ),
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
    ):
        result = reminder_tools.cancel_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is True
    assert result["reminder_id"] == reminder["id"]


def test_cancel_reminder_removes_scheduler_job():
    reminder = make_reminder()
    job = MagicMock()

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "cancel_reminder",
            return_value=True,
        ),
        patch.object(
            type(reminder_tools.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(
            reminder_tools.scheduler,
            "get_job",
            return_value=job,
        ),
        patch.object(
            reminder_tools.scheduler,
            "remove_job",
        ) as remove_job,
    ):
        result = reminder_tools.cancel_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is True
    remove_job.assert_called_once_with(reminder["id"])


def test_cancel_reminder_rejects_invalid_state():
    reminder = make_reminder(status="triggered")

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "cancel_reminder",
            return_value=False,
        ),
    ):
        result = reminder_tools.cancel_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is False


def test_acknowledge_reminder_not_found():
    with patch.object(
        reminder_tools,
        "get_reminder",
        return_value=None,
    ):
        result = reminder_tools.acknowledge_reminder_tool(
            "missing"
        )

    assert result["success"] is False


def test_acknowledge_reminder_requires_triggered_status():
    reminder = make_reminder(status="scheduled")

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "stop_alarm_sound",
        ) as stop_alarm,
    ):
        result = reminder_tools.acknowledge_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is False
    stop_alarm.assert_not_called()


def test_acknowledge_reminder_success():
    reminder = make_reminder(status="triggered")

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "stop_alarm_sound",
            return_value=True,
        ) as stop_alarm,
        patch.object(
            reminder_tools,
            "mark_reminder_acknowledged",
            return_value=True,
        ),
    ):
        result = reminder_tools.acknowledge_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is True
    assert result["alarm_stopped"] is True
    stop_alarm.assert_called_once_with(reminder["id"])


def test_acknowledge_reminder_reports_database_failure():
    reminder = make_reminder(status="triggered")

    with (
        patch.object(
            reminder_tools,
            "get_reminder",
            return_value=reminder,
        ),
        patch.object(
            reminder_tools,
            "stop_alarm_sound",
            return_value=True,
        ),
        patch.object(
            reminder_tools,
            "mark_reminder_acknowledged",
            return_value=False,
        ),
    ):
        result = reminder_tools.acknowledge_reminder_tool(
            reminder["id"]
        )

    assert result["success"] is False
    assert "acknowledged" in result["error"].lower()
