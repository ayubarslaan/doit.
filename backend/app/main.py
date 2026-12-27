from contextlib import asynccontextmanager
import asyncio
import os
import logging
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.conversations import router as conversations_router
from app.api.google_auth import router as google_auth_router
from app.api.tasks import router as tasks_router
from app.api.executions import router as executions_router
from app.api.reminders import router as reminders_router
from app.api.gmail import router as gmail_router
from app.api.voice import router as voice_router
from app.api.recommendations import router as recommendations_router
from app.api.worlds import router as worlds_router
from app.api.contextual import router as contextual_router
from app.api.speech import router as speech_router
from app.api.assistant import router as assistant_router
from app.api.document_usage import router as document_usage_router
from app.api.sessions import router as sessions_router
from app.middleware.session_context import SessionContextMiddleware
from app.services.sessions import session_registry
from app.services.reminder_scheduler import (
    start_reminder_scheduler,
    shutdown_reminder_scheduler,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_reminder_scheduler()
    async def expire_abandoned_sessions():
        while True:
            session_registry.purge_expired()
            await asyncio.sleep(30)

    expiry_task = asyncio.create_task(expire_abandoned_sessions())
    yield
    expiry_task.cancel()
    shutdown_reminder_scheduler()
    session_registry.clear_all()


app = FastAPI(
    title="DoIt Buddy",
    description="Autonomous Task Execution Agent",
    version="0.1.0",
    lifespan=lifespan,
)


class _AccessLogPrivacyFilter(logging.Filter):
    """Remove query parameters (OAuth codes and account addresses) from access logs."""
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str) and "?" in args[2]:
                args[2] = urlsplit(args[2]).path
                record.args = tuple(args)
        return True


logging.getLogger("uvicorn.access").addFilter(_AccessLogPrivacyFilter())

frontend_origin = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys([frontend_origin, "http://localhost:3000", "http://127.0.0.1:3000"])),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SessionContextMiddleware)
app.include_router(conversations_router)
app.include_router(tasks_router)
app.include_router(executions_router)
app.include_router(google_auth_router)

app.include_router(reminders_router)
app.include_router(gmail_router)
app.include_router(voice_router)
app.include_router(recommendations_router)
app.include_router(worlds_router)
app.include_router(contextual_router)
app.include_router(speech_router)
app.include_router(assistant_router)
app.include_router(document_usage_router)
app.include_router(sessions_router)
@app.get("/")
async def root():
    return {
        "name": "DoIt Buddy",
        "status": "running",
        "message": "Autonomous task execution system",
    }


@app.get("/health")
async def health():
    return {"status": "healthy"}
