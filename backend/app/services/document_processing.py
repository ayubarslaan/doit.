"""Sarvam Document AI Parse jobs, tied to pre-approved usage reservations."""
import json
import logging
import time
from pathlib import Path

from app.core.config import get_sarvam_api_key
from app.database.store import get_connection
from app.integrations.sarvam import log_sarvam_failure
from app.services.document_usage import get_reservation, update_reservation

logger = logging.getLogger(__name__)
TERMINAL = {"completed", "partially_completed", "failed", "rejected"}


def initialize_documents():
    with get_connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS sarvam_documents (
          id TEXT PRIMARY KEY, reservation_id TEXT UNIQUE NOT NULL, user_id TEXT NOT NULL,
          session_id TEXT NOT NULL, document_hash TEXT NOT NULL, filename TEXT NOT NULL,
          mime_type TEXT NOT NULL, job_id TEXT, status TEXT NOT NULL, content TEXT,
          detail TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")


def get_doc_client():
    from sarvamai import SarvamAI
    return SarvamAI(api_subscription_key=get_sarvam_api_key())


def submit_parse(*, reservation_id: str, data: bytes, filename: str, mime_type: str,
                 language: str = "en-IN", user_id: str = "local-demo-user") -> dict:
    reservation = get_reservation(reservation_id)
    if not reservation or reservation["operation"] != "parse":
        raise ValueError("A valid Parse reservation is required.")
    if reservation["document_hash"] != __import__("hashlib").sha256(data).hexdigest():
        raise ValueError("Uploaded document does not match its reservation.")
    initialize_documents()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id,status,job_id FROM sarvam_documents WHERE reservation_id=?", (reservation_id,)).fetchone()
        if existing:
            return dict(existing)
        if reservation["status"] != "reserved":
            raise ValueError("Reservation is no longer available for submission.")
        import uuid
        from datetime import datetime, timezone
        doc_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO sarvam_documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (doc_id,reservation_id,user_id,reservation["session_id"],reservation["document_hash"],filename,mime_type,None,"submitting",None,None,now,now))
    try:
        with __import__("io").BytesIO(data) as stream:
            job = get_doc_client().doc_ai.parse(file=[(filename, stream, mime_type)], language=language,
                                                 output_format="md", request_options={"max_retries": 0})
    except Exception as exc:
        # A transport timeout can mean the paid job was accepted. Keep both records
        # uncertain; callers must reconcile, never resubmit this reservation.
        log_sarvam_failure("document_parse_submit", exc)
        _set_doc(doc_id, "uncertain", detail=type(exc).__name__)
        update_reservation(reservation_id, "uncertain", type(exc).__name__)
        return get_document(doc_id)
    _set_doc(doc_id, "submitted", job_id=job.job_id)
    update_reservation(reservation_id, "submitted", job.job_id)
    return get_document(doc_id)


def _set_doc(doc_id, status, *, job_id=None, content=None, detail=None):
    from datetime import datetime, timezone
    with get_connection() as db:
        db.execute("UPDATE sarvam_documents SET status=?,job_id=COALESCE(?,job_id),content=COALESCE(?,content),detail=?,updated_at=? WHERE id=?",
                   (status,job_id,content,detail,datetime.now(timezone.utc).isoformat(),doc_id))


def get_document(doc_id: str) -> dict | None:
    initialize_documents()
    with get_connection() as db:
        row = db.execute("SELECT id,reservation_id,session_id,filename,mime_type,job_id,status,content,detail,created_at,updated_at FROM sarvam_documents WHERE id=?", (doc_id,)).fetchone()
        return dict(row) if row else None


def poll_document(doc_id: str) -> dict:
    doc = get_document(doc_id)
    if not doc:
        raise KeyError("Document not found.")
    if doc["status"] in {"completed", "partially_completed", "failed", "rejected", "uncertain"}:
        return doc
    if not doc["job_id"]:
        return doc
    try:
        client = get_doc_client().doc_ai
        status = client.get_status(job_id=doc["job_id"])
        state = status.status
        if state in {"completed", "partially_completed"}:
            result = client.get_results(job_id=doc["job_id"], format="md")
            content = json.dumps(result.model_dump(mode="json") if hasattr(result, "model_dump") else result, ensure_ascii=False)
            _set_doc(doc_id, state, content=content)
            update_reservation(doc["reservation_id"], "completed", state)
        elif state in {"failed", "rejected"}:
            _set_doc(doc_id, state, detail=state)
            update_reservation(doc["reservation_id"], "failed", state)
        else:
            _set_doc(doc_id, state)
    except Exception as exc:
        log_sarvam_failure("document_parse_poll", exc)
        # The job ID is known, so preserve submitted state for a later poll.
        return get_document(doc_id)
    return get_document(doc_id)


def wait_for_document(doc_id: str, timeout_seconds: int = 180, interval_seconds: float = 2) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        doc = poll_document(doc_id)
        if doc["status"] in TERMINAL:
            return doc
        time.sleep(interval_seconds)
    return get_document(doc_id)
