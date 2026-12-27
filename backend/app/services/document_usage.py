"""Atomic server-side reservations and auditable Sarvam Document AI usage."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from app.core import config
from app.database.store import get_connection

OPERATIONS = frozenset({"parse", "extract", "classify", "split", "translate"})


class UsageLimitError(ValueError):
    pass


def document_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def estimate_cost(operation: str, pages: int) -> Decimal:
    if operation not in OPERATIONS:
        raise UsageLimitError("Unsupported document operation.")
    return config.SARVAM_DOC_COSTS_PER_PAGE[operation] * pages


def reserve_document(*, session_id: str, data: bytes, pages: int, operation: str,
                     confirmed: bool, user_id: str = "local-demo-user") -> dict:
    if not confirmed:
        raise UsageLimitError("Explicit cost confirmation is required before processing.")
    if not data:
        raise UsageLimitError("Document is empty.")
    if len(data) > config.SARVAM_DOC_MAX_FILE_MB * 1024 * 1024:
        raise UsageLimitError("Document exceeds the configured file size limit.")
    if pages < 1 or pages > config.SARVAM_DOC_MAX_PAGES:
        raise UsageLimitError("Document page count exceeds the configured limit.")
    if operation not in OPERATIONS:
        raise UsageLimitError("Unsupported document operation.")
    digest = document_sha256(data)
    cost = estimate_cost(operation, pages)
    now = datetime.now(timezone.utc)
    day, month = now.date().isoformat(), now.strftime("%Y-%m")
    reservation_id = str(uuid4())
    with get_connection() as db:
        db.execute("PRAGMA busy_timeout=10000")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS sarvam_doc_usage (
          id TEXT PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
          document_hash TEXT NOT NULL, operation TEXT NOT NULL, pages INTEGER NOT NULL,
          estimated_cost TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
          retry_count INTEGER NOT NULL DEFAULT 0, detail TEXT)""")
        if db.execute("SELECT 1 FROM sarvam_doc_usage WHERE user_id=? AND document_hash=? AND operation=? AND status IN ('reserved','submitted','completed','uncertain')", (user_id,digest,operation)).fetchone():
            raise UsageLimitError("This document operation was already reserved or processed.")
        session_count = db.execute("SELECT COUNT(DISTINCT document_hash) FROM sarvam_doc_usage WHERE user_id=? AND session_id=? AND status!='rejected'", (user_id,session_id)).fetchone()[0]
        if session_count >= config.SARVAM_DOC_MAX_SESSION_FILES:
            raise UsageLimitError("Session document limit reached.")
        active = db.execute("SELECT COUNT(*) FROM sarvam_doc_usage WHERE status IN ('reserved','submitted','uncertain')").fetchone()[0]
        if active >= config.SARVAM_DOC_MAX_CONCURRENT_JOBS:
            raise UsageLimitError("Concurrent document job limit reached.")
        used_pages = db.execute("SELECT COALESCE(SUM(pages),0) FROM sarvam_doc_usage WHERE substr(created_at,1,10)=? AND status!='rejected'", (day,)).fetchone()[0]
        if used_pages + pages > config.SARVAM_DOC_DAILY_PAGE_LIMIT:
            raise UsageLimitError("Daily processed page limit exceeded.")
        used_cost = db.execute("SELECT COALESCE(SUM(CAST(estimated_cost AS REAL)),0) FROM sarvam_doc_usage WHERE substr(created_at,1,7)=? AND status!='rejected'", (month,)).fetchone()[0]
        if Decimal(str(used_cost)) + cost > config.SARVAM_DOC_MONTHLY_BUDGET:
            raise UsageLimitError("Monthly Sarvam Document AI budget exhausted.")
        db.execute("INSERT INTO sarvam_doc_usage VALUES (?,?,?,?,?,?,?,?,?,?,?)", (reservation_id,user_id,session_id,digest,operation,pages,str(cost),"reserved",now.isoformat(),0,None))
    return {"reservation_id": reservation_id, "document_sha256": digest, "operation": operation,
            "pages": pages, "estimated_cost": str(cost), "currency": "configured billing units",
            "status": "reserved"}


def get_reservation(reservation_id: str) -> dict | None:
    with get_connection() as db:
        row = db.execute("SELECT * FROM sarvam_doc_usage WHERE id=?", (reservation_id,)).fetchone()
        return dict(row) if row else None


def update_reservation(reservation_id: str, status: str, detail: str | None = None) -> None:
    if status not in {"submitted", "completed", "failed", "uncertain"}:
        raise UsageLimitError("Invalid reservation status.")
    with get_connection() as db:
        db.execute("UPDATE sarvam_doc_usage SET status=?, detail=? WHERE id=?", (status, detail, reservation_id))


def retry_allowed(reservation_id: str) -> bool:
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT retry_count,status FROM sarvam_doc_usage WHERE id=?", (reservation_id,)).fetchone()
        if not row or row["status"] != "failed" or row["retry_count"] >= config.SARVAM_DOC_MAX_RETRIES:
            return False
        db.execute("UPDATE sarvam_doc_usage SET retry_count=retry_count+1,status='reserved' WHERE id=?", (reservation_id,))
        return True
