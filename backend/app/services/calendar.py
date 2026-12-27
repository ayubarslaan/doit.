"""Language-aware formatting for read-only calendar lookups."""

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"

_UNAVAILABLE = {
    "English": "I don’t have a calendar integration connected yet, so I can’t verify your meetings.",
    "Hinglish": "Abhi calendar integration connected nahi hai, isliye main aapki meetings verify nahi kar sakta.",
    "Hindi": "अभी calendar integration जुड़ा नहीं है, इसलिए मैं आपकी meetings की पुष्टि नहीं कर सकता।",
}
_EMPTY = {
    "English": "I checked your connected calendar. There are no upcoming events in the next seven days.",
    "Hinglish": "Connected calendar check kiya. Agle saat din mein koi upcoming event nahi hai.",
    "Hindi": "आपका जुड़ा हुआ कैलेंडर देखा। अगले सात दिनों में कोई आने वाला कार्यक्रम नहीं है।",
}
_HEADING = {
    "English": "Here are the upcoming events I found:",
    "Hinglish": "Yeh aapke upcoming events hain:",
    "Hindi": "आपके आने वाले कार्यक्रम:",
}


def format_calendar_response(language: str, accounts: list[dict], list_events) -> tuple[str, list[dict]]:
    """Format verified calendar data; never infer an event or claim an unconnected account."""
    account = next((item for item in accounts if CALENDAR_SCOPE in item.get("scopes", [])), None)
    if not account:
        return _UNAVAILABLE.get(language, _UNAVAILABLE["English"]), []
    try:
        events = list_events(account["email"])
    except Exception:
        return _UNAVAILABLE.get(language, _UNAVAILABLE["English"]), []
    if not events:
        return _EMPTY.get(language, _EMPTY["English"]), []
    lines = [_HEADING.get(language, _HEADING["English"])]
    for event in events[:10]:
        lines.append(f"• {event.get('summary', 'Untitled event')} — {event.get('start') or 'Time unavailable'}")
    return "\n".join(lines), events[:10]
