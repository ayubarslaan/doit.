from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
import os

from app.services.sessions import current_session_id, session_registry

router = APIRouter(prefix="/auth/session", tags=["Session"])


@router.post("/logout")
async def logout(request: Request):
    session_id = current_session_id.get()
    session_registry.end(session_id)
    secure = request.url.scheme == "https" or os.getenv("DOIT_COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
    response = JSONResponse({"success": True, "session_ended": True})
    response.delete_cookie(
        "doit_session", path="/", httponly=True, secure=secure,
        samesite="none" if secure else "lax",
    )
    return response
