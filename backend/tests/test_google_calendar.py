from app.integrations import google_calendar


class _Events:
    def __init__(self):
        self.options = None

    def list(self, **kwargs):
        self.options = kwargs
        return self

    def execute(self):
        return {"items": [
            {"summary": "Design review", "start": {"dateTime": "2026-06-04T09:00:00+05:30"}, "end": {"dateTime": "2026-06-04T09:30:00+05:30"}},
            {"summary": "Holiday", "start": {"date": "2026-06-06"}, "end": {"date": "2026-06-07"}},
        ]}


class _Service:
    def __init__(self):
        self.events_api = _Events()

    def events(self):
        return self.events_api


def test_calendar_retrieval_is_read_only_bounded_and_returns_event_details(monkeypatch):
    service = _Service()
    monkeypatch.setattr(google_calendar, "get_calendar_service", lambda email: service)

    events = google_calendar.list_upcoming_calendar_events("person@example.com", 100)

    assert len(events) == 2
    assert events[0]["summary"] == "Design review"
    assert events[1]["start"] == "2026-06-06"
    assert service.events_api.options["calendarId"] == "primary"
    assert service.events_api.options["maxResults"] == 20
    assert service.events_api.options["singleEvents"] is True
    assert service.events_api.options["orderBy"] == "startTime"


def test_calendar_response_uses_granted_scope_and_does_not_guess_when_disconnected(monkeypatch):
    from app.services.calendar import format_calendar_response

    response, events = format_calendar_response("English", [], lambda email: [])

    assert "calendar integration connected" in response
    assert events == []


def test_calendar_response_reports_only_events_from_connected_account(monkeypatch):
    from app.services.calendar import format_calendar_response

    scope = "https://www.googleapis.com/auth/calendar.events"
    response, events = format_calendar_response("English", [
        {"email": "person@example.com", "scopes": [scope]}
    ], lambda email: [
        {"summary": "Design review", "start": "2026-06-04T09:00:00+05:30", "end": "2026-06-04T09:30:00+05:30"}
    ])

    assert "Design review" in response
    assert events[0]["summary"] == "Design review"
