"""Durable, provider-neutral workflow state linked to execution plans."""
import json
import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from app.database.store import get_connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_tables(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_runs (
        workflow_id TEXT PRIMARY KEY, execution_id TEXT UNIQUE NOT NULL,
        user_id TEXT NOT NULL, conversation_id TEXT, user_request TEXT NOT NULL,
        detected_intent TEXT, context_json TEXT NOT NULL, plan_json TEXT NOT NULL,
        selected_tools_json TEXT NOT NULL, approval_status TEXT NOT NULL,
        execution_status TEXT NOT NULL, results_json TEXT NOT NULL,
        evaluation_json TEXT, recovery_json TEXT NOT NULL,
        verification_status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_events (
        id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, node TEXT NOT NULL,
        status TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(workflow_id) REFERENCES workflow_runs(workflow_id)
    )""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(workflow_runs)").fetchall()}
    if "plan_version" not in columns:
        db.execute("ALTER TABLE workflow_runs ADD COLUMN plan_version INTEGER NOT NULL DEFAULT 1")
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_checkpoints (
        checkpoint_id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, execution_id TEXT NOT NULL,
        user_id TEXT NOT NULL, plan_version INTEGER NOT NULL, step_index INTEGER NOT NULL,
        node_id TEXT NOT NULL, tool_name TEXT NOT NULL, input_hash TEXT NOT NULL,
        status TEXT NOT NULL, result_json TEXT, result_hash TEXT,
        verification_status TEXT NOT NULL, evidence_json TEXT NOT NULL,
        retry_json TEXT NOT NULL, started_at TEXT NOT NULL, completed_at TEXT,
        updated_at TEXT NOT NULL, UNIQUE(execution_id, step_index),
        FOREIGN KEY(workflow_id) REFERENCES workflow_runs(workflow_id)
    )""")


def _decode(row) -> dict | None:
    if row is None:
        return None
    result = dict(row)
    for field, key in (("context_json", "context"), ("plan_json", "plan"),
                       ("selected_tools_json", "selected_tools"), ("results_json", "results"),
                       ("evaluation_json", "evaluation"), ("recovery_json", "recovery_attempts")):
        raw = result.pop(field)
        result[key] = json.loads(raw) if raw else None
    return result


def create_workflow(*, execution_id: str, user_id: str, steps: list[dict],
                    conversation_id: str | None = None, user_request: str = "",
                    detected_intent: str | None = None, context: dict | None = None,
                    plan_version: int = 1) -> dict:
    now, workflow_id = _now(), str(uuid4())
    tools = [step["tool_name"] for step in steps]
    with get_connection() as db:
        _ensure_tables(db)
        columns = [row["name"] for row in db.execute("PRAGMA table_info(workflow_runs)").fetchall()]
        if "plan_version" in columns:
            db.execute("INSERT INTO workflow_runs (workflow_id,execution_id,user_id,conversation_id,user_request,detected_intent,context_json,plan_json,selected_tools_json,approval_status,execution_status,results_json,evaluation_json,recovery_json,verification_status,created_at,updated_at,plan_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (workflow_id, execution_id, user_id, conversation_id, user_request, detected_intent,
                        json.dumps(context or {}, ensure_ascii=False), json.dumps(steps, ensure_ascii=False),
                        json.dumps(tools), "pending", "waiting_for_approval", "[]", None, "[]", "not_verified", now, now, plan_version))
        else:
            db.execute("INSERT INTO workflow_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (workflow_id, execution_id, user_id, conversation_id, user_request,
                        detected_intent, json.dumps(context or {}, ensure_ascii=False),
                        json.dumps(steps, ensure_ascii=False), json.dumps(tools), "pending",
                        "waiting_for_approval", "[]", None, "[]", "not_verified", now, now))
        db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)",
                   (str(uuid4()), workflow_id, "plan", "waiting_for_approval", "{}", now))
        return _decode(db.execute("SELECT * FROM workflow_runs WHERE workflow_id=?", (workflow_id,)).fetchone())


def payload_hash(payload: dict) -> str:
    packed = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def begin_checkpoint(*, execution_id: str, user_id: str, plan_version: int,
                     step_index: int, tool_name: str, arguments: dict) -> dict:
    now, checkpoint_id = _now(), str(uuid4())
    with get_connection() as db:
        _ensure_tables(db)
        db.execute("BEGIN IMMEDIATE")
        run = db.execute("SELECT workflow_id,plan_version FROM workflow_runs WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if not run:
            raise LookupError("Workflow not found")
        if run["plan_version"] != plan_version:
            raise ValueError("Workflow plan version mismatch")
        old = db.execute("SELECT * FROM workflow_checkpoints WHERE execution_id=? AND step_index=?", (execution_id, step_index)).fetchone()
        arg_hash = payload_hash(arguments)
        if old:
            existing = dict(old)
            if existing["user_id"] != user_id or existing["plan_version"] != plan_version or existing["tool_name"] != tool_name or existing["input_hash"] != arg_hash:
                raise ValueError("Checkpoint does not match the approved plan")
            if existing["status"] == "completed":
                return _decode_checkpoint(old)
            db.execute("UPDATE workflow_checkpoints SET status='running',updated_at=? WHERE checkpoint_id=?", (now, existing["checkpoint_id"]))
            checkpoint_id = existing["checkpoint_id"]
        else:
            db.execute("INSERT INTO workflow_checkpoints VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (checkpoint_id, run["workflow_id"], execution_id, user_id, plan_version, step_index,
                        f"tool:{tool_name}", tool_name, arg_hash, "running", None, None,
                        "not_verified", "{}", "{}", now, None, now))
        db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)",
                   (str(uuid4()), run["workflow_id"], f"tool:{tool_name}", "started",
                    json.dumps({"checkpoint_id": checkpoint_id, "step_index": step_index, "input_sha256": arg_hash}), now))
        return _decode_checkpoint(db.execute("SELECT * FROM workflow_checkpoints WHERE checkpoint_id=?", (checkpoint_id,)).fetchone())


def finish_checkpoint(*, checkpoint_id: str, user_id: str, result: dict,
                      status: str, verification_status: str = "not_verified",
                      evidence: dict | None = None, retry: dict | None = None) -> dict:
    if status not in {"completed", "failed", "outcome_uncertain"}:
        raise ValueError("Invalid checkpoint terminal status")
    now = _now()
    result_json = json.dumps(result, sort_keys=True, ensure_ascii=False)
    result_hash = hashlib.sha256(result_json.encode("utf-8")).hexdigest()
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM workflow_checkpoints WHERE checkpoint_id=? AND user_id=?", (checkpoint_id, user_id)).fetchone()
        if not row:
            raise LookupError("Checkpoint not found")
        db.execute("UPDATE workflow_checkpoints SET status=?,result_json=?,result_hash=?,verification_status=?,evidence_json=?,retry_json=?,completed_at=?,updated_at=? WHERE checkpoint_id=? AND user_id=?",
                   (status, result_json, result_hash, verification_status, json.dumps(evidence or {}, ensure_ascii=False),
                    json.dumps(retry or {}, ensure_ascii=False), now, now, checkpoint_id, user_id))
        db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)",
                   (str(uuid4()), row["workflow_id"], row["node_id"], status,
                    json.dumps({"checkpoint_id": checkpoint_id, "result_sha256": result_hash,
                                "verification_status": verification_status}, ensure_ascii=False), now))
        return _decode_checkpoint(db.execute("SELECT * FROM workflow_checkpoints WHERE checkpoint_id=?", (checkpoint_id,)).fetchone())


def _decode_checkpoint(row) -> dict:
    item = dict(row)
    item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
    item["evidence"] = json.loads(item.pop("evidence_json"))
    item["retry"] = json.loads(item.pop("retry_json"))
    return item


def list_checkpoints(execution_id: str, user_id: str) -> list[dict]:
    with get_connection() as db:
        _ensure_tables(db)
        return [_decode_checkpoint(row) for row in db.execute("SELECT * FROM workflow_checkpoints WHERE execution_id=? AND user_id=? ORDER BY step_index", (execution_id, user_id)).fetchall()]


def recover_interrupted_workflows() -> int:
    """Mark running workflow snapshots uncertain after a process restart."""
    from app.tools.registry import TOOL_PERMISSIONS
    now = _now()
    with get_connection() as db:
        _ensure_tables(db)
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT workflow_id,execution_id FROM workflow_runs WHERE execution_status='running'").fetchall()
        for row in rows:
            run = db.execute("SELECT selected_tools_json FROM workflow_runs WHERE workflow_id=?", (row["workflow_id"],)).fetchone()
            tools = json.loads(run["selected_tools_json"] or "[]")
            readonly = bool(tools) and all(TOOL_PERMISSIONS.get(tool) == "read_only" for tool in tools)
            checkpoint_status = "interrupted_read_only" if readonly else "outcome_uncertain"
            db.execute("UPDATE workflow_checkpoints SET status=?,updated_at=? WHERE workflow_id=? AND status='running'",
                       (checkpoint_status, now, row["workflow_id"]))
            db.execute("UPDATE workflow_runs SET execution_status='outcome_uncertain',verification_status='uncertain',updated_at=? WHERE workflow_id=?", (now, row["workflow_id"]))
            db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)",
                       (str(uuid4()), row["workflow_id"], "recovery", "outcome_uncertain",
                        json.dumps({"reason": "Process restarted; only checkpointed read-only steps may resume.",
                                    "interrupted_step_policy": checkpoint_status}), now))
        return len(rows)


def get_workflow(execution_id: str, user_id: str) -> dict | None:
    with get_connection() as db:
        _ensure_tables(db)
        return _decode(db.execute("SELECT * FROM workflow_runs WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone())


def transition_workflow(execution_id: str, user_id: str, *, node: str, status: str,
                        approval_status: str | None = None, execution_status: str | None = None,
                        results: list | None = None, evaluation: dict | None = None,
                        recovery_attempts: list | None = None, verification_status: str | None = None,
                        detail: dict | None = None) -> dict | None:
    now = _now()
    with get_connection() as db:
        _ensure_tables(db)
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT * FROM workflow_runs WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if current is None:
            return None
        current = dict(current)
        values = {
            "approval_status": approval_status or current["approval_status"],
            "execution_status": execution_status or current["execution_status"],
            "results_json": json.dumps(results) if results is not None else current["results_json"],
            "evaluation_json": json.dumps(evaluation) if evaluation is not None else current["evaluation_json"],
            "recovery_json": json.dumps(recovery_attempts) if recovery_attempts is not None else current["recovery_json"],
            "verification_status": verification_status or current["verification_status"],
        }
        db.execute("UPDATE workflow_runs SET approval_status=?,execution_status=?,results_json=?,evaluation_json=?,recovery_json=?,verification_status=?,updated_at=? WHERE execution_id=? AND user_id=?",
                   (*values.values(), now, execution_id, user_id))
        db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)",
                   (str(uuid4()), current["workflow_id"], node, status, json.dumps(detail or {}, ensure_ascii=False), now))
        return _decode(db.execute("SELECT * FROM workflow_runs WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone())


def list_workflow_events(execution_id: str, user_id: str) -> list[dict]:
    with get_connection() as db:
        _ensure_tables(db)
        row = db.execute("SELECT workflow_id FROM workflow_runs WHERE execution_id=? AND user_id=?", (execution_id, user_id)).fetchone()
        if not row:
            return []
        return [dict(item) for item in db.execute("SELECT node,status,detail_json,created_at FROM workflow_events WHERE workflow_id=? ORDER BY rowid", (row["workflow_id"],)).fetchall()]
