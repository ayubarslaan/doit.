import logging
logger = logging.getLogger(__name__)
import secrets
import os

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
import json
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.database.google_accounts import (
    initialize_google_storage,
    create_oauth_state,
    consume_oauth_state,
    save_google_account,
    get_google_account,
    list_google_accounts,
)

from app.integrations.google_oauth import (
    LOCAL_DEMO_USER_ID,
    build_authorization_url,
    exchange_authorization_code,
    serialize_credentials,
    get_google_email,
    get_google_client_config,
)
from app.integrations.google_calendar import list_upcoming_calendar_events

router = APIRouter(prefix="/auth/google", tags=["Google Authentication"])


def _verified_google_accounts() -> list[dict]:
    """Return only stored accounts that still authenticate with Google."""
    try:
        # Encrypted account rows can outlive the OAuth app credentials. In
        # that case they must not be presented as connected.
        get_google_client_config()
    except RuntimeError:
        return []

    verified = []
    for stored in list_google_accounts(LOCAL_DEMO_USER_ID):
        email = stored.get("email")
        if not email:
            continue
        try:
            account = get_google_account(LOCAL_DEMO_USER_ID, email)
            if not account:
                continue
            credentials = Credentials.from_authorized_user_info(
                json.loads(account["credentials_json"]),
                scopes=account["scopes"],
            )
            if not credentials.valid:
                if not (credentials.expired and credentials.refresh_token):
                    continue
                credentials.refresh(GoogleRequest())
                save_google_account(
                    user_id=LOCAL_DEMO_USER_ID,
                    email=email,
                    credentials_json=credentials.to_json(),
                    scopes=credentials.scopes or account["scopes"],
                )

            identity = build(
                "oauth2", "v2", credentials=credentials, cache_discovery=False
            ).userinfo().get().execute()
            authenticated_email = identity.get("email")
            if (
                identity.get("verified_email") is True
                and authenticated_email
                and authenticated_email.casefold() == email.casefold()
            ):
                verified.append({**stored, "email": authenticated_email})
        except Exception:
            # Invalid, revoked, or unverifiable tokens are disconnected. Keep
            # the failure private and let the user reconnect through OAuth.
            logger.info("Stored Google account failed connection verification.")
    return verified


@router.get("/login")
async def google_login():
    initialize_google_storage()
    state = secrets.token_urlsafe(32)

    try:
        authorization_url, _, code_verifier = build_authorization_url(state)

        create_oauth_state(
            state=state,
            user_id=LOCAL_DEMO_USER_ID,
            code_verifier=code_verifier,
        )

        return RedirectResponse(authorization_url)

    except Exception as exc:
        logger.warning("Unable to start Google authorization exception_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unable to start Google authorization.",
        )



@router.get("/callback")
async def google_callback(request: Request):
    initialize_google_storage()

    state = request.query_params.get("state")

    if not state:
        raise HTTPException(
            status_code=400,
            detail="OAuth state is missing.",
        )

    oauth_data = consume_oauth_state(state)

    if not oauth_data:
        raise HTTPException(
            status_code=400,
            detail="OAuth state is invalid, expired, or already used.",
        )

    if request.query_params.get("error"):
        raise HTTPException(
            status_code=400,
            detail="Google authorization was denied.",
        )

    try:
        credentials = exchange_authorization_code(
            callback_url=str(request.url),
            state=state,
            code_verifier=oauth_data["code_verifier"],
        )

        email = get_google_email(credentials)

        # Google can omit refresh_token on later grants. Preserve the existing
        # encrypted refresh token so a reconnect does not silently expire.
        if not credentials.refresh_token:
            existing = get_google_account(oauth_data["user_id"], email)
            if existing:
                previous = Credentials.from_authorized_user_info(
                    json.loads(existing["credentials_json"]),
                    scopes=existing["scopes"],
                )
                credentials.refresh_token = previous.refresh_token

        save_google_account(
            user_id=oauth_data["user_id"],
            email=email,
            credentials_json=serialize_credentials(credentials),
            scopes=credentials.scopes or [],
        )

        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")
        return RedirectResponse(
            f"{frontend_url}/?google_connected=1",
            status_code=303,
        )

    except Exception as exc:
        logger.warning("Google OAuth callback failed exception_type=%s", type(exc).__name__)
        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")
        from urllib.parse import urlencode
        return RedirectResponse(
            f"{frontend_url}/?google_connected=0&{urlencode({'reason': 'authorization_failed'})}",
            status_code=303,
        )
    

@router.get("/status")
async def google_connection_status(response: Response):
    initialize_google_storage()
    accounts = _verified_google_accounts()
    response.headers["Cache-Control"] = "no-store, private"

    return {
        "connected": len(accounts) > 0,
        "accounts": accounts,
    }


@router.get("/day")
async def google_day(response: Response):
    accounts = _verified_google_accounts()
    response.headers["Cache-Control"] = "no-store, private"
    if not accounts:
        return {"connected": False, "email": None, "events": []}
    email = accounts[0]["email"]
    try:
        events = list_upcoming_calendar_events(email, max_results=10)
    except PermissionError:
        events = []
    return {"connected": True, "email": email, "events": events}

