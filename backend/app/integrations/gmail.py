import json
import base64
from email.utils import parsedate_to_datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.database.google_accounts import (
    get_google_account,
    save_google_account,
)

from app.integrations.google_oauth import LOCAL_DEMO_USER_ID


GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"



def list_gmail_messages(email: str, max_results: int = 10, query: str = ""):
    """List recent Gmail messages for a connected account."""

    max_results = max(1, min(max_results, 20))

    service = get_gmail_service(email)

    response = service.users().messages().list(
        userId="me",
        maxResults=max_results,
        q=query or None,
    ).execute()

    messages = response.get("messages", [])
    results = []

    for message in messages:
        details = service.users().messages().get(
            userId="me",
            id=message["id"],
            format="full",
        ).execute()

        payload = details.get("payload", {})
        headers = {
            header["name"].lower(): header["value"]
            for header in payload.get("headers", [])
        }

        results.append({
            "id": details["id"],
            "thread_id": details.get("threadId"),
            "sender": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", "(No subject)"),
            "date": headers.get("date", ""),
            "body": _extract_body(payload),
            "snippet": details.get("snippet", ""),
        })

    return results


def get_gmail_service(email: str):
    """
    Build an authenticated Gmail API service for a connected account.
    Refresh expired credentials and persist updated tokens securely.
    """

    account = get_google_account(
        user_id=LOCAL_DEMO_USER_ID,
        email=email,
    )

    if not account:
        raise ValueError("Google account is not connected.")

    credentials_data = json.loads(account["credentials_json"])

    credentials = Credentials.from_authorized_user_info(
        credentials_data,
        scopes=account["scopes"],
    )

    if GMAIL_READ_SCOPE not in account["scopes"]:
        raise PermissionError(
            "This Google account does not have Gmail read permission."
        )

    if not credentials.valid:
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())

            save_google_account(
                user_id=LOCAL_DEMO_USER_ID,
                email=email,
                credentials_json=credentials.to_json(),
                scopes=credentials.scopes or account["scopes"],
            )
        else:
            raise RuntimeError(
                "Google credentials are invalid or cannot be refreshed. "
                "Reconnect the Google account."
            )

    return build(
        "gmail",
        "v1",
        credentials=credentials,
        cache_discovery=False,
    )
def _decode_body(data: str) -> str:
    """Decode Gmail's URL-safe Base64 message body."""
    if not data:
        return ""

    decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    return decoded.decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    """Extract readable text from a Gmail message payload."""
    plain_text = []
    html_text = []

    def walk(part):
        mime_type = part.get("mimeType", "")
        body_data = part.get("body", {}).get("data")

        if body_data:
            content = _decode_body(body_data)

            if mime_type == "text/plain":
                plain_text.append(content)
            elif mime_type == "text/html":
                html_text.append(content)

        for child in part.get("parts", []):
            walk(child)

    walk(payload)

    if plain_text:
        return "\n".join(plain_text).strip()

    if html_text:
        return "\n".join(html_text).strip()

    return ""


def list_gmail_messages(email: str, max_results: int = 10, query: str = ""):
    """List recent Gmail messages for a connected account."""

    max_results = max(1, min(max_results, 20))

    service = get_gmail_service(email)

    response = service.users().messages().list(
        userId="me",
        maxResults=max_results,
        q=query or None,
    ).execute()

    messages = response.get("messages", [])
    results = []

    for message in messages:
        details = service.users().messages().get(
            userId="me",
            id=message["id"],
            format="full",
        ).execute()

        payload = details.get("payload", {})
        headers = {
            header["name"].lower(): header["value"]
            for header in payload.get("headers", [])
        }

        results.append({
            "id": details["id"],
            "thread_id": details.get("threadId"),
            "sender": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", "(No subject)"),
            "date": headers.get("date", ""),
            "body": _extract_body(payload),
            "snippet": details.get("snippet", ""),
        })

    return results
def get_gmail_message(email: str, message_id: str) -> dict:
    """Retrieve one Gmail message for a connected account."""

    if not message_id or not message_id.strip():
        raise ValueError("Message ID cannot be empty.")

    service = get_gmail_service(email)

    details = service.users().messages().get(
        userId="me",
        id=message_id,
        format="full",
    ).execute()

    payload = details.get("payload", {})

    headers = {
        header["name"].lower(): header["value"]
        for header in payload.get("headers", [])
    }

    return {
        "id": details["id"],
        "thread_id": details.get("threadId"),
        "sender": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", "(No subject)"),
        "date": headers.get("date", ""),
        "body": _extract_body(payload),
        "snippet": details.get("snippet", ""),
    }
