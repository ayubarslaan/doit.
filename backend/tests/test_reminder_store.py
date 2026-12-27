from datetime import datetime, timedelta, timezone

import pytest

from app.database import store
from app.database import reminder_store


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)

    store.initialize_database()


def future_time():
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def test_create_and_get_reminder(isolated_db):
    reminder = reminder_store.create_reminder(
        title="Test reminder",
        scheduled_at=future_time(),
    )

    assert reminder["title"] == "Test reminder"
    assert reminder["status"] == "scheduled"
    assert reminder["timezone"] == "Asia/Kolkata"
    assert reminder["repeat_rule"] is None

    fetched = reminder_store.get_reminder(reminder["id"])
    assert fetched == reminder


def test_list_reminders_by_status(isolated_db):
    reminder_store.create_reminder("First", future_time())
    reminder_store.create_reminder("Second", future_time())

    reminders = reminder_store.list_reminders(status="scheduled")

    assert len(reminders) == 2
    assert all(item["status"] == "scheduled" for item in reminders)


def test_cancel_scheduled_reminder(isolated_db):
    reminder = reminder_store.create_reminder("Cancel me", future_time())

    assert reminder_store.cancel_reminder(reminder["id"]) is True

    updated = reminder_store.get_reminder(reminder["id"])
    assert updated["status"] == "cancelled"


def test_cancel_only_works_once(isolated_db):
    reminder = reminder_store.create_reminder("Cancel once", future_time())

    assert reminder_store.cancel_reminder(reminder["id"]) is True
    assert reminder_store.cancel_reminder(reminder["id"]) is False


def test_trigger_scheduled_reminder(isolated_db):
    reminder = reminder_store.create_reminder("Trigger me", future_time())

    assert reminder_store.mark_reminder_triggered(reminder["id"]) is True

    updated = reminder_store.get_reminder(reminder["id"])
    assert updated["status"] == "triggered"
    assert updated["triggered_at"] is not None


def test_acknowledge_one_time_reminder(isolated_db):
    reminder = reminder_store.create_reminder("One time", future_time())

    reminder_store.mark_reminder_triggered(reminder["id"])

    assert reminder_store.mark_reminder_acknowledged(reminder["id"]) is True

    updated = reminder_store.get_reminder(reminder["id"])
    assert updated["status"] == "acknowledged"


def test_acknowledge_recurring_reminder_reschedules_it(isolated_db):
    reminder = reminder_store.create_reminder(
        title="Daily reminder",
        scheduled_at=future_time(),
        repeat_rule="daily",
    )

    reminder_store.mark_reminder_triggered(reminder["id"])

    assert reminder_store.mark_reminder_acknowledged(reminder["id"]) is True

    updated = reminder_store.get_reminder(reminder["id"])
    assert updated["status"] == "scheduled"


def test_cannot_trigger_cancelled_reminder(isolated_db):
    reminder = reminder_store.create_reminder("Cancelled", future_time())

    reminder_store.cancel_reminder(reminder["id"])

    assert reminder_store.mark_reminder_triggered(reminder["id"]) is False


def test_cannot_acknowledge_untriggered_reminder(isolated_db):
    reminder = reminder_store.create_reminder("Not triggered", future_time())

    assert reminder_store.mark_reminder_acknowledged(reminder["id"]) is False
