import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet
from dotenv import load_dotenv

from app.core.config import ENV_FILE
from app.database.store import get_connection

load_dotenv(ENV_FILE, override=False)


def _get_fernet():
    key = os.getenv("GOOGLE_TOKEN_ENCRYPTION_KEY")

    if not key:
        raise RuntimeError("Google token encryption key is missing.")

    return Fernet(key.encode())


def initialize_google_storage():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS google_oauth_states (
                state_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                encrypted_code_verifier BLOB,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(google_oauth_states)"
            ).fetchall()
        }

        if "encrypted_code_verifier" not in columns:
            connection.execute("""
                ALTER TABLE google_oauth_states
                ADD COLUMN encrypted_code_verifier BLOB
            """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS google_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                email TEXT NOT NULL,
                encrypted_credentials BLOB NOT NULL,
                scopes TEXT NOT NULL,
                connected_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, email)
            )
        """)


def create_oauth_state(
    state: str,
    user_id: str,
    code_verifier: str,
    lifetime_minutes: int = 10,
):
    now = datetime.now(timezone.utc)
    state_hash = hashlib.sha256(state.encode()).hexdigest()

    encrypted_verifier = _get_fernet().encrypt(
        code_verifier.encode()
    )

    with get_connection() as connection:
        connection.execute(
            "DELETE FROM google_oauth_states WHERE expires_at <= ?",
            (now.isoformat(),),
        )

        connection.execute("""
            INSERT INTO google_oauth_states (
                state_hash,
                user_id,
                encrypted_code_verifier,
                expires_at,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            state_hash,
            user_id,
            encrypted_verifier,
            (now + timedelta(minutes=lifetime_minutes)).isoformat(),
            now.isoformat(),
        ))


def consume_oauth_state(state: str):
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute("""
            SELECT user_id, encrypted_code_verifier
            FROM google_oauth_states
            WHERE state_hash = ? AND expires_at > ?
        """, (state_hash, now)).fetchone()

        connection.execute(
            "DELETE FROM google_oauth_states WHERE state_hash = ?",
            (state_hash,),
        )

    if row is None:
        return None

    encrypted_verifier = row["encrypted_code_verifier"]

    if not encrypted_verifier:
        return None

    code_verifier = _get_fernet().decrypt(
        encrypted_verifier
    ).decode()

    return {
        "user_id": row["user_id"],
        "code_verifier": code_verifier,
    }


def save_google_account(
    user_id: str,
    email: str,
    credentials_json: str,
    scopes: list,
):
    now = datetime.now(timezone.utc).isoformat()

    encrypted_credentials = _get_fernet().encrypt(
        credentials_json.encode()
    )

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO google_accounts (
                user_id,
                email,
                encrypted_credentials,
                scopes,
                connected_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, email)
            DO UPDATE SET
                encrypted_credentials = excluded.encrypted_credentials,
                scopes = excluded.scopes,
                updated_at = excluded.updated_at
        """, (
            user_id,
            email,
            encrypted_credentials,
            json.dumps(scopes),
            now,
            now,
        ))


def get_google_account(user_id: str, email: str):
    with get_connection() as connection:
        row = connection.execute("""
            SELECT *
            FROM google_accounts
            WHERE user_id = ? AND email = ?
        """, (user_id, email)).fetchone()

    if row is None:
        return None

    account = dict(row)

    account["credentials_json"] = _get_fernet().decrypt(
        account.pop("encrypted_credentials")
    ).decode()

    account["scopes"] = json.loads(account["scopes"])

    return account


def list_google_accounts(user_id: str):
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT email, scopes, connected_at
            FROM google_accounts
            WHERE user_id = ?
            ORDER BY connected_at DESC
        """, (user_id,)).fetchall()

    return [
        {
            "email": row["email"],
            "scopes": json.loads(row["scopes"]),
            "connected_at": row["connected_at"],
        }
        for row in rows
    ]
