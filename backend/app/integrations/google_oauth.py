import json
import os

from dotenv import load_dotenv
from google_auth_oauthlib.flow import Flow

from app.core.config import ENV_FILE

load_dotenv(ENV_FILE, override=False)

GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


LOCAL_DEMO_USER_ID = "local-demo-user"


def get_google_client_config():
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")

    if not all([client_id, client_secret, redirect_uri]):
        raise RuntimeError("Google OAuth configuration is incomplete.")

    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }


def create_google_flow(state=None):
    flow = Flow.from_client_config(
        get_google_client_config(),
        scopes=GOOGLE_SCOPES,
        state=state,
        autogenerate_code_verifier=True,
    )

    flow.redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")
    return flow



def build_authorization_url(state: str):
    flow = create_google_flow(state)

    authorization_url, returned_state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )

    code_verifier = flow.code_verifier

    if not code_verifier:
        raise RuntimeError("PKCE code verifier was not generated.")

    return authorization_url, returned_state, code_verifier


def exchange_authorization_code(
    callback_url: str,
    state: str,
    code_verifier: str,
):
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "")

    # Allow HTTP only for local development.
    if redirect_uri.startswith((
        "http://localhost:",
        "http://127.0.0.1:",
    )):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

    flow = create_google_flow(state)
    flow.code_verifier = code_verifier

    flow.fetch_token(
        authorization_response=callback_url,
        code_verifier=code_verifier,
    )

    return flow.credentials


def serialize_credentials(credentials):
    return credentials.to_json()


def get_google_email(credentials):
    if not credentials.id_token:
        raise RuntimeError("Google did not return an identity token.")

    import google.auth.transport.requests
    from google.oauth2 import id_token

    request = google.auth.transport.requests.Request()

    identity = id_token.verify_oauth2_token(
        credentials.id_token,
        request,
        audience=os.getenv("GOOGLE_CLIENT_ID"),
    )

    email = identity.get("email")

    if not email or not identity.get("email_verified"):
        raise RuntimeError("Google account email could not be verified.")

    return email
