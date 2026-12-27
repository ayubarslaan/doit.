from types import SimpleNamespace

import pytest

from app.database import store
from app.services import document_processing as processing
from app.services import document_usage as usage


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(usage.config, "SARVAM_DOC_MAX_FILE_MB", 20)
    monkeypatch.setattr(usage.config, "SARVAM_DOC_MAX_PAGES", 50)
    monkeypatch.setattr(usage.config, "SARVAM_DOC_MAX_SESSION_FILES", 5)
    monkeypatch.setattr(usage.config, "SARVAM_DOC_DAILY_PAGE_LIMIT", 100)
    monkeypatch.setattr(usage.config, "SARVAM_DOC_MAX_CONCURRENT_JOBS", 2)
    monkeypatch.setattr(usage.config, "SARVAM_DOC_MONTHLY_BUDGET", usage.Decimal("100"))
    monkeypatch.setattr(usage.config, "SARVAM_DOC_COSTS_PER_PAGE", {name: usage.Decimal("1") for name in usage.OPERATIONS})


def test_parse_submit_poll_and_result_reconciles_reservation(monkeypatch):
    raw = b"%PDF-1.7 mock"
    reservation = usage.reserve_document(session_id="s", data=raw, pages=1, operation="parse", confirmed=True)
    fake = SimpleNamespace(doc_ai=SimpleNamespace(
        parse=lambda **kwargs: SimpleNamespace(job_id="job-123"),
        get_status=lambda **kwargs: SimpleNamespace(status="completed"),
        get_results=lambda **kwargs: SimpleNamespace(model_dump=lambda **kw: {"pages": [{"text": "hello"}]})
    ))
    monkeypatch.setattr(processing, "get_doc_client", lambda: fake)
    doc = processing.submit_parse(reservation_id=reservation["reservation_id"], data=raw, filename="a.pdf", mime_type="application/pdf")
    assert doc["job_id"] == "job-123"
    result = processing.poll_document(doc["id"])
    assert result["status"] == "completed"
    assert "hello" in result["content"]
    assert usage.get_reservation(reservation["reservation_id"])["status"] == "completed"


def test_api_failure_is_uncertain_without_resubmission(monkeypatch):
    raw = b"pdf"
    reservation = usage.reserve_document(session_id="s", data=raw, pages=1, operation="parse", confirmed=True)
    fake = SimpleNamespace(doc_ai=SimpleNamespace(parse=lambda **kwargs: (_ for _ in ()).throw(TimeoutError())))
    monkeypatch.setattr(processing, "get_doc_client", lambda: fake)
    first = processing.submit_parse(reservation_id=reservation["reservation_id"], data=raw, filename="a.pdf", mime_type="application/pdf")
    second = processing.submit_parse(reservation_id=reservation["reservation_id"], data=raw, filename="a.pdf", mime_type="application/pdf")
    assert first["status"] == second["status"] == "uncertain"
    assert usage.get_reservation(reservation["reservation_id"])["status"] == "uncertain"
