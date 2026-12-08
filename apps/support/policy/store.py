"""SQLite persistence for the separately governed Support policy library."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any, Generator


class PolicyDocumentNotFoundError(LookupError):
    """A policy document is not visible or does not exist."""


class DuplicatePolicyDocumentError(ValueError):
    """The same policy content is already registered."""


class PolicyDocumentLimitError(ValueError):
    """The configured policy library document limit has been reached."""


class SupportPolicyStore:
    def __init__(self, database_path: str | Path, *, max_documents: int = 100) -> None:
        self.database_path = Path(database_path).expanduser()
        self.max_documents = max_documents
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS support_policy_documents (
                    document_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    title TEXT NOT NULL,
                    version TEXT NOT NULL,
                    format TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL UNIQUE,
                    approval_status TEXT NOT NULL
                        CHECK (approval_status IN ('pending', 'approved')),
                    index_status TEXT NOT NULL
                        CHECK (index_status IN (
                            'not_indexed', 'indexing', 'indexed', 'failed'
                        )),
                    approved_by TEXT,
                    index_error_class TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_support_policy_approval "
                "ON support_policy_documents (approval_status, index_status)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _record(row: sqlite3.Row, *, include_content: bool = False) -> dict[str, Any]:
        record = dict(row)
        if not include_content:
            record.pop("content", None)
            record.pop("content_sha256", None)
            record.pop("approved_by", None)
            record.pop("index_error_class", None)
        return record

    def create_document(self, document: dict[str, Any], *, now: str) -> dict[str, Any]:
        with self._connection() as connection:
            duplicate = connection.execute(
                "SELECT document_id FROM support_policy_documents "
                "WHERE content_sha256 = ?",
                (document["content_sha256"],),
            ).fetchone()
            if duplicate is not None:
                raise DuplicatePolicyDocumentError(
                    "Identical policy document content is already registered."
                )
            count = connection.execute(
                "SELECT COUNT(*) FROM support_policy_documents"
            ).fetchone()[0]
            if count >= self.max_documents:
                raise PolicyDocumentLimitError(
                    "The Support policy library has reached its document limit."
                )
            connection.execute(
                """
                INSERT INTO support_policy_documents (
                    document_id, filename, title, version, format, content,
                    content_sha256, approval_status, index_status, created_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 'not_indexed', ?, ?)
                """,
                (
                    document["document_id"],
                    document["filename"],
                    document["title"],
                    document["version"],
                    document["format"],
                    document["content"],
                    document["content_sha256"],
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM support_policy_documents WHERE document_id = ?",
                (document["document_id"],),
            ).fetchone()
        return self._record(row)

    def replace_document(
        self,
        document_id: str,
        document: dict[str, Any],
        *,
        now: str,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            existing = connection.execute(
                "SELECT document_id FROM support_policy_documents "
                "WHERE document_id = ?",
                (document_id,),
            ).fetchone()
            if existing is None:
                raise PolicyDocumentNotFoundError(document_id)
            duplicate = connection.execute(
                "SELECT document_id FROM support_policy_documents "
                "WHERE content_sha256 = ? AND document_id != ?",
                (document["content_sha256"], document_id),
            ).fetchone()
            if duplicate is not None:
                raise DuplicatePolicyDocumentError(
                    "Identical policy document content is already registered."
                )
            connection.execute(
                """
                UPDATE support_policy_documents
                SET filename = ?, title = ?, version = ?, format = ?,
                    content = ?, content_sha256 = ?, approval_status = 'pending',
                    index_status = 'not_indexed', approved_by = NULL,
                    index_error_class = NULL, updated_at = ?
                WHERE document_id = ?
                """,
                (
                    document["filename"],
                    document["title"],
                    document["version"],
                    document["format"],
                    document["content"],
                    document["content_sha256"],
                    now,
                    document_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM support_policy_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return self._record(row)

    def approve_document(
        self,
        document_id: str,
        *,
        approved_by: str,
        now: str,
    ) -> None:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE support_policy_documents
                SET approval_status = 'approved', index_status = 'indexing',
                    approved_by = ?, index_error_class = NULL, updated_at = ?
                WHERE document_id = ?
                """,
                (approved_by, now, document_id),
            )
            if cursor.rowcount == 0:
                raise PolicyDocumentNotFoundError(document_id)

    def set_index_status(
        self,
        document_ids: list[str],
        status: str,
        *,
        error_class: str | None = None,
        now: str,
    ) -> None:
        if not document_ids:
            return
        placeholders = ",".join("?" for _ in document_ids)
        with self._connection() as connection:
            connection.execute(
                f"""
                UPDATE support_policy_documents
                SET index_status = ?, index_error_class = ?, updated_at = ?
                WHERE approval_status = 'approved'
                  AND document_id IN ({placeholders})
                """,
                (status, error_class, now, *document_ids),
            )

    def delete_document(self, document_id: str) -> None:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM support_policy_documents WHERE document_id = ?",
                (document_id,),
            )
            if cursor.rowcount == 0:
                raise PolicyDocumentNotFoundError(document_id)

    def get_document(
        self,
        document_id: str,
        *,
        include_content: bool = False,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM support_policy_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        if row is None:
            raise PolicyDocumentNotFoundError(document_id)
        return self._record(row, include_content=include_content)

    def list_documents(
        self,
        *,
        approved_only: bool = False,
        include_content: bool = False,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM support_policy_documents"
        if approved_only:
            query += " WHERE approval_status = 'approved'"
        query += " ORDER BY updated_at DESC, title COLLATE NOCASE"
        with self._connection() as connection:
            rows = connection.execute(query).fetchall()
        return [
            self._record(row, include_content=include_content)
            for row in rows
        ]
