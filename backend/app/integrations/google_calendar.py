"""Read-only Google Calendar access for connected DoIt Buddy accounts."""

import json
from datetime import datetime, timedelta, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.database.google_accounts import get_google_account, save_google_account
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID

CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"


def get_calendar_service(email: str):
    account = get_google_account(user_id=LOCAL_DEMO_USER_ID, email=email)
    if not account:
        raise ValueError("Google account is not connected.")
    if CALENDAR_EVENTS_SCOPE not in account["scopes"]:
        raise PermissionError("This Google account does not have Calendar access.")

    credentials = Credentials.from_authorized_user_info(
        json.loads(account["credentials_json"]), scopes=account["scopes"]
    )
    if not credentials.valid:
        if not (credentials.expired and credentials.refresh_token):
            raise RuntimeError("Google credentials are invalid or cannot be refreshed.")
        credentials.refresh(Request())
        save_google_account(
            user_id=LOCAL_DEMO_USER_ID,
            email=email,
            credentials_json=credentials.to_json(),
            scopes=credentials.scopes or account["scopes"],
        )
    return build("calendar", "v3", credentials=credentials, cache_discovery=False)


def list_upcoming_calendar_events(email: str, max_results: int = 10) -> list[dict]:
    """Read upcoming events from the primary calendar; never create or modify events."""
    now = datetime.now(timezone.utc)
    result = get_calendar_service(email).events().list(
        calendarId="primary",
        timeMin=now.isoformat(),
        timeMax=(now + timedelta(days=7)).isoformat(),
        maxResults=max(1, min(max_results, 20)),
        singleEvents=True,
        orderBy="startTime",
    ).execute()
    events = []
    for event in result.get("items", []):
        start = event.get("start", {}).get("dateTime") or event.get("start", {}).get("date")
        events.append({
            "summary": str(event.get("summary") or "Untitled event")[:200],
            "start": start,
            "end": event.get("end", {}).get("dateTime") or event.get("end", {}).get("date"),
            "status": event.get("status", "confirmed"),
        })
    return events
