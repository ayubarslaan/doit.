"""Persistent execution plan lifecycle and integrity checks."""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.database.store import get_connection
from app.execution.models import ExecutionPlan


def _now():
    return datetime.now(timezone.utc).isoformat()


def plan_hash(execution_id: str, plan_version: int, task_id: str | None, steps: list[dict]) -> str:
    payload = {"execution_id": execution_id, "plan_version": plan_version,
               "task_id": task_id, "steps": steps}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decode(row):
    if row is None:
        return None
    result = dict(row)
    result["steps"] = json.loads(result.pop("steps_json"))
    result["result"] = json.loads(result.pop("result_json")) if result.get("result_json") else None
    return result


def create_plan(steps: list[dict], user_id: str, task_id: str | None = None,
                plan_version: int = 1, ttl_minutes: int = 30) -> dict:
    execution_id = str(uuid4())
    now = datetime.now(timezone.utc)
    packed = json.dumps(steps, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = plan_hash(execution_id, plan_version, task_id, steps)
    with get_connection() as connection:
        connection.execute("INSERT INTO execution_plans (execution_id,user_id,task_id,plan_version,plan_hash,steps_json,status,created_at,updated_at,expires_at) VALUES (?,?,?,?,?,?,'PENDING_APPROVAL',?,?,?)",
                           (execution_id, user_id, task_id, plan_version, digest, packed, now.isoformat(), now.isoformat(), (now + timedelta(minutes=ttl_minutes)).isoformat()))
        return _decode(connection.execute("SELECT * FROM execution_plans WHERE execution_id=?", (execution_id,)).fetchone())


def get_plan(execution_id: str, user_id: str | None = None) -> dict | None:
    with get_connection() as connection:
        if user_id is None:
            row = connection.execute("SELECT * FROM execution_plans WHERE execution_id=?", (execution_id,)).fetchone()
        else:
            row = connection.execute("SELECT * FROM execution_plans WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
    return _decode(row)


def list_plans(
    user_id: str,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List a user's execution plans, optionally filtered and paginated."""
    where = "user_id=?"
    parameters: list[str | int] = [user_id]
    if status is not None:
        where += " AND status=?"
        parameters.append(status)

    with get_connection() as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM execution_plans WHERE {where}",
            parameters,
        ).fetchone()[0]
        rows = connection.execute(
            f"SELECT * FROM execution_plans WHERE {where} "
            "ORDER BY created_at DESC, execution_id DESC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()

    return {"total": total, "items": [_decode(row) for row in rows]}


def approve_plan(execution_id: str, user_id: str) -> dict:
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM execution_plans WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if row is None:
            raise LookupError("Execution plan not found")
        p = _decode(row)
        if p["status"] == "APPROVED" and p["approved_hash"] == p["plan_hash"] and p["approved_version"] == p["plan_version"]:
            return p
        if p["status"] != "PENDING_APPROVAL":
            raise ValueError("Plan is not pending approval")
        if p["expires_at"] <= _now():
            connection.execute("UPDATE execution_plans SET status='EXPIRED', updated_at=? WHERE execution_id=?", (_now(), execution_id))
            connection.commit()
            raise ValueError("Plan has expired")
        expected = plan_hash(p["execution_id"], p["plan_version"], p["task_id"], p["steps"])
        if expected != p["plan_hash"]:
            raise ValueError("Plan integrity check failed")
        now = _now()
        connection.execute("UPDATE execution_plans SET status='APPROVED', approved_at=?, approved_version=plan_version, approved_hash=plan_hash, updated_at=? WHERE execution_id=? AND status='PENDING_APPROVAL'", (now, now, execution_id))
        return _decode(connection.execute("SELECT * FROM execution_plans WHERE execution_id=?", (execution_id,)).fetchone())


def reject_plan(execution_id: str, user_id: str) -> dict:
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        cur = connection.execute("UPDATE execution_plans SET status='REJECTED', updated_at=? WHERE execution_id=? AND user_id=? AND status='PENDING_APPROVAL'", (_now(), execution_id, user_id))
        if cur.rowcount != 1:
            raise ValueError("Plan is not pending approval")
        return _decode(connection.execute("SELECT * FROM execution_plans WHERE execution_id=?", (execution_id,)).fetchone())


def claim_plan(execution_id: str, user_id: str) -> tuple[dict, ExecutionPlan]:
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM execution_plans WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if row is None:
            raise LookupError("Execution plan not found")
        p = _decode(row)
        if p["status"] != "APPROVED":
            raise ValueError("Plan is not approved or has already been executed")
        if p["expires_at"] <= _now():
            connection.execute("UPDATE execution_plans SET status='EXPIRED',updated_at=? WHERE execution_id=?", (_now(), execution_id))
            connection.commit()
            raise ValueError("Plan has expired")
        actual = plan_hash(p["execution_id"], p["plan_version"], p["task_id"], p["steps"])
        if actual != p["plan_hash"] or p["approved_hash"] != actual or p["approved_version"] != p["plan_version"]:
            raise ValueError("Plan integrity or approval binding failed")
        now = _now()
        cur = connection.execute("UPDATE execution_plans SET status='EXECUTING',started_at=?,updated_at=? WHERE execution_id=? AND status='APPROVED'", (now, now, execution_id))
        if cur.rowcount != 1:
            raise ValueError("Plan is already executing")
        return p, ExecutionPlan(execution_id=p["execution_id"], steps=p["steps"])


def finish_plan(execution_id: str, status: str, result: dict) -> None:
    if status not in {"COMPLETED", "FAILED", "OUTCOME_UNCERTAIN"}:
        raise ValueError("Invalid terminal status")
    now = _now()
    with get_connection() as connection:
        connection.execute("UPDATE execution_plans SET status=?,result_json=?,completed_at=?,updated_at=? WHERE execution_id=? AND status='EXECUTING'", (status, json.dumps(result, sort_keys=True, separators=(",", ":")), now, now, execution_id))


def recover_interrupted_plans() -> int:
    """Mark in-flight plans uncertain once during application startup."""
    now = _now()
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE execution_plans SET status='OUTCOME_UNCERTAIN', result_json=?, completed_at=?, updated_at=? WHERE status='EXECUTING'",
            (json.dumps({"reason": "Backend restarted during execution"}), now, now),
        )
        return cursor.rowcount


def claim_read_only_resume(execution_id: str, user_id: str) -> tuple[dict, ExecutionPlan]:
    """Atomically claim an interrupted, still-approved read-only plan."""
    from app.tools.registry import TOOL_PERMISSIONS
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM execution_plans WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if row is None:
            raise LookupError("Execution plan not found")
        p = _decode(row)
        if p["status"] != "OUTCOME_UNCERTAIN":
            raise ValueError("Only interrupted plans can be resumed")
        if p.get("approved_hash") != p["plan_hash"] or p.get("approved_version") != p["plan_version"]:
            raise ValueError("Original approval binding is unavailable or invalid")
        if any(TOOL_PERMISSIONS.get(step["tool_name"]) != "read_only" for step in p["steps"]):
            raise ValueError("Plans containing mutations cannot be resumed")
        now = _now()
        cursor = connection.execute("UPDATE execution_plans SET status='EXECUTING',started_at=?,updated_at=? WHERE execution_id=? AND user_id=? AND status='OUTCOME_UNCERTAIN'", (now, now, execution_id, user_id))
        if cursor.rowcount != 1:
            raise ValueError("Plan is already being resumed")
        return p, ExecutionPlan(execution_id=p["execution_id"], steps=p["steps"])

