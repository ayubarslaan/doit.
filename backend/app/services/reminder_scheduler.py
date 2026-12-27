"""Reminder scheduler with optional platform-specific desktop notifications."""
from datetime import datetime
import os
import shutil
import subprocess
from zoneinfo import ZoneInfo

try:
    import winsound
except ImportError:
    class _UnavailableWinSound:
        SND_FILENAME = 1
        SND_ASYNC = 2
        SND_LOOP = 8
        @staticmethod
        def PlaySound(*args, **kwargs):
            return None
    winsound = _UnavailableWinSound()

try:
    from winotify import Notification, audio
except ImportError:
    class _Audio:
        Silent = None
    class Notification:
        def __init__(self, **kwargs): self.kwargs = kwargs
        def set_audio(self, *args, **kwargs): pass
        def show(self): pass
    audio = _Audio()

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from app.database.reminder_store import get_reminder, list_reminders, mark_reminder_triggered
from app.database.store import initialize_database
from app.proactive.service import scan_for_recommendations
from app.services.sessions import current_session_id, session_registry

scheduler = BackgroundScheduler(timezone=ZoneInfo("Asia/Kolkata"))
ALARM_SOUND_PATH = r"C:\WINDOWS\Media\Alarm01.wav"
active_alarm_ids: set[str] = set()
IS_WINDOWS = os.name == "nt"


def start_alarm_sound(reminder_id: str):
    if reminder_id in active_alarm_ids:
        return
    active_alarm_ids.add(reminder_id)
    if len(active_alarm_ids) == 1 and IS_WINDOWS:
        try:
            winsound.PlaySound(ALARM_SOUND_PATH, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
        except Exception:
            pass


def stop_alarm_sound(reminder_id: str | None = None):
    if not active_alarm_ids:
        return False
    if reminder_id is None:
        active_alarm_ids.clear()
    elif reminder_id in active_alarm_ids:
        active_alarm_ids.remove(reminder_id)
    else:
        return False
    if not active_alarm_ids and IS_WINDOWS:
        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass
    return True


def _show_notification(title: str):
    try:
        if os.name == "nt":
            item = Notification(app_id="DoIt Buddy", title="DoIt Buddy Reminder", msg=title, duration="long")
            item.set_audio(audio.Silent, loop=False)
            item.show()
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "DoIt Buddy Reminder", title], check=False, timeout=3, capture_output=True)
    except Exception:
        pass


def trigger_reminder(reminder_id: str):
    reminder = get_reminder(reminder_id)
    if not reminder:
        return
    session_id = current_session_id.get()
    alarm_id = f"{session_id}:{reminder_id}" if session_id else reminder_id
    if mark_reminder_triggered(reminder_id):
        start_alarm_sound(alarm_id)
        _show_notification(reminder["title"])


def schedule_reminder(reminder: dict):
    if reminder["status"] != "scheduled":
        return
    scheduled_at = datetime.fromisoformat(reminder["scheduled_at"])
    timezone_name = reminder.get("timezone", "Asia/Kolkata")
    local_time = scheduled_at.astimezone(ZoneInfo(timezone_name))
    repeat_rule = reminder.get("repeat_rule")
    if repeat_rule:
        options = {"hour": local_time.hour, "minute": local_time.minute, "timezone": ZoneInfo(timezone_name)}
        if repeat_rule == "daily":
            trigger = CronTrigger(**options)
        elif repeat_rule == "weekdays":
            trigger = CronTrigger(day_of_week="mon-fri", **options)
        elif repeat_rule == "weekly":
            trigger = CronTrigger(day_of_week=local_time.strftime("%a").lower(), **options)
        elif repeat_rule == "monthly":
            trigger = CronTrigger(day=local_time.day, **options)
        else:
            raise ValueError(f"Unsupported repeat rule: {repeat_rule}")
    else:
        trigger = "date"
    session_id = current_session_id.get()
    callback = trigger_session_reminder if session_id else trigger_reminder
    args = [session_id, reminder["id"]] if session_id else [reminder["id"]]
    job_id = f"{session_id}:{reminder['id']}" if session_id else reminder["id"]
    scheduler.add_job(
        callback, trigger=trigger,
        **({"run_date": scheduled_at} if trigger == "date" else {}),
        args=args, id=job_id, replace_existing=True, misfire_grace_time=None,
    )


def schedule_proactive_scan():
    scheduler.add_job(scan_active_sessions, trigger="interval", minutes=5,
                      id="proactive_scan", replace_existing=True,
                      next_run_time=datetime.now(scheduler.timezone),
                      max_instances=1, coalesce=True)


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
    for session_id in (session_ids if session_ids is not None else session_registry.active_ids()):
        token = current_session_id.set(session_id)
        try:
            scan_for_recommendations()
        except Exception:
            pass
        finally:
            current_session_id.reset(token)


def restore_scheduled_reminders(session_ids=None):
    """Re-register scheduled reminders after a backend restart."""
    for session_id in (session_ids if session_ids is not None else session_registry.active_ids()):
        token = current_session_id.set(session_id)
        try:
            initialize_database()
            for reminder in list_reminders(status="scheduled"):
                schedule_reminder(reminder)
        except Exception:
            pass
        finally:
            current_session_id.reset(token)


def start_reminder_scheduler():
    if scheduler.running:
        return
    restored_sessions = session_registry.restore_all()
    restore_scheduled_reminders(restored_sessions)
    schedule_proactive_scan()
    scheduler.start()


def shutdown_reminder_scheduler():
    stop_alarm_sound()
    if scheduler.running:
        scheduler.shutdown(wait=False)
