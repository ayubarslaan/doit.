from datetime import datetime, timedelta, timezone
from unittest.mock import PropertyMock, patch

import pytest

from app.services import reminder_scheduler as rs


@pytest.fixture(autouse=True)
def reset_alarm_state():
    rs.active_alarm_ids.clear()
    yield
    rs.active_alarm_ids.clear()


def make_reminder(
    reminder_id="reminder-1",
    repeat_rule=None,
    status="scheduled",
    timezone_name="Asia/Kolkata",
):
    return {
        "id": reminder_id,
        "title": "Test reminder",
        "scheduled_at": (
            datetime.now(timezone.utc) + timedelta(hours=2)
        ).isoformat(),
        "timezone": timezone_name,
        "repeat_rule": repeat_rule,
        "status": status,
    }


def test_schedule_one_time_reminder():
    reminder = make_reminder()

    with patch.object(rs.scheduler, "add_job") as add_job:
        rs.schedule_reminder(reminder)

    kwargs = add_job.call_args.kwargs

    assert kwargs["trigger"] == "date"
    assert kwargs["args"] == [reminder["id"]]
    assert kwargs["id"] == reminder["id"]
    assert kwargs["replace_existing"] is True
    assert kwargs["run_date"] == datetime.fromisoformat(
        reminder["scheduled_at"]
    )


@pytest.mark.parametrize(
    "repeat_rule",
    ["daily", "weekdays", "weekly", "monthly"],
)
def test_schedule_recurring_reminder(repeat_rule):
    reminder = make_reminder(repeat_rule=repeat_rule)

    with patch.object(rs.scheduler, "add_job") as add_job:
        rs.schedule_reminder(reminder)

    kwargs = add_job.call_args.kwargs

    assert kwargs["trigger"].__class__.__name__ == "CronTrigger"
    assert kwargs["args"] == [reminder["id"]]
    assert kwargs["id"] == reminder["id"]


def test_schedule_unsupported_repeat_rule():
    reminder = make_reminder(repeat_rule="yearly")

    with pytest.raises(ValueError, match="Unsupported repeat rule"):
        rs.schedule_reminder(reminder)


def test_non_scheduled_reminder_is_not_registered():
    reminder = make_reminder(status="cancelled")

    with patch.object(rs.scheduler, "add_job") as add_job:
        rs.schedule_reminder(reminder)

    add_job.assert_not_called()


def test_start_scheduler_loads_pending_reminders():
    reminder = make_reminder()

    with (
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
        patch.object(rs.session_registry, "restore_all", return_value=("restored-session",)),
        patch.object(rs, "restore_scheduled_reminders") as restore,
        patch.object(rs, "schedule_proactive_scan"),
        patch.object(rs.scheduler, "start") as start,
    ):
        rs.start_reminder_scheduler()

    restore.assert_called_once_with(("restored-session",))
    start.assert_called_once()


def test_start_scheduler_does_nothing_when_already_running():
    with (
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(rs.session_registry, "restore_all") as restore_all,
        patch.object(rs.scheduler, "start") as start,
    ):
        rs.start_reminder_scheduler()

    restore_all.assert_not_called()
    start.assert_not_called()



def test_trigger_reminder_updates_and_starts_alarm():
    reminder = make_reminder()

    with (
        patch.object(rs.current_session_id, "get", return_value=None),
        patch.object(rs, "get_reminder", return_value=reminder),
        patch.object(rs, "mark_reminder_triggered", return_value=True),
        patch.object(rs, "start_alarm_sound") as start_alarm,
        patch.object(rs, "Notification") as notification,
    ):
        rs.trigger_reminder(reminder["id"])

    start_alarm.assert_called_once_with(reminder["id"])
    notification.assert_called_once()


def test_trigger_missing_reminder_does_nothing():
    with (
        patch.object(rs, "get_reminder", return_value=None),
        patch.object(rs, "mark_reminder_triggered") as mark_triggered,
        patch.object(rs, "start_alarm_sound") as start_alarm,
        patch.object(rs, "Notification") as notification,
    ):
        rs.trigger_reminder("missing")

    mark_triggered.assert_not_called()
    start_alarm.assert_not_called()
    notification.assert_not_called()


def test_trigger_does_not_start_alarm_if_database_update_fails():
    reminder = make_reminder()

    with (
        patch.object(rs, "get_reminder", return_value=reminder),
        patch.object(rs, "mark_reminder_triggered", return_value=False),
        patch.object(rs, "start_alarm_sound") as start_alarm,
        patch.object(rs, "Notification") as notification,
    ):
        rs.trigger_reminder(reminder["id"])

    start_alarm.assert_not_called()
    notification.assert_not_called()


def test_start_alarm_sound_plays_only_for_first_active_alarm():
    with patch.object(rs, "IS_WINDOWS", True), patch.object(rs.winsound, "PlaySound") as play_sound:
        rs.start_alarm_sound("one")
        rs.start_alarm_sound("two")

    assert rs.active_alarm_ids == {"one", "two"}
    play_sound.assert_called_once()


def test_duplicate_alarm_does_not_play_sound_again():
    with patch.object(rs, "IS_WINDOWS", True), patch.object(rs.winsound, "PlaySound") as play_sound:
        rs.start_alarm_sound("one")
        rs.start_alarm_sound("one")

    assert rs.active_alarm_ids == {"one"}
    play_sound.assert_called_once()


def test_stop_alarm_sound_keeps_shared_sound_for_remaining_alarms():
    rs.active_alarm_ids.update({"one", "two"})

    with patch.object(rs, "IS_WINDOWS", True), patch.object(rs.winsound, "PlaySound") as play_sound:
        result = rs.stop_alarm_sound("one")

    assert result is True
    assert rs.active_alarm_ids == {"two"}
    play_sound.assert_not_called()


def test_stop_last_alarm_stops_shared_sound():
    rs.active_alarm_ids.add("one")

    with patch.object(rs, "IS_WINDOWS", True), patch.object(rs.winsound, "PlaySound") as play_sound:
        result = rs.stop_alarm_sound("one")

    assert result is True
    assert not rs.active_alarm_ids
    play_sound.assert_called_once_with(None, 0)


def test_stop_unknown_alarm_returns_false():
    rs.active_alarm_ids.add("one")

    with patch.object(rs.winsound, "PlaySound") as play_sound:
        result = rs.stop_alarm_sound("unknown")

    assert result is False
    assert rs.active_alarm_ids == {"one"}
    play_sound.assert_not_called()


def test_shutdown_stops_alarm_and_scheduler():
    with (
        patch.object(rs, "stop_alarm_sound") as stop_alarm,
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(rs.scheduler, "shutdown") as shutdown,
    ):
        rs.shutdown_reminder_scheduler()

    stop_alarm.assert_called_once_with()
    shutdown.assert_called_once_with(wait=False)


def test_schedule_proactive_scan():
    with patch.object(rs.scheduler, "add_job") as add_job:
        rs.schedule_proactive_scan()

    add_job.assert_called_once()

    args, kwargs = add_job.call_args

    assert args == (rs.scan_active_sessions,)
    assert kwargs["trigger"] == "interval"
    assert kwargs["minutes"] == 5
    assert kwargs["id"] == "proactive_scan"
    assert kwargs["replace_existing"] is True
    assert kwargs["max_instances"] == 1
    assert kwargs["coalesce"] is True
    assert kwargs["next_run_time"] is not None


def test_start_scheduler_registers_proactive_scan():
    with (
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
        patch.object(rs.session_registry, "restore_all", return_value=()),
        patch.object(rs, "restore_scheduled_reminders") as restore,
        patch.object(rs, "schedule_proactive_scan") as proactive_scan,
        patch.object(rs.scheduler, "start") as start,
    ):
        rs.start_reminder_scheduler()

    restore.assert_called_once_with(())
    proactive_scan.assert_called_once_with()
    start.assert_called_once()


def test_running_scheduler_does_not_register_duplicate_proactive_scan():
    with (
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=True,
        ),
        patch.object(rs, "schedule_proactive_scan") as proactive_scan,
        patch.object(rs, "list_reminders") as list_reminders,
        patch.object(rs.scheduler, "start") as start,
    ):
        rs.start_reminder_scheduler()

    proactive_scan.assert_not_called()
    list_reminders.assert_not_called()
    start.assert_not_called()


def test_start_scheduler_preserves_existing_reminder_registration():
    reminder = make_reminder()

    with (
        patch.object(
            type(rs.scheduler),
            "running",
            new_callable=PropertyMock,
            return_value=False,
        ),
        patch.object(rs.session_registry, "restore_all", return_value=("restored-session",)),
        patch.object(rs, "restore_scheduled_reminders") as restore,
        patch.object(rs, "schedule_proactive_scan"),
        patch.object(rs.scheduler, "start"),
    ):
        rs.start_reminder_scheduler()

    restore.assert_called_once_with(("restored-session",))
    