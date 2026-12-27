from datetime import datetime
from zoneinfo import ZoneInfo

import winsound

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from winotify import Notification, audio
from app.proactive.service import scan_for_recommendations
from app.services.sessions import current_session_id, session_registry

from app.database.reminder_store import (
    get_reminder,
    mark_reminder_triggered,
)


scheduler = BackgroundScheduler(
    timezone=ZoneInfo("Asia/Kolkata")
)

ALARM_SOUND_PATH = r"C:\WINDOWS\Media\Alarm01.wav"
active_alarm_ids: set[str] = set()


def start_alarm_sound(reminder_id: str):
    """Register an active reminder and start the shared alarm sound."""
    if reminder_id in active_alarm_ids:
        return

    active_alarm_ids.add(reminder_id)

    if len(active_alarm_ids) == 1:
        try:
            winsound.PlaySound(
                ALARM_SOUND_PATH,
                winsound.SND_FILENAME
                | winsound.SND_ASYNC
                | winsound.SND_LOOP,
            )

            print("[DoIt] Alarm sound started.")

        except Exception as error:
            print(f"[DoIt] Alarm playback failed: {error}")

    print(f"[DoIt] Active alarms: {len(active_alarm_ids)}")



def stop_alarm_sound(reminder_id: str | None = None):
    """Remove one reminder or stop all active reminder alarms."""

    if not active_alarm_ids:
        return False

    if reminder_id is None:
        active_alarm_ids.clear()
    else:
        if reminder_id not in active_alarm_ids:
            return False

        active_alarm_ids.remove(reminder_id)

    if not active_alarm_ids:
        winsound.PlaySound(None, 0)
        print("[DoIt] All alarm sounds stopped.")
    else:
        print(f"[DoIt] Remaining active alarms: {len(active_alarm_ids)}")

    return True


def trigger_reminder(reminder_id: str):
    """Trigger a reminder, show notification and play alarm."""
    reminder = get_reminder(reminder_id)

    if not reminder:
        return

    session_id = current_session_id.get() or "session"
    alarm_id = f"{session_id}:{reminder_id}"
    updated = mark_reminder_triggered(reminder_id)

    if updated:
        start_alarm_sound(alarm_id)

        try:
            notification = Notification(
                app_id="DoIt Buddy",
                title="DoIt Buddy Reminder",
                msg=reminder["title"],
                duration="long",
            )

            notification.set_audio(audio.Silent, loop=False)
            notification.show()

        except Exception as error:
            print(f"[DoIt] Notification failed: {error}")


def schedule_reminder(reminder: dict):
    """Register a one-time or recurring reminder with APScheduler."""
    if reminder["status"] != "scheduled":
        return

    scheduled_at = datetime.fromisoformat(reminder["scheduled_at"])
    timezone_name = reminder.get("timezone", "Asia/Kolkata")
    local_time = scheduled_at.astimezone(ZoneInfo(timezone_name))

    repeat_rule = reminder.get("repeat_rule")

    if repeat_rule:
        trigger_options = {
            "hour": local_time.hour,
            "minute": local_time.minute,
            "timezone": ZoneInfo(timezone_name),
        }

        if repeat_rule == "daily":
            trigger = CronTrigger(**trigger_options)

        elif repeat_rule == "weekdays":
            trigger = CronTrigger(
                day_of_week="mon-fri",
                **trigger_options,
            )

        elif repeat_rule == "weekly":
            trigger = CronTrigger(
                day_of_week=local_time.strftime("%a").lower(),
                **trigger_options,
            )

        elif repeat_rule == "monthly":
            trigger = CronTrigger(
                day=local_time.day,
                **trigger_options,
            )

        else:
            raise ValueError(f"Unsupported repeat rule: {repeat_rule}")

    else:
        trigger = "date"

    session_id = current_session_id.get()
    if not session_id:
        return
    scheduler.add_job(
        trigger_session_reminder,
        trigger=trigger,
        **({"run_date": scheduled_at} if trigger == "date" else {}),
        args=[session_id, reminder["id"]],
        id=f"{session_id}:{reminder['id']}",
        replace_existing=True,
        misfire_grace_time=None,
    )

def schedule_proactive_scan():
    """Register the periodic proactive recommendation scan."""
    scheduler.add_job(
        scan_active_sessions,
        trigger="interval",
        minutes=5,
        id="proactive_scan",
        replace_existing=True,
        next_run_time=datetime.now(scheduler.timezone),
        max_instances=1,
        coalesce=True,
    )


def trigger_session_reminder(session_id: str, reminder_id: str):
    if not session_registry.database_uri(session_id):
        job = scheduler.get_job(f"{session_id}:{reminder_id}")
        if job:
            scheduler.remove_job(job.id)
        return
    token = current_session_id.set(session_id)
    try:
        trigger_reminder(reminder_id)
    finally:
        current_session_id.reset(token)


def scan_active_sessions():
    for session_id in session_registry.active_ids():
        token = current_session_id.set(session_id)
        try:
            scan_for_recommendations()
        except Exception:
            # Proactive scans must not expose session data through logs.
            pass
        finally:
            current_session_id.reset(token)

def start_reminder_scheduler():
    """Load reminders and start reminder and proactive scheduling."""
    if scheduler.running:
        return

    schedule_proactive_scan()

    scheduler.start()
    print("[DoIt] Reminder and proactive schedulers started.")
    

def shutdown_reminder_scheduler():
    """Stop the scheduler and any active alarm."""
    stop_alarm_sound()

    if scheduler.running:
        scheduler.shutdown(wait=False)
        print("[DoIt] Reminder scheduler stopped.")
