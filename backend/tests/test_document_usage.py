from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database import store
from app.services import document_usage as usage


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(store, "DATABASE_PATH", tmp_path / "test.db")


def configure(monkeypatch, **values):
    defaults = {
        "SARVAM_DOC_MAX_FILE_MB": 20, "SARVAM_DOC_MAX_PAGES": 50,
        "SARVAM_DOC_MAX_SESSION_FILES": 5, "SARVAM_DOC_DAILY_PAGE_LIMIT": 100,
        "SARVAM_DOC_MAX_CONCURRENT_JOBS": 2, "SARVAM_DOC_MAX_RETRIES": 1,
        "SARVAM_DOC_MONTHLY_BUDGET": usage.Decimal("100"),
        "SARVAM_DOC_COSTS_PER_PAGE": {name: usage.Decimal("1") for name in usage.OPERATIONS},
    }
    defaults.update(values)
    for key, value in defaults.items():
        monkeypatch.setattr(usage.config, key, value)


def reserve(name, pages=1, operation="parse"):
    return usage.reserve_document(session_id="s", data=name.encode(), pages=pages,
                                  operation=operation, confirmed=True)


def test_limits_allow_exact_page_boundary_and_reject_over(monkeypatch):
    configure(monkeypatch)
    assert reserve("boundary", 50)["pages"] == 50
    with pytest.raises(usage.UsageLimitError, match="page count"):
        reserve("too-many", 51)


def test_confirmation_and_duplicate_hash_are_enforced(monkeypatch):
    configure(monkeypatch)
    with pytest.raises(usage.UsageLimitError, match="confirmation"):
        usage.reserve_document(session_id="s", data=b"x", pages=1, operation="parse", confirmed=False)
    reserve("same")
    with pytest.raises(usage.UsageLimitError, match="already reserved"):
        reserve("same")


def test_concurrent_reservations_do_not_exceed_job_or_page_limit(monkeypatch):
    configure(monkeypatch, SARVAM_DOC_MAX_CONCURRENT_JOBS=2, SARVAM_DOC_DAILY_PAGE_LIMIT=2)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda n: _attempt(str(n)), range(8)))
    assert sum(outcomes) == 2


def _attempt(value):
    try:
        reserve(value)
        return True
    except usage.UsageLimitError:
        return False


def test_budget_exhaustion_and_operation_ledger(monkeypatch):
    configure(monkeypatch, SARVAM_DOC_MONTHLY_BUDGET=usage.Decimal("1"))
    assert reserve("parse", operation="parse")["estimated_cost"] == "1"
    with pytest.raises(usage.UsageLimitError, match="budget"):
        reserve("extract", operation="extract")


def test_retry_is_bounded(monkeypatch):
    configure(monkeypatch)
    item = reserve("retry")
    usage.update_reservation(item["reservation_id"], "failed")
    assert usage.retry_allowed(item["reservation_id"])
    usage.update_reservation(item["reservation_id"], "failed")
    assert not usage.retry_allowed(item["reservation_id"])
