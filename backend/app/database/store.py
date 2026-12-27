import sqlite3
import json
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from app.services.sessions import current_session_id, session_registry


BASE_DIR = Path(__file__).resolve().parents[2]
STORAGE_DIR = BASE_DIR / ".storage"
DATABASE_PATH = STORAGE_DIR / "doit.db"
_DEFAULT_DATABASE_PATH = DATABASE_PATH


class _ClosingConnection(sqlite3.Connection):
    """SQLite context manager that also closes the handle on block exit."""
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def get_connection():
    session_id = current_session_id.get()
    # Keep tests and offline maintenance that deliberately point DATABASE_PATH
    # at a temporary file working. Public HTTP sessions always use memory DBs.
    if session_id and DATABASE_PATH == _DEFAULT_DATABASE_PATH:
        uri = session_registry.database_uri(session_id)
        if not uri:
            raise RuntimeError("The DoIt session has expired.")
        connection = sqlite3.connect(uri, uri=True, timeout=10.0, factory=_ClosingConnection)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
        return connection
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10.0, factory=_ClosingConnection)
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row
    return connection



def initialize_database():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                plan TEXT,
                result TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                due_at TEXT,
                priority TEXT NOT NULL DEFAULT 'medium'
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS execution_plans (
                execution_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                task_id TEXT,
                plan_version INTEGER NOT NULL,
                plan_hash TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('PENDING_APPROVAL','APPROVED','EXECUTING','COMPLETED','FAILED','REJECTED','EXPIRED','OUTCOME_UNCERTAIN')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                approved_at TEXT,
                approved_version INTEGER,
                approved_hash TEXT,
                started_at TEXT,
                completed_at TEXT,
                result_json TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS idx_execution_plans_user ON execution_plans(user_id, created_at)")

        task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)").fetchall()}
        if "verified_completed_at" not in task_columns:
            connection.execute("ALTER TABLE tasks ADD COLUMN verified_completed_at TEXT")

        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(tasks)").fetchall()
        }

        if "due_at" not in columns:
            connection.execute("ALTER TABLE tasks ADD COLUMN due_at TEXT")

        if "priority" not in columns:
            connection.execute(
                "ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'medium'"
            )

        connection.execute(
            "UPDATE tasks SET status = 'pending' WHERE status = 'received'"
        )
        
        connection.execute("""
            CREATE TABLE IF NOT EXISTS proactive_recommendations (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'medium',
                status TEXT NOT NULL DEFAULT 'pending',
                detected_at TEXT NOT NULL,
                available_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                decided_at TEXT
            )
        """)

        # Backward-compatible migration for evaluator metadata.
        recommendation_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(proactive_recommendations)"
            ).fetchall()
        }

        metadata_columns = {
            "urgency": "TEXT NOT NULL DEFAULT 'medium'",
            "intervention_type": "TEXT",
            "suggested_action": "TEXT",
        }

        for column_name, column_type in metadata_columns.items():
            if column_name not in recommendation_columns:
                connection.execute(
                    f"ALTER TABLE proactive_recommendations "
                    f"ADD COLUMN {column_name} {column_type}"
                )

        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                idx_active_proactive_recommendation
            ON proactive_recommendations(task_id, event_type)
            WHERE status IN ('pending', 'approved', 'deferred')
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                scheduled_at TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                repeat_rule TEXT,
                status TEXT NOT NULL DEFAULT 'scheduled',
                created_at TEXT NOT NULL,
                triggered_at TEXT
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS contextual_suggestions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_id TEXT,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('proposed','approved','dismissed')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS contextual_events (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                suggestion_id TEXT,
                event_type TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS outcome_memories (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                entity_key TEXT NOT NULL,
                entity TEXT NOT NULL,
                memory_type TEXT NOT NULL,
                status TEXT NOT NULL,
                source TEXT NOT NULL CHECK (source IN ('user_confirmation','system_verified','conversation_decision')),
                source_id TEXT,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, entity_key, memory_type)
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS idx_outcome_memories_user_updated ON outcome_memories(user_id, updated_at DESC)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS contextual_action_proposals (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                suggestion_id TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL,
                source_id TEXT,
                domain TEXT NOT NULL,
                capability_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('proposed','needs_clarification','unsupported','discussion','authorized','rejected')),
                proposal_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS social_conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                state_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS social_drafts (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                topic TEXT NOT NULL,
                content TEXT NOT NULL,
                source_context_json TEXT,
                evaluation_json TEXT,
                status TEXT NOT NULL DEFAULT 'draft',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id)
                    REFERENCES social_conversations(id)
            )
        """)

                # General conversation history
        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id)
                    ON DELETE CASCADE,
                CHECK (role IN ('user', 'assistant', 'system'))
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS quests (
                id TEXT PRIMARY KEY,
                proposal_id TEXT NOT NULL UNIQUE,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL,
                objective TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                priority TEXT NOT NULL,
                due_at TEXT,
                suggested_xp INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                conversation_id TEXT,
                user_id TEXT NOT NULL DEFAULT 'local-demo-user',
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            )
        """)
        quest_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(quests)").fetchall()
        }
        if "conversation_id" not in quest_columns:
            connection.execute("ALTER TABLE quests ADD COLUMN conversation_id TEXT")
        if "user_id" not in quest_columns:
            connection.execute(
                "ALTER TABLE quests ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local-demo-user'"
            )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS worlds (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                quest_id TEXT NOT NULL UNIQUE,
                world_name TEXT NOT NULL,
                current_stage TEXT NOT NULL DEFAULT 'nirdhar',
                journey_status TEXT NOT NULL DEFAULT 'active',
                current_node_id TEXT,
                generation_status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (generation_status IN ('pending','generating','completed','failed')),
                generation_attempts INTEGER NOT NULL DEFAULT 0,
                generation_error TEXT,
                generation_started_at TEXT,
                blueprint_version INTEGER,
                blueprint_json TEXT,
                token_usage_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (quest_id) REFERENCES quests(id)
            )
        """)
        world_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(worlds)").fetchall()
        }
        if "journey_status" not in world_columns:
            connection.execute(
                "ALTER TABLE worlds ADD COLUMN journey_status TEXT NOT NULL DEFAULT 'active'"
            )
        connection.execute("""
            CREATE TABLE IF NOT EXISTS world_nodes (
                id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                quest_id TEXT NOT NULL,
                parent_node_id TEXT,
                step_index INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                node_type TEXT NOT NULL,
                stage TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'locked'
                    CHECK (state IN ('locked','active','completed')),
                position_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(world_id, step_index),
                FOREIGN KEY (world_id) REFERENCES worlds(id),
                FOREIGN KEY (quest_id) REFERENCES quests(id)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS world_generation_attempts (
                id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('generating','completed','failed')),
                started_at TEXT NOT NULL,
                finished_at TEXT,
                error TEXT,
                token_usage_json TEXT,
                UNIQUE(world_id, attempt_number),
                FOREIGN KEY (world_id) REFERENCES worlds(id)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS world_structures (
                id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                node_id TEXT NOT NULL UNIQUE,
                structure_type TEXT NOT NULL,
                structure_state TEXT NOT NULL DEFAULT 'locked'
                    CHECK (structure_state IN ('locked','active','complete')),
                progress REAL NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 1),
                visual_metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (world_id) REFERENCES worlds(id),
                FOREIGN KEY (node_id) REFERENCES world_nodes(id)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS world_events (
                id TEXT PRIMARY KEY,
                event_key TEXT NOT NULL UNIQUE,
                world_id TEXT NOT NULL,
                quest_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                source_id TEXT,
                metadata_json TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                FOREIGN KEY (world_id) REFERENCES worlds(id),
                FOREIGN KEY (quest_id) REFERENCES quests(id)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS achievements (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                quest_id TEXT NOT NULL UNIQUE,
                landmark_name TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                FOREIGN KEY (world_id) REFERENCES worlds(id),
                FOREIGN KEY (quest_id) REFERENCES quests(id)
            )
        """)
def create_conversation(user_id: str):
    conversation_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO conversations (
                id, user_id, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, user_id, "active", now, now),
        )

    return get_conversation(conversation_id, user_id)


def get_conversation(conversation_id: str, user_id: str):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM conversations
            WHERE id = ? AND user_id = ?
            """,
            (conversation_id, user_id),
        ).fetchone()

    return dict(row) if row else None


def add_conversation_message(
    conversation_id: str,
    user_id: str,
    role: str,
    content: str,
    metadata: dict | None = None,
):
    allowed_roles = {"user", "assistant", "system"}

    if role not in allowed_roles:
        raise ValueError("Invalid conversation message role.")

    if not content or not content.strip():
        raise ValueError("Message content cannot be empty.")

    message_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        conversation = connection.execute(
            """
            SELECT id FROM conversations
            WHERE id = ? AND user_id = ?
            """,
            (conversation_id, user_id),
        ).fetchone()

        if conversation is None:
            return None

        connection.execute(
            """
            INSERT INTO conversation_messages (
                id, conversation_id, role, content,
                metadata_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                conversation_id,
                role,
                content.strip(),
                json.dumps(metadata or {}),
                now,
            ),
        )

        connection.execute(
            """
            UPDATE conversations
            SET updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (now, conversation_id, user_id),
        )

    return {
        "id": message_id,
        "conversation_id": conversation_id,
        "role": role,
        "content": content.strip(),
        "metadata": metadata or {},
        "created_at": now,
    }


def list_conversation_messages(
    conversation_id: str,
    user_id: str,
    limit: int = 50,
):
    if not 1 <= limit <= 200:
        raise ValueError("Limit must be between 1 and 200.")

    with get_connection() as connection:
        conversation = connection.execute(
            """
            SELECT id FROM conversations
            WHERE id = ? AND user_id = ?
            """,
            (conversation_id, user_id),
        ).fetchone()

        if conversation is None:
            return None

        rows = connection.execute(
            """
            SELECT * FROM conversation_messages
            WHERE conversation_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()

    messages = []

    for row in reversed(rows):
        message = dict(row)
        message["metadata"] = json.loads(
            message.pop("metadata_json")
        )
        messages.append(message)

    return messages
        
def create_task(
    description: str,
    due_at: str | None = None,
    priority: str = "medium",
):
    allowed_priorities = {"low", "medium", "high", "urgent"}

    if priority not in allowed_priorities:
        raise ValueError("Priority must be low, medium, high, or urgent.")

    if due_at is not None:
        parsed_due_at = datetime.fromisoformat(due_at.replace("Z", "+00:00"))

        if parsed_due_at.tzinfo is None:
            raise ValueError("due_at must include timezone information.")

        due_at = parsed_due_at.astimezone(timezone.utc).isoformat()

    task_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                id, description, status, created_at, updated_at, due_at, priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, description, "pending", now, now, due_at, priority),
        )

    return get_task(task_id)


def approve_quest(
    conversation_id: str,
    proposal_id: str,
    title: str,
    objective: str,
    steps: list[str],
    priority: str,
    due_at: str | None,
    suggested_xp: int,
    user_id: str = "local-demo-user",
):
    """Atomically create the task and quest after a user approval."""
    allowed_priorities = {"low", "medium", "high", "urgent"}
    if priority not in allowed_priorities:
        raise ValueError("Priority must be low, medium, high, or urgent.")
    if due_at is not None:
        parsed_due_at = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
        if parsed_due_at.tzinfo is None:
            raise ValueError("due_at must include timezone information.")
        due_at = parsed_due_at.astimezone(timezone.utc).isoformat()

    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        existing = connection.execute(
            "SELECT * FROM quests WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if existing is not None:
            saved = dict(existing)
            saved["steps"] = json.loads(saved.pop("steps_json"))
            return {
                "id": saved["id"], "task_id": saved["task_id"],
                "title": saved["title"], "objective": saved["objective"],
                "steps": saved["steps"], "priority": saved["priority"],
                "due_at": saved["due_at"], "suggested_xp": saved["suggested_xp"],
                "created_at": saved["created_at"], "user_id": saved["user_id"],
                "conversation_id": saved["conversation_id"], "already_approved": True,
            }
        task_id = str(uuid4())
        quest_id = str(uuid4())
        connection.execute(
            """INSERT INTO tasks
               (id, description, status, created_at, updated_at, due_at, priority)
               VALUES (?, ?, 'pending', ?, ?, ?, ?)""",
            (task_id, objective, now, now, due_at, priority),
        )
        connection.execute(
            """INSERT INTO quests
               (id, proposal_id, task_id, title, objective, steps_json,
                priority, due_at, suggested_xp, created_at, conversation_id, user_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (quest_id, proposal_id, task_id, title, objective,
             json.dumps(steps), priority, due_at, suggested_xp, now,
             conversation_id, user_id),
        )
        rows = connection.execute(
            "SELECT id, metadata_json FROM conversation_messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()
        for row in rows:
            metadata = json.loads(row["metadata_json"] or "{}")
            proposal = metadata.get("quest_proposal") or {}
            if proposal.get("id") == proposal_id:
                metadata["quest_proposal"] = {
                    **proposal,
                    "title": title,
                    "objective": objective,
                    "steps": steps,
                    "priority": priority,
                    "due_at": due_at,
                    "suggested_xp": suggested_xp,
                    "status": "approved",
                    "quest_id": quest_id,
                }
                connection.execute(
                    "UPDATE conversation_messages SET metadata_json = ? WHERE id = ?",
                    (json.dumps(metadata), row["id"]),
                )
    return {"id": quest_id, "task_id": task_id, "title": title,
            "objective": objective, "steps": steps, "priority": priority,
            "due_at": due_at, "suggested_xp": suggested_xp, "created_at": now}


def dismiss_quest_proposal(conversation_id: str, proposal_id: str) -> bool:
    """Persist dismissal in the proposal's conversation metadata only."""
    changed = False
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, metadata_json FROM conversation_messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()
        for row in rows:
            metadata = json.loads(row["metadata_json"] or "{}")
            proposal = metadata.get("quest_proposal") or {}
            if proposal.get("id") == proposal_id and proposal.get("status") == "proposed":
                metadata["quest_proposal"] = {**proposal, "status": "dismissed"}
                connection.execute(
                    "UPDATE conversation_messages SET metadata_json = ? WHERE id = ?",
                    (json.dumps(metadata), row["id"]),
                )
                changed = True
    return changed


def update_task_status(task_id: str, status: str):
    allowed_statuses = {"pending", "in_progress", "completed", "cancelled"}

    if status not in allowed_statuses:
        raise ValueError(
            "Status must be pending, in_progress, completed, or cancelled."
        )

    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE tasks
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, now, task_id),
        )

        if cursor.rowcount == 0:
            return None

    return get_task(task_id)


def get_task(task_id: str):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()

    if row is None:
        return None

    task = dict(row)

    if task["plan"]:
        task["plan"] = json.loads(task["plan"])

    if task["result"]:
        task["result"] = json.loads(task["result"])

    return task


def list_tasks(limit: int = 50):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM tasks
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    tasks = []

    for row in rows:
        task = dict(row)

        if task["plan"]:
            task["plan"] = json.loads(task["plan"])

        if task["result"]:
            task["result"] = json.loads(task["result"])

        tasks.append(task)

    return tasks


def list_approved_journey_tasks(user_id: str, limit: int = 100):
    """Return tasks tied to this user's approved journeys only."""
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT t.*, q.id AS quest_id, q.title AS quest_title,
                      q.objective, q.steps_json
               FROM tasks t JOIN quests q ON q.task_id = t.id
               WHERE q.user_id = ? AND (t.status IN ('pending','in_progress')
                     OR (t.status = 'completed' AND t.verified_completed_at IS NOT NULL))
               ORDER BY CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                         WHEN 'medium' THEN 2 ELSE 3 END,
                        CASE WHEN t.due_at IS NULL THEN 1 ELSE 0 END, t.due_at,
                        CASE t.status WHEN 'in_progress' THEN 0 ELSE 1 END,
                        t.created_at LIMIT ?""",
            (user_id, limit),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["steps"] = json.loads(item.pop("steps_json"))
        for key in ("plan", "result"):
            if item[key]: item[key] = json.loads(item[key])
        result.append(item)
    return result


def task_progress_counts(user_id: str):
    with get_connection() as connection:
        row = connection.execute(
            """SELECT COUNT(*) AS total,
                 SUM(CASE WHEN t.status = 'completed' AND t.verified_completed_at IS NOT NULL THEN 1 ELSE 0 END) AS completed,
                 SUM(CASE WHEN t.status = 'in_progress' THEN 1 ELSE 0 END) AS in_progress,
                 SUM(CASE WHEN t.status = 'pending' THEN 1 ELSE 0 END) AS remaining
               FROM tasks t JOIN quests q ON q.task_id = t.id WHERE q.user_id = ?""",
            (user_id,),
        ).fetchone()
    return {key: int(row[key] or 0) for key in ("completed", "remaining", "in_progress")}


def save_verified_task_execution(task_id: str, plan: dict, result: dict):
    """Persist a successful, evaluator-approved execution exactly once."""
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE tasks SET status = 'completed', plan = ?, result = ?,
                 verified_completed_at = ?, updated_at = ?
               WHERE id = ? AND status = 'in_progress' AND verified_completed_at IS NULL""",
            (json.dumps(plan), json.dumps(result), now, now, task_id),
        )
        return cursor.rowcount == 1
def create_social_conversation(user_id: str, state: dict | None = None):
    conversation_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO social_conversations (
                id, user_id, status, state_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                user_id,
                "active",
                json.dumps(state or {}),
                now,
                now,
            ),
        )

    return get_social_conversation(conversation_id, user_id)


def get_social_conversation(conversation_id: str, user_id: str):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM social_conversations
            WHERE id = ? AND user_id = ?
            """,
            (conversation_id, user_id),
        ).fetchone()

    if row is None:
        return None

    conversation = dict(row)
    conversation["state"] = json.loads(conversation.pop("state_json"))

    return conversation


def update_social_conversation(
    conversation_id: str,
    user_id: str,
    state: dict,
    status: str = "active",
):
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE social_conversations
            SET state_json = ?, status = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                json.dumps(state),
                status,
                now,
                conversation_id,
                user_id,
            ),
        )

        if cursor.rowcount == 0:
            return None

    return get_social_conversation(conversation_id, user_id)
def create_social_draft(
    conversation_id: str,
    platform: str,
    topic: str,
    content: str,
    source_context: dict | None = None,
    evaluation: dict | None = None,
):
    draft_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO social_drafts (
                id, conversation_id, platform, topic, content,
                source_context_json, evaluation_json,
                status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                conversation_id,
                platform,
                topic,
                content,
                json.dumps(source_context or {}),
                json.dumps(evaluation or {}),
                "draft",
                now,
                now,
            ),
        )

    return get_social_draft(draft_id)


def get_social_draft(draft_id: str):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM social_drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()

    if row is None:
        return None

    draft = dict(row)
    draft["source_context"] = json.loads(
        draft.pop("source_context_json") or "{}"
    )
    draft["evaluation"] = json.loads(
        draft.pop("evaluation_json") or "{}"
    )

    return draft


def list_social_drafts(conversation_id: str):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT id FROM social_drafts
            WHERE conversation_id = ?
            ORDER BY created_at DESC
            """,
            (conversation_id,),
        ).fetchall()

    return [
        get_social_draft(row["id"])
        for row in rows
    ]


def update_social_draft(
    draft_id: str,
    content: str,
    status: str = "draft",
):
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE social_drafts
            SET content = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (content, status, now, draft_id),
        )

        if cursor.rowcount == 0:
            return None

    return get_social_draft(draft_id)
