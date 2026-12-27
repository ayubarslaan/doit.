from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from app.database.reminder_store import (
    create_reminder,
    get_reminder,
    list_reminders,
    cancel_reminder,
    mark_reminder_acknowledged,
)


from app.services.reminder_scheduler import (
    scheduler,
    schedule_reminder,
    stop_alarm_sound,
)
from app.services.sessions import current_session_id



router = APIRouter(prefix="/api/reminders", tags=["Reminders"])


class ReminderRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    scheduled_at: datetime
    repeat_rule: Literal[
        "daily",
        "weekdays",
        "weekly",
        "monthly",
    ] | None = None



@router.post("/")
async def create_new_reminder(request: ReminderRequest):
    scheduled_at = request.scheduled_at

    if scheduled_at.tzinfo is None:
        raise HTTPException(
            status_code=400,
            detail="scheduled_at must include a timezone",
        )

    if scheduled_at <= datetime.now(timezone.utc):
        raise HTTPException(
            status_code=400,
            detail="Reminder time must be in the future",
        )

    reminder = create_reminder(
    title=request.title,
    scheduled_at=scheduled_at.isoformat(),
    repeat_rule=request.repeat_rule,
)
    

    if scheduler.running:
        schedule_reminder(reminder)

    return {
        "success": True,
        "message": "Reminder scheduled successfully",
        "reminder": reminder,
    }


@router.get("/")
async def get_reminders():
    return {
        "success": True,
        "reminders": list_reminders(),
    }


@router.delete("/{reminder_id}")
async def delete_reminder(reminder_id: str):
    reminders = list_reminders()
    reminder = next(
        (item for item in reminders if item["id"] == reminder_id),
        None,
    )

    if reminder is None:
        raise HTTPException(status_code=404, detail="Reminder not found")

    if not cancel_reminder(reminder_id):
        raise HTTPException(
            status_code=400,
            detail="Reminder cannot be cancelled",
        )

    if scheduler.running:
        job_id = f"{current_session_id.get()}:{reminder_id}"
        job = scheduler.get_job(job_id)
        if job:
            scheduler.remove_job(job_id)
        stop_alarm_sound(job_id)

    return {
        "success": True,
        "message": "Reminder cancelled successfully",
        "reminder_id": reminder_id,
    }


@router.post("/{reminder_id}/acknowledge")
async def acknowledge_reminder(reminder_id: str):
    reminder = get_reminder(reminder_id)

    if reminder is None:
        raise HTTPException(
            status_code=404,
            detail="Reminder not found",
        )

    if reminder["status"] != "triggered":
        raise HTTPException(
            status_code=400,
            detail="Reminder has not been triggered",
        )

    stopped = stop_alarm_sound(reminder_id)

    acknowledged = mark_reminder_acknowledged(reminder_id)

    if not acknowledged:
        raise HTTPException(
            status_code=400,
            detail="Reminder could not be acknowledged",
        )

    return {
        "success": True,
        "message": (
            "Alarm acknowledged and stopped"
            if stopped
            else "Reminder acknowledged; no active alarm sound"
        ),
        "reminder_id": reminder_id,
    }
