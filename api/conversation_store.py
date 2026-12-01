"""SQLite persistence for authenticated users' conversation histories."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
import uuid
from datetime import datetime, timezone


MAX_CONVERSATIONS = 20
MAX_MESSAGES = 100


class ConversationNotFoundError(LookupError):
    """Raised when a conversation is absent or not owned by the caller."""


class ConversationLimitError(ValueError):
    """Raised when a user exceeds the existing conversation limit."""


class ConversationConflictError(ValueError):
    """Raised when a conversation identifier already exists."""


class SQLiteConversationStore:
    """Store conversation JSON in the application's existing SQLite file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:" and not self.path.is_absolute():
            self.path = Path.cwd() / self.path
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS vexux_conversations (
                    conversation_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    title_manually_set INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    messages_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_vexux_conversations_owner "
                "ON vexux_conversations(owner_id, updated_at DESC)"
            )

    @staticmethod
    def _to_conversation(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["conversation_id"],
            "title": row["title"],
            "titleManuallySet": bool(row["title_manually_set"]),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "messages": json.loads(row["messages_json"]),
        }

    @staticmethod
    def _serialize_messages(messages: list[dict[str, Any]]) -> str:
        return json.dumps(messages[-MAX_MESSAGES:], ensure_ascii=False, separators=(",", ":"))

    def list_for_owner(self, owner_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM vexux_conversations WHERE owner_id = ? "
                "ORDER BY updated_at DESC, conversation_id",
                (owner_id,),
            ).fetchall()
        return [self._to_conversation(row) for row in rows]

    def ensure_for_owner(self, owner_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM vexux_conversations WHERE owner_id = ?",
                (owner_id,),
            ).fetchone()[0]
            if count == 0:
                timestamp = datetime.now(timezone.utc).isoformat()
                connection.execute(
                    """
                    INSERT INTO vexux_conversations
                    (conversation_id, owner_id, title, title_manually_set,
                     created_at, updated_at, messages_json)
                    VALUES (?, ?, ?, 0, ?, ?, '[]')
                    """,
                    (
                        str(uuid.uuid4()),
                        owner_id,
                        "New investigation",
                        timestamp,
                        timestamp,
                    ),
                )
            rows = connection.execute(
                "SELECT * FROM vexux_conversations WHERE owner_id = ? "
                "ORDER BY updated_at DESC, conversation_id",
                (owner_id,),
            ).fetchall()
        return [self._to_conversation(row) for row in rows]

    def get_for_owner(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM vexux_conversations "
                "WHERE owner_id = ? AND conversation_id = ?",
                (owner_id, conversation_id),
            ).fetchone()
        if row is None:
            raise ConversationNotFoundError(conversation_id)
        return self._to_conversation(row)

    def create_for_owner(
        self, owner_id: str, conversation: dict[str, Any]
    ) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM vexux_conversations WHERE owner_id = ?",
                (owner_id,),
            ).fetchone()[0]
            if count >= MAX_CONVERSATIONS:
                raise ConversationLimitError(
                    f"A user can keep at most {MAX_CONVERSATIONS} conversations."
                )
            try:
                connection.execute(
                    """
                    INSERT INTO vexux_conversations
                    (conversation_id, owner_id, title, title_manually_set,
                     created_at, updated_at, messages_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation["id"],
                        owner_id,
                        conversation["title"],
                        int(conversation["titleManuallySet"]),
                        conversation["createdAt"],
                        conversation["updatedAt"],
                        self._serialize_messages(conversation["messages"]),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ConversationConflictError(conversation["id"]) from exc
        return conversation

    def update_for_owner(
        self,
        owner_id: str,
        conversation_id: str,
        conversation: dict[str, Any],
    ) -> dict[str, Any]:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE vexux_conversations
                SET title = ?, title_manually_set = ?, updated_at = ?,
                    messages_json = ?
                WHERE owner_id = ? AND conversation_id = ?
                """,
                (
                    conversation["title"],
                    int(conversation["titleManuallySet"]),
                    conversation["updatedAt"],
                    self._serialize_messages(conversation["messages"]),
                    owner_id,
                    conversation_id,
                ),
            )
        if cursor.rowcount == 0:
            raise ConversationNotFoundError(conversation_id)
        return self.get_for_owner(owner_id, conversation_id)

    def rename_for_owner(
        self, owner_id: str, conversation_id: str, title: str, updated_at: str
    ) -> dict[str, Any]:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE vexux_conversations
                SET title = ?, title_manually_set = 1, updated_at = ?
                WHERE owner_id = ? AND conversation_id = ?
                """,
                (title, updated_at, owner_id, conversation_id),
            )
        if cursor.rowcount == 0:
            raise ConversationNotFoundError(conversation_id)
        return self.get_for_owner(owner_id, conversation_id)

    def append_message_for_owner(
        self,
        owner_id: str,
        conversation_id: str,
        message: dict[str, Any],
        updated_at: str,
    ) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM vexux_conversations "
                "WHERE owner_id = ? AND conversation_id = ?",
                (owner_id, conversation_id),
            ).fetchone()
            if row is None:
                raise ConversationNotFoundError(conversation_id)

            conversation = self._to_conversation(row)
            if not any(item["id"] == message["id"] for item in conversation["messages"]):
                conversation["messages"] = (
                    conversation["messages"] + [message]
                )[-MAX_MESSAGES:]
                if (
                    not conversation["titleManuallySet"]
                    and not any(item["role"] == "user" for item in self._to_conversation(row)["messages"])
                    and message["role"] == "user"
                ):
                    first_text = " ".join((message.get("text") or "").split())
                    conversation["title"] = first_text[:48] or "New investigation"
                connection.execute(
                    """
                    UPDATE vexux_conversations
                    SET title = ?, updated_at = ?, messages_json = ?
                    WHERE owner_id = ? AND conversation_id = ?
                    """,
                    (
                        conversation["title"],
                        updated_at,
                        self._serialize_messages(conversation["messages"]),
                        owner_id,
                        conversation_id,
                    ),
                )
        return self.get_for_owner(owner_id, conversation_id)

    def delete_for_owner(self, owner_id: str, conversation_id: str) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "DELETE FROM vexux_conversations "
                "WHERE owner_id = ? AND conversation_id = ?",
                (owner_id, conversation_id),
            )
            if cursor.rowcount == 0:
                raise ConversationNotFoundError(conversation_id)
            remaining = connection.execute(
                "SELECT COUNT(*) FROM vexux_conversations WHERE owner_id = ?",
                (owner_id,),
            ).fetchone()[0]
            if remaining == 0:
                timestamp = datetime.now(timezone.utc).isoformat()
                connection.execute(
                    """
                    INSERT INTO vexux_conversations
                    (conversation_id, owner_id, title, title_manually_set,
                     created_at, updated_at, messages_json)
                    VALUES (?, ?, ?, 0, ?, ?, '[]')
                    """,
                    (
                        str(uuid.uuid4()),
                        owner_id,
                        "New investigation",
                        timestamp,
                        timestamp,
                    ),
                )
