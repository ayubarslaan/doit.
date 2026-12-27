import sqlite3

import pytest

from app.database import store

from app.execution.plan_store import (
    create_plan,
    get_plan,
    approve_plan,
    reject_plan,
    claim_plan,
    plan_hash,
    recover_interrupted_plans,
    list_plans,
)

@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "plans.sqlite3"
    monkeypatch.setattr(store, "DATABASE_PATH", path)
    monkeypatch.setattr(store, "STORAGE_DIR", tmp_path)
    store.initialize_database()
    yield path


def plan():
    return [{"tool_name": "list_tasks_tool", "arguments": {"limit": 4}},
            {"tool_name": "get_task_tool", "arguments": {"task_id": "task-a"}}]


def test_plan_persists_across_reinitialization(isolated_db):
    saved = create_plan(plan(), "user-a", plan_version=3)
    store.initialize_database()
    loaded = get_plan(saved["execution_id"], "user-a")
    assert loaded["plan_hash"] == saved["plan_hash"]
    assert loaded["plan_version"] == 3
    assert loaded["steps"] == plan()


def test_approval_is_bound_to_user_and_exact_content(isolated_db):
    saved = create_plan(plan(), "user-a")
    approved = approve_plan(saved["execution_id"], "user-a")
    assert approved["approved_hash"] == approved["plan_hash"]
    with pytest.raises(LookupError):
        claim_plan(saved["execution_id"], "user-b")
    assert approve_plan(saved["execution_id"], "user-a")["approved_at"] == approved["approved_at"]


@pytest.mark.parametrize("mutation", [
    lambda p: p[0].update(tool_name="create_task_tool"),
    lambda p: p[0]["arguments"].update(limit=5),
    lambda p: p.reverse(),
])
def test_plan_hash_covers_order_tool_and_arguments(isolated_db, mutation):
    saved = create_plan(plan(), "user-a")
    altered = [dict(step, arguments=dict(step["arguments"])) for step in saved["steps"]]
    mutation(altered)
    assert plan_hash(saved["execution_id"], saved["plan_version"], saved["task_id"], altered) != saved["plan_hash"]


def test_database_tampering_invalidates_approval(isolated_db):
    saved = create_plan(plan(), "user-a")
    approve_plan(saved["execution_id"], "user-a")
    with sqlite3.connect(isolated_db) as connection:
        connection.execute("UPDATE execution_plans SET steps_json=? WHERE execution_id=?",
                           ('[{"tool_name":"list_tasks_tool","arguments":{"limit":99}},{"tool_name":"get_task_tool","arguments":{"task_id":"task-a"}}]', saved["execution_id"]))
    with pytest.raises(ValueError, match="integrity"):
        claim_plan(saved["execution_id"], "user-a")


def test_expired_plan_is_persistently_expired_and_cannot_execute(isolated_db):
    saved = create_plan(plan(), "user-a")
    with sqlite3.connect(isolated_db) as connection:
        connection.execute("UPDATE execution_plans SET expires_at='2000-01-01T00:00:00+00:00' WHERE execution_id=?", (saved["execution_id"],))
    with pytest.raises(ValueError, match="expired"):
        approve_plan(saved["execution_id"], "user-a")
    assert get_plan(saved["execution_id"], "user-a")["status"] == "EXPIRED"


def test_rejected_or_executing_plan_cannot_be_claimed(isolated_db):
    rejected = create_plan(plan(), "user-a")
    reject_plan(rejected["execution_id"], "user-a")
    with pytest.raises(ValueError):
        claim_plan(rejected["execution_id"], "user-a")
    approved = create_plan(plan(), "user-a")
    approve_plan(approved["execution_id"], "user-a")
    claim_plan(approved["execution_id"], "user-a")
    with pytest.raises(ValueError):
        claim_plan(approved["execution_id"], "user-a")
    assert recover_interrupted_plans() == 1
    assert get_plan(approved["execution_id"], "user-a")["status"] == "OUTCOME_UNCERTAIN"

def test_list_plans_is_scoped_to_user(isolated_db):
    create_plan(plan(), "user-a")
    create_plan(plan(), "user-a")
    create_plan(plan(), "user-b")

    result = list_plans("user-a")

    assert result["total"] == 2
    assert len(result["items"]) == 2
    assert all(item["user_id"] == "user-a" for item in result["items"])


def test_list_plans_filters_by_status(isolated_db):
    pending = create_plan(plan(), "user-a")
    rejected = create_plan(plan(), "user-a")
    reject_plan(rejected["execution_id"], "user-a")

    result = list_plans("user-a", status="PENDING_APPROVAL")

    assert result["total"] == 1
    assert result["items"][0]["execution_id"] == pending["execution_id"]


def test_list_plans_supports_pagination(isolated_db):
    for _ in range(3):
        create_plan(plan(), "user-a")

    first_page = list_plans("user-a", limit=2, offset=0)
    second_page = list_plans("user-a", limit=2, offset=2)

    assert first_page["total"] == 3
    assert len(first_page["items"]) == 2
    assert len(second_page["items"]) == 1
    assert first_page["items"][0]["execution_id"] != second_page["items"][0]["execution_id"]
